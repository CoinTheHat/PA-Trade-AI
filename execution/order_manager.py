"""
Order Manager — executes approved signals on the exchange.

Handles leverage setting, position sizing, order placement with SL/TP,
trade journaling, and notification.
"""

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
        """Execute an approved trading signal.

        Steps:
        1. Set leverage
        2. Calculate position size
        3. Place entry order with SL/TP
        4. Record in journal
        5. Notify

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
        # TP1 managed by PositionManager polling; exchange TP = TP2 (safety net)
        tp1 = signal.take_profit[0] if signal.take_profit else None
        tp2 = signal.take_profit[1] if signal.take_profit and len(signal.take_profit) > 1 else None
        take_profit = tp2 if tp2 else tp1  # Exchange gets TP2; falls back to TP1 if single-target

        # 1. Set leverage
        try:
            await self.exchange.set_leverage(pair, leverage)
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

        # 3. Place order
        side = "buy" if direction == "long" else "sell"
        order_type = signal.metadata.get("entry_type", "limit")

        price = entry_price if order_type == "limit" else None

        try:
            if hasattr(self.exchange, "create_order_with_sl_tp"):
                result = await self.exchange.create_order_with_sl_tp(
                    symbol=pair,
                    side=side,
                    order_type=order_type,
                    amount=amount,
                    price=price,
                    stop_loss=stop_loss,
                    take_profit=take_profit,
                )
            else:
                params = {}
                if stop_loss:
                    params["stop_loss"] = stop_loss
                if take_profit:
                    params["take_profit"] = take_profit
                result = await self.exchange.create_order(
                    symbol=pair,
                    side=side,
                    order_type=order_type,
                    amount=amount,
                    price=price,
                    params=params,
                )
        except Exception as e:
            logger.error("Order placement failed for %s: %s", pair, e)
            await self._notify(f"Emir gönderilemedi: {pair} {direction} — {e}")
            return None

        # 4. Record in journal
        if self.journal and result.status != "failed":
            try:
                await self.journal.record_entry(
                    signal=signal,
                    order_result=result,
                    leverage=leverage,
                    amount=amount,
                )
            except Exception as e:
                logger.error("Journal record failed: %s", e)

        # 4b. Store lifecycle data for PositionManager
        if result.status != "failed":
            result.raw["_tp1"] = tp1
            result.raw["_tp2"] = tp2
            result.raw["_original_amount"] = amount
            result.raw["_initial_sl"] = signal.stop_loss
            result.raw["_all_tps"] = list(signal.take_profit) if signal.take_profit else []

        # 5. Notify
        if result.status != "failed":
            tp_str = ", ".join(f"{tp:.4f}" for tp in signal.take_profit)
            msg = (
                f"Emir Gönderildi\n"
                f"Pair: {pair}\n"
                f"Yön: {direction.upper()}\n"
                f"Giriş: {entry_price:.4f}\n"
                f"SL: {stop_loss:.4f}\n"
                f"TP: {tp_str}\n"
                f"Leverage: {leverage}x\n"
                f"Miktar: {amount:.6f}\n"
                f"Order ID: {result.order_id}"
            )
            await self._notify(msg)
            logger.info(
                "Signal executed: %s %s @ %.4f | SL: %.4f | leverage=%dx | amount=%.6f",
                pair, direction, entry_price, stop_loss, leverage, amount,
            )
        else:
            await self._notify(
                f"Emir başarısız: {pair} {direction} — {result.raw.get('error', 'Unknown')}"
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
        """Send notification if notifier is available."""
        if self.notifier:
            try:
                await self.notifier(message)
            except Exception as e:
                logger.error("Notification failed: %s", e)
