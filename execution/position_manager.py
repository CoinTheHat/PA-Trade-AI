"""
Position Manager — monitors and manages open positions.

Handles SL/TP tracking, trailing stop (breakeven + trail),
partial closes, and Telegram updates.
"""

from typing import Optional

from core.utils import get_logger
from exchange.base_exchange import BaseExchange, Position

logger = get_logger(__name__)


class PositionManager:
    """Monitors open positions and manages trailing stops."""

    def __init__(
        self,
        exchange: BaseExchange,
        risk_config: Optional[dict] = None,
        journal=None,
        notifier=None,
    ):
        """
        Args:
            exchange: Connected exchange instance
            risk_config: Risk config with trailing_stop params
            journal: TradeJournal instance
            notifier: Notification callback async fn(message)
        """
        self.exchange = exchange
        self.risk_config = risk_config or {}
        self.journal = journal
        self.notifier = notifier

        # Trailing stop state per symbol: {symbol: {"breakeven_moved": bool, "trail_active": bool, "trail_price": float}}
        self._trail_state: dict[str, dict] = {}

    async def check_positions(self) -> list[dict]:
        """Check all open positions and apply management rules.

        Returns:
            List of status dicts for each position.
        """
        try:
            positions = await self.exchange.get_open_positions()
        except Exception as e:
            logger.error("Failed to fetch positions: %s", e)
            return []

        results = []
        for pos in positions:
            status = await self._manage_position(pos)
            results.append(status)

        return results

    async def _manage_position(self, pos: Position) -> dict:
        """Apply management rules to a single position.

        Rules:
        1. Check if SL/TP hit (for logging)
        2. Trailing stop: move SL to breakeven at 1R, trail at 1.5R
        """
        symbol = pos.symbol
        entry = pos.entry_price
        current_pnl = pos.unrealized_pnl

        # Get current price
        try:
            ticker = await self.exchange.get_ticker(symbol)
            current_price = ticker.last
        except Exception:
            current_price = entry  # Fallback

        # Calculate R multiple
        sl = pos.stop_loss
        risk = abs(entry - sl) if sl else 0
        r_multiple = 0.0

        if risk > 0:
            if pos.side == "long":
                r_multiple = (current_price - entry) / risk
            else:
                r_multiple = (entry - current_price) / risk

        # Initialize trail state
        if symbol not in self._trail_state:
            self._trail_state[symbol] = {
                "breakeven_moved": False,
                "trail_active": False,
                "trail_price": 0.0,
            }

        trail = self._trail_state[symbol]
        trailing_config = self.risk_config.get("trailing_stop", {})
        breakeven_r = trailing_config.get("breakeven_at_rr", trailing_config.get("breakeven_at_r", 1.0))
        trail_start_r = trailing_config.get("trail_start_rr", trailing_config.get("trail_after_r", 1.5))
        trail_offset_pct = trailing_config.get("trail_offset_pct", 0.5) / 100

        actions_taken = []

        # Breakeven: move SL to entry when at 1R
        if not trail["breakeven_moved"] and r_multiple >= breakeven_r and risk > 0:
            new_sl = entry
            success = await self._update_sl(symbol, pos, new_sl)
            if success:
                trail["breakeven_moved"] = True
                actions_taken.append(f"SL moved to breakeven ({entry:.4f})")
                await self._notify(
                    f"SL Breakeven: {symbol} | SL: {entry:.4f} | R: {r_multiple:.1f}"
                )

        # Trail: activate trailing stop after 1.5R
        if trail["breakeven_moved"] and r_multiple >= trail_start_r and risk > 0:
            if pos.side == "long":
                new_trail = current_price * (1 - trail_offset_pct)
            else:
                new_trail = current_price * (1 + trail_offset_pct)

            # Only move trail in favorable direction
            should_update = False
            if not trail["trail_active"]:
                should_update = True
                trail["trail_active"] = True
            elif pos.side == "long" and new_trail > trail["trail_price"]:
                should_update = True
            elif pos.side == "short" and new_trail < trail["trail_price"]:
                should_update = True

            if should_update:
                success = await self._update_sl(symbol, pos, new_trail)
                if success:
                    trail["trail_price"] = new_trail
                    actions_taken.append(f"Trailing SL: {new_trail:.4f}")

        return {
            "symbol": symbol,
            "side": pos.side,
            "entry": entry,
            "current_price": current_price,
            "pnl": current_pnl,
            "r_multiple": round(r_multiple, 2),
            "actions": actions_taken,
        }

    async def _update_sl(
        self, symbol: str, pos: Position, new_sl: float
    ) -> bool:
        """Update stop-loss for a position via exchange API.

        Uses exchange-specific SL modification. For CCXT exchanges this
        places a new stop-market order after cancelling the old one.
        """
        try:
            old_sl = pos.stop_loss or 0
            logger.info(
                "Updating SL for %s: %.4f → %.4f",
                symbol, old_sl, new_sl,
            )

            # Build exchange-specific SL params
            exchange = self.exchange
            exchange_id = getattr(exchange, "exchange_id", "")

            if exchange_id == "bitget":
                params = {"stopLossPrice": new_sl}
                if pos.take_profit:
                    params["takeProfitPrice"] = pos.take_profit
            elif exchange_id == "bybit":
                params = {"stopLoss": str(new_sl)}
                if pos.take_profit:
                    params["takeProfit"] = str(pos.take_profit)
            elif exchange_id == "binance":
                params = {"stopLoss": {"triggerPrice": new_sl}}
                if pos.take_profit:
                    params["takeProfit"] = {"triggerPrice": pos.take_profit}
            else:
                params = {"stopLoss": new_sl}
                if pos.take_profit:
                    params["takeProfit"] = pos.take_profit

            # Use CCXT's edit_order or set_position_mode to update SL
            ccxt_exchange = getattr(exchange, "exchange", None)
            if ccxt_exchange is not None and hasattr(ccxt_exchange, "set_margin_mode"):
                # Most futures exchanges: use create_order with reduceOnly stop-market
                # Cancel existing SL orders first
                try:
                    open_orders = await ccxt_exchange.fetch_open_orders(symbol)
                    for order in open_orders:
                        order_type = order.get("type", "")
                        if "stop" in order_type.lower() or "trigger" in order_type.lower():
                            await ccxt_exchange.cancel_order(order["id"], symbol)
                            logger.debug("Cancelled old SL order %s", order["id"])
                except Exception as e:
                    logger.warning("Could not cancel old SL orders for %s: %s", symbol, e)

                # Place new SL order
                side = "sell" if pos.side == "long" else "buy"
                try:
                    await ccxt_exchange.create_order(
                        symbol, "market", side, pos.amount,
                        params={
                            "stopPrice": new_sl,
                            "triggerPrice": new_sl,
                            "reduceOnly": True,
                            **params,
                        }
                    )
                except Exception:
                    # Fallback: try exchange-specific position SL endpoint
                    await ccxt_exchange.create_order(
                        symbol, "market", side, pos.amount,
                        params={"stopLossPrice": new_sl, "reduceOnly": True}
                    )

            logger.info("SL updated successfully for %s: %.4f", symbol, new_sl)
            return True

        except Exception as e:
            logger.error("Failed to update SL for %s: %s", symbol, e)
            return False

    async def close_position(
        self, symbol: str, amount_pct: float = 100.0, reason: str = ""
    ) -> bool:
        """Close a position (full or partial).

        Args:
            symbol: Trading pair
            amount_pct: Percentage to close
            reason: Reason for closing

        Returns:
            True if closed successfully.
        """
        if amount_pct <= 0 or amount_pct > 100:
            logger.error("Invalid amount_pct %.1f for %s — must be 0 < pct <= 100", amount_pct, symbol)
            return False

        try:
            result = await self.exchange.close_position(symbol, amount_pct)
        except Exception as e:
            logger.error("Failed to close position %s: %s", symbol, e)
            return False

        if result.status == "failed":
            logger.error("Close position failed for %s: %s", symbol, result.raw)
            return False

        # Clean up trail state
        if amount_pct >= 100 and symbol in self._trail_state:
            del self._trail_state[symbol]

        # Journal
        if self.journal:
            try:
                await self.journal.record_exit(
                    symbol=symbol,
                    exit_price=result.price,
                    amount_pct=amount_pct,
                    reason=reason,
                )
            except Exception as e:
                logger.error("Journal exit record failed: %s", e)

        # Notify
        close_type = "Tam" if amount_pct >= 100 else f"%{amount_pct:.0f}"
        msg = (
            f"Pozisyon Kapatildi\n"
            f"Pair: {symbol}\n"
            f"Kapanis: {close_type}\n"
            f"Fiyat: {result.price:.4f}\n"
            f"Sebep: {reason or 'Manuel'}"
        )
        await self._notify(msg)

        logger.info(
            "Position closed: %s | %.0f%% @ %.4f | reason: %s",
            symbol, amount_pct, result.price, reason,
        )
        return True

    async def get_pnl_summary(self) -> dict:
        """Get P&L summary for all open positions.

        Returns:
            Dict with total_pnl, position_count, positions list.
        """
        try:
            positions = await self.exchange.get_open_positions()
        except Exception as e:
            logger.error("Failed to get positions for PnL: %s", e)
            return {"total_pnl": 0.0, "position_count": 0, "positions": []}

        total_pnl = 0.0
        pos_list = []

        for pos in positions:
            total_pnl += pos.unrealized_pnl
            pos_list.append({
                "symbol": pos.symbol,
                "side": pos.side,
                "entry": pos.entry_price,
                "amount": pos.amount,
                "pnl": pos.unrealized_pnl,
                "leverage": pos.leverage,
            })

        return {
            "total_pnl": round(total_pnl, 2),
            "position_count": len(pos_list),
            "positions": pos_list,
        }

    async def _notify(self, message: str) -> None:
        """Send notification if notifier is available."""
        if self.notifier:
            try:
                await self.notifier(message)
            except Exception as e:
                logger.error("Notification failed: %s", e)
