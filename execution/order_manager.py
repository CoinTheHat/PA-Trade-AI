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
        4. Place SL plan order (full size, loss_plan)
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
        tp1 = signal.take_profit[0] if signal.take_profit else None
        tp2 = signal.take_profit[1] if signal.take_profit and len(signal.take_profit) > 1 else None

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

        # Use actual fill amount for plan order sizing (not requested amount)
        actual_amount = filled_amount if filled_amount > 0 else _safe_float(result.amount, amount)
        if actual_amount <= 0:
            actual_amount = amount  # Fallback

        if entry_filled and hasattr(self.exchange, "create_plan_order"):
            # 4. SL plan order (full size) — MUST succeed, else close position
            sl_ok = False
            if stop_loss:
                for sl_attempt in range(3):
                    try:
                        sl_result = await self.exchange.create_plan_order(
                            symbol=pair,
                            side=close_side,
                            amount=actual_amount,
                            trigger_price=stop_loss,
                            plan_type="loss_plan",
                        )
                        if sl_result.order_id and sl_result.status != "failed":
                            sl_order_id = sl_result.order_id
                            sl_ok = True
                            break
                        logger.warning("SL plan attempt %d failed for %s", sl_attempt + 1, pair)
                    except Exception as e:
                        logger.warning("SL plan attempt %d error for %s: %s", sl_attempt + 1, pair, e)
                    if sl_attempt < 2:
                        await asyncio.sleep(1)

                if not sl_ok:
                    # CRITICAL: Close position immediately — cannot trade without SL
                    logger.error("SL FAILED after 3 attempts for %s — CLOSING POSITION", pair)
                    await self._notify(f"🚨 SL ATILAMADI — pozisyon kapatılıyor: {pair}")
                    close_ok = False
                    for close_attempt in range(3):
                        try:
                            close_result = await self.exchange.close_position(pair, 100.0)
                            if close_result and close_result.status != "failed":
                                close_ok = True
                                logger.info("Emergency close succeeded for %s on attempt %d", pair, close_attempt + 1)
                                break
                            logger.warning(
                                "Emergency close attempt %d failed for %s: %s",
                                close_attempt + 1, pair, close_result.raw if close_result else "unknown",
                            )
                        except Exception as e:
                            logger.warning("Emergency close attempt %d exception for %s: %s", close_attempt + 1, pair, e)
                        if close_attempt < 2:
                            await asyncio.sleep(1)

                    if not close_ok:
                        logger.error("EMERGENCY CLOSE FAILED for %s after 3 attempts — MANUAL INTERVENTION!", pair)
                        await self._notify(f"🚨🚨 ACİL KAPANIŞ BAŞARISIZ: {pair} — MANUEL KAPAT!")
                    else:
                        await self._notify(f"✅ Pozisyon acil kapatıldı: {pair}")

                    result.status = "failed"
                    result.raw["error"] = "SL placement failed, position closed" if close_ok else "SL failed AND close failed"
                    return result

            # 5. TP1 plan order (1/3 size) — non-critical, PositionManager fallback
            if tp1:
                await asyncio.sleep(0.5)  # Rate limit: 2 req/s
                tp1_amount = actual_amount / 3.0
                try:
                    tp1_result = await self.exchange.create_plan_order(
                        symbol=pair,
                        side=close_side,
                        amount=tp1_amount,
                        trigger_price=tp1,
                        plan_type="profit_plan",
                    )
                    if tp1_result.order_id and tp1_result.status != "failed":
                        tp1_order_id = tp1_result.order_id
                    else:
                        logger.warning("TP1 plan order failed for %s — PositionManager will handle", pair)
                except Exception as e:
                    logger.warning("TP1 plan order error for %s: %s — PositionManager will handle", pair, e)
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
        result.raw["_tp2"] = tp2
        result.raw["_original_amount"] = actual_amount if entry_filled else amount
        result.raw["_initial_sl"] = signal.stop_loss
        result.raw["_all_tps"] = list(signal.take_profit) if signal.take_profit else []
        result.raw["_sl_order_id"] = sl_order_id
        result.raw["_tp1_order_id"] = tp1_order_id

        # 7. Notify
        tp_str = ", ".join(f"{tp:.4f}" for tp in signal.take_profit) if signal.take_profit else "—"
        sl_status = sl_order_id[:8] if sl_order_id else ("Beklemede" if not entry_filled else "HATA")
        tp1_status = tp1_order_id[:8] if tp1_order_id else ("Beklemede" if not entry_filled else "HATA")
        msg = (
            f"Emir Gönderildi\n"
            f"Pair: {pair}\n"
            f"Yön: {direction.upper()}\n"
            f"Giriş: {entry_price:.4f}\n"
            f"SL: {stop_loss:.4f} (plan order)\n"
            f"TP: {tp_str} (plan orders)\n"
            f"Leverage: {leverage}x\n"
            f"Miktar: {amount:.6f}\n"
            f"Order ID: {result.order_id}\n"
            f"SL Plan: {sl_status}\n"
            f"TP1 Plan: {tp1_status}"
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
