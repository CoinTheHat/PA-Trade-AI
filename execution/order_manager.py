"""
Order Manager — executes approved signals on the exchange.

Places entry order WITHOUT SL/TP, then creates separate plan orders
for SL (full size) and TP1 (1/3 size). TP2 is handled by PositionManager
after TP1 fills.
"""

import asyncio
from typing import Optional

from core.utils import get_logger
from core.risk_manager import calculate_position_size
from core.signal_engine import Signal
from exchange.base_exchange import BaseExchange, OrderResult

logger = get_logger(__name__)


class OrderManager:
    """Manages order execution for approved trading signals."""

    def __init__(self, exchange: BaseExchange, journal=None, notifier=None):
        """
        Args:
            exchange: Connected exchange instance
            journal: TradeJournal instance (optional)
            notifier: Notification callback async fn(message) (optional)
        """
        self.exchange = exchange
        self.journal = journal
        self.notifier = notifier

    async def execute_signal(
        self,
        signal: Signal,
        leverage: int = 1,
        amount_usdt: Optional[float] = None,
        risk_pct: float = 1.0,
    ) -> Optional[OrderResult]:
        """Execute an approved trading signal with separate plan orders.

        Flow:
        1. Set leverage
        2. Calculate position size
        3. Place entry order (NO SL/TP attached)
        4. Place SL via pos_loss (position-level, hedge-mode safe)
        5. Place TP1 plan order (1/3 size, profit_plan)
        6. Record in journal + store lifecycle data
        7. Notify

        TP1 fill → PositionManager handles: cancel SL → new SL@entry → TP2 plan

        Args:
            signal: Approved Signal object
            leverage: Leverage to use
            amount_usdt: Fixed USDT amount (overrides risk-based sizing)
            risk_pct: Risk percentage of balance (used if amount_usdt is None)

        Returns:
            OrderResult if order placed, None on failure.
        """
        pair = signal.pair
        direction = signal.direction
        entry_price = signal.entry_price
        stop_loss = signal.stop_loss
        # 3-TP system (2026-04-29): take_profit may be [tp1, tp_mid, tp_final] (3 elements)
        # or legacy [tp1, tp2] (2 elements). TP_final is always the LAST element.
        tp1 = signal.take_profit[0] if signal.take_profit else None
        tp_final = signal.take_profit[-1] if signal.take_profit and len(signal.take_profit) >= 1 else None
        if signal.take_profit and len(signal.take_profit) >= 3:
            tp_mid = signal.take_profit[1]  # 3-TP: middle target
        else:
            tp_mid = None  # 2-TP legacy
        # Backward-compat alias for downstream code that still says "tp2"
        tp2 = tp_final

        # 1. Set leverage — MUST succeed before placing order
        try:
            lev_ok = await self.exchange.set_leverage(pair, leverage)
            if not lev_ok:
                logger.error("Leverage failed for %s %dx — aborting", pair, leverage)
                await self._notify(f"Leverage ayarlanamadı: {pair} {leverage}x — order iptal")
                return None
        except Exception as e:
            logger.error("Failed to set leverage for %s: %s", pair, e)
            await self._notify(f"Leverage ayarlanamadı: {pair} {leverage}x — {e}")
            return None

        # 2. Calculate position size
        if amount_usdt:
            amount = amount_usdt / entry_price
        else:
            try:
                balance_info = await self.exchange.get_balance()
                balance = balance_info["free"]
                amount = calculate_position_size(
                    account_balance=balance,
                    risk_pct=risk_pct,
                    entry_price=entry_price,
                    stop_loss=stop_loss,
                    leverage=leverage,
                )
            except Exception as e:
                logger.error("Position sizing failed for %s: %s", pair, e)
                await self._notify(f"Pozisyon boyutu hesaplanamadı: {pair} — {e}")
                return None

        if amount <= 0:
            logger.warning("Calculated amount is zero for %s", pair)
            await self._notify(f"Hesaplanan miktar sıfır: {pair}")
            return None

        # 3. Place entry order — NO SL/TP attached
        side = "buy" if direction == "long" else "sell"
        close_side = "sell" if direction == "long" else "buy"
        order_type = signal.metadata.get("entry_type", "limit")
        price = entry_price if order_type == "limit" else None

        try:
            result = await self.exchange.create_order(
                symbol=pair,
                side=side,
                order_type=order_type,
                amount=amount,
                price=price,
            )
        except Exception as e:
            logger.error("Order placement failed for %s: %s", pair, e)
            await self._notify(f"Emir gönderilemedi: {pair} {direction} — {e}")
            return None

        if result.status == "failed":
            await self._notify(
                f"Emir başarısız: {pair} {direction} — {result.raw.get('error', 'Unknown')}"
            )
            return result

        # 4-5. Place SL + TP1 plan orders ONLY if entry is filled (market order).
        # For pending limit orders, PositionManager will place plan orders
        # when the position first appears (entry fills).
        sl_order_id = ""
        tp1_order_id = ""

        # CCXT may return 'filled' OR 'closed' for a filled order depending on exchange
        def _safe_float(v, default=0.0):
            try:
                if v is None:
                    return default
                return float(v)
            except (TypeError, ValueError):
                return default

        filled_amount = _safe_float(result.raw.get("filled"), 0.0)
        entry_filled = (
            result.status in ("filled", "closed")
            or filled_amount > 0
        )

        # Market order fill-detection fix (Bitget async settle):
        # For market orders, Bitget often returns status=None and filled=None
        # IMMEDIATELY after order creation — even though the order is already
        # settled on their side. Re-fetch the order to get the settled state
        # before deciding to skip plan orders.
        if not entry_filled and order_type == "market" and result.order_id:
            for verify_attempt in range(4):  # ~2s total
                await asyncio.sleep(0.5)
                try:
                    fresh = await self.exchange.exchange.fetch_order(result.order_id, pair)
                    fresh_status = fresh.get("status", "")
                    fresh_filled = _safe_float(fresh.get("filled"), 0.0)
                    if fresh_status in ("filled", "closed") or fresh_filled > 0:
                        # Merge fresh data into result
                        result.raw.update(fresh)
                        result.status = fresh_status or result.status
                        filled_amount = fresh_filled
                        entry_filled = True
                        logger.info(
                            "Market order fill verified on attempt %d for %s: status=%s filled=%.6f",
                            verify_attempt + 1, pair, fresh_status, fresh_filled,
                        )
                        break
                except Exception as e:
                    logger.debug("Fill verify attempt %d failed for %s: %s", verify_attempt + 1, pair, e)

        # Use actual fill amount for plan order sizing (not requested amount)
        actual_amount = filled_amount if filled_amount > 0 else _safe_float(result.amount, amount)
        if actual_amount <= 0:
            actual_amount = amount  # Fallback

        if entry_filled and hasattr(self.exchange, "create_plan_order"):
            # 4 + 5. Place SL and TP1 IN PARALLEL — minimize time between entry and protection.
            # SL is critical (3 retry with fallback); TP1 is best-effort (PositionManager fallback).
            tp1_amount = actual_amount / 3.0 if tp1 else 0.0

            async def _place_sl():
                if not stop_loss:
                    return None
                # Use create_position_sl (planType=pos_loss) — position-level SL
                # that closes the ENTIRE remaining position when triggered. The
                # alternative (create_plan_order loss_plan) silently fires with
                # Bitget 22002 "No position to close" in hedge mode — order-level
                # plans hit the same broken reduceOnly close path that f0c04d8
                # fixed for TP profit_plan. BTC SHORT 2026-05-01 incident:
                # SL trigger fired with "No positions to close", position left
                # unprotected for 9 hours until manual close. pos_loss bypasses
                # the bug by using the position-level close mechanism.
                last_err = None
                for attempt in range(3):
                    try:
                        r = await self.exchange.create_position_sl(
                            symbol=pair,
                            side=close_side,
                            trigger_price=stop_loss,
                        )
                        if r.order_id and r.status != "failed":
                            return r
                        last_err = r.raw.get("error", "unknown") if r.raw else "unknown"
                        logger.warning("SL pos_loss attempt %d failed for %s: %s", attempt + 1, pair, last_err)
                    except Exception as e:
                        last_err = str(e)
                        logger.warning("SL pos_loss attempt %d error for %s: %s", attempt + 1, pair, e)
                    if attempt < 2:
                        await asyncio.sleep(1)
                return None

            async def _place_tp1():
                if not tp1 or tp1_amount <= 0:
                    return None
                try:
                    # Limit reduceOnly + postOnly → maker fee (~%0.02 vs %0.06 taker on plan)
                    r = await self.exchange.create_limit_reduce_order(
                        symbol=pair,
                        side=close_side,
                        amount=tp1_amount,
                        price=tp1,
                    )
                    if r.order_id and r.status != "failed":
                        return r
                    logger.warning("TP1 limit order failed for %s — PositionManager will handle", pair)
                    return None
                except Exception as e:
                    logger.warning("TP1 limit order error for %s: %s — PositionManager will handle", pair, e)
                    return None

            # Parallel placement — SL and TP1 fire simultaneously
            sl_result, tp1_result = await asyncio.gather(
                _place_sl(),
                _place_tp1(),
                return_exceptions=False,
            )

            if sl_result and sl_result.order_id:
                sl_order_id = sl_result.order_id
            if tp1_result and tp1_result.order_id:
                tp1_order_id = tp1_result.order_id

            # SL failed — activate SOFTWARE SL fallback (no emergency close).
            # PositionManager will monitor price and market-close if SL level hit.
            if stop_loss and not sl_order_id:
                logger.error(
                    "SL PLACEMENT FAILED for %s — SOFTWARE SL fallback will activate in PositionManager",
                    pair,
                )
                await self._notify(
                    f"⚠️ {pair}: Exchange SL konulamadı — SOFTWARE SL aktif. Pozisyon açık, bot izliyor."
                )
                # Don't return — let lifecycle data be stored so PositionManager picks up
        elif not entry_filled:
            logger.info(
                "Entry pending (limit) for %s — plan orders deferred to PositionManager",
                pair,
            )

        # 6. Record in journal
        if self.journal:
            try:
                await self.journal.record_entry(
                    signal=signal,
                    order_result=result,
                    leverage=leverage,
                    amount=amount,
                )
            except Exception as e:
                logger.error("Journal record failed: %s", e)

        # 6b. Store lifecycle data for PositionManager
        # Use actual_amount (real fill) not requested amount — keeps plan order
        # sizes and TP1 fill verification in sync.
        if result.raw is None:
            result.raw = {}
        result.raw["_tp1"] = tp1
        result.raw["_tp_mid"] = tp_mid  # 3-TP: middle target (1.5R), None if legacy 2-TP
        result.raw["_tp_final"] = tp_final
        result.raw["_tp2"] = tp2  # backward-compat alias = tp_final
        result.raw["_original_amount"] = actual_amount if entry_filled else amount
        result.raw["_initial_sl"] = signal.stop_loss
        result.raw["_all_tps"] = list(signal.take_profit) if signal.take_profit else []
        result.raw["_sl_order_id"] = sl_order_id
        result.raw["_tp1_order_id"] = tp1_order_id

        # 7. Notify (3-TP system: TP1 / TP_mid / TP_final ayrı satır)
        sl_status = sl_order_id[:8] if sl_order_id else ("Beklemede" if not entry_filled else "HATA")
        tp1_status = tp1_order_id[:8] if tp1_order_id else ("Beklemede" if not entry_filled else "HATA")
        is_3tp_msg = signal.take_profit and len(signal.take_profit) >= 3
        if is_3tp_msg:
            tp_block = (
                f"TP1: {signal.take_profit[0]:.4f} (0.8R, 1/3 kapat) — {tp1_status}\n"
                f"TP_mid: {signal.take_profit[1]:.4f} (1.5R, 1/3 daha — TP1 sonrası eklenecek)\n"
                f"TP_final: {signal.take_profit[2]:.4f} (kalan 1/3 — TP_mid sonrası eklenecek)"
            )
        else:
            tp_str = ", ".join(f"{tp:.4f}" for tp in signal.take_profit) if signal.take_profit else "—"
            tp_block = f"TP: {tp_str} (plan orders)\nTP1 Plan: {tp1_status}"
        msg = (
            f"Emir Gönderildi\n"
            f"Pair: {pair}\n"
            f"Yön: {direction.upper()}\n"
            f"Giriş: {entry_price:.4f}\n"
            f"SL: {stop_loss:.4f} (plan order) — {sl_status}\n"
            f"{tp_block}\n"
            f"Leverage: {leverage}x\n"
            f"Miktar: {amount:.6f}\n"
            f"Order ID: {result.order_id}"
        )
        await self._notify(msg)
        logger.info(
            "Signal executed: %s %s @ %.4f | SL: %.4f (plan=%s) | TP1 plan=%s | leverage=%dx | amount=%.6f",
            pair, direction, entry_price, stop_loss, sl_order_id, tp1_order_id, leverage, amount,
        )

        return result

    async def cancel_signal(self, order_id: str, symbol: str) -> bool:
        """Cancel a pending order for a signal.

        Args:
            order_id: Exchange order ID
            symbol: Trading pair

        Returns:
            True if cancelled.
        """
        success = await self.exchange.cancel_order(order_id, symbol)

        if success:
            if self.journal:
                try:
                    await self.journal.update_status(order_id, "cancelled")
                except Exception as e:
                    logger.error("Journal update failed: %s", e)

            await self._notify(f"Emir iptal edildi: {symbol} #{order_id}")

        return success

    async def _notify(self, message: str) -> None:
        """Send notification if notifier is available (with 5s timeout)."""
        if self.notifier:
            try:
                await asyncio.wait_for(self.notifier(message), timeout=5.0)
            except asyncio.TimeoutError:
                logger.error("Notification timeout (5s): %s", message[:80])
            except Exception as e:
                logger.error("Notification failed: %s", e)
