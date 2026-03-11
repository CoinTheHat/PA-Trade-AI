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

        # Per-symbol lifecycle state (aligned with backtest 3-phase logic):
        #   tp1_taken: bool — 1/3 partial close done
        #   be_moved: bool  — buffered BE activated at 1.5R
        #   trail_active: bool — trailing stop active (only after be_moved)
        #   trail_price: float — current trailing SL level
        #   original_amount: float — position size before partial
        #   tp2: float|None — TP2 target price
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

    def register_trade(self, symbol: str, tp2: float | None = None, original_amount: float = 0.0) -> None:
        """Register a new trade's TP2 and original amount for lifecycle tracking.

        Called by the scanner/main loop after OrderManager.execute_signal().
        """
        state = self._trail_state.get(symbol, {})
        state["tp2"] = tp2
        state["original_amount"] = original_amount
        self._trail_state[symbol] = state

    async def _manage_position(self, pos: Position) -> dict:
        """Apply 3-phase management rules to a position (aligned with backtest).

        Phase 1 — TP1 partial close: close 1/3 at TP1, keep original SL
        Phase 2 — Buffered BE: at 1.5R, move SL to entry + 0.25R buffer
        Phase 3 — Trailing: 2.0x risk trail distance, only after BE
        Phase 4 — TP2 full close: close remaining at TP2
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
        # Use initial SL for risk calculation (stored in state or from position)
        state = self._trail_state.get(symbol, {})
        initial_sl = state.get("initial_sl", sl)
        risk = abs(entry - initial_sl) if initial_sl else 0
        r_multiple = 0.0

        if risk > 0:
            if pos.side == "long":
                r_multiple = (current_price - entry) / risk
            else:
                r_multiple = (entry - current_price) / risk

        # Initialize trail state
        if symbol not in self._trail_state:
            self._trail_state[symbol] = {
                "tp1_taken": False,
                "be_moved": False,
                "trail_active": False,
                "trail_price": 0.0,
                "initial_sl": sl,
                "tp2": None,
                "original_amount": pos.amount,
                # Legacy compat
                "breakeven_moved": False,
            }
        trail = self._trail_state[symbol]
        # Store initial SL on first visit
        if "initial_sl" not in trail:
            trail["initial_sl"] = sl

        tp1 = pos.take_profit  # exchange TP = TP1
        tp2 = trail.get("tp2")

        actions_taken = []

        # ── Phase 1: TP1 partial close (1/3 of position) ──
        if not trail.get("tp1_taken") and tp1 and risk > 0:
            tp1_hit = False
            if pos.side == "long" and current_price >= tp1:
                tp1_hit = True
            elif pos.side == "short" and current_price <= tp1:
                tp1_hit = True

            if tp1_hit:
                # Close 1/3 of position
                partial_pct = 100.0 / 3.0  # 33.3%
                success = await self.close_position(symbol, amount_pct=partial_pct, reason="TP1 partial (1/3)")
                if success:
                    trail["tp1_taken"] = True
                    actions_taken.append(f"TP1 partial close 1/3 @ {current_price:.4f}")
                    await self._notify(
                        f"TP1 Partial: {symbol} | 1/3 kapatıldı @ {current_price:.4f} | R: {r_multiple:.1f}\n"
                        f"SL değişmedi (deferred BE)"
                    )
                    logger.info("TP1 partial 1/3 for %s @ %.4f | SL stays at %.4f (deferred BE)", symbol, current_price, sl)

        # ── Phase 2: Buffered BE at 1.5R ──
        if trail.get("tp1_taken") and not trail.get("be_moved") and risk > 0:
            if r_multiple >= 1.5:
                # Move SL to entry + 0.25R buffer (not flat entry)
                if pos.side == "long":
                    be_sl = entry + risk * 0.25
                else:
                    be_sl = entry - risk * 0.25
                success = await self._update_sl(symbol, pos, be_sl)
                if success:
                    trail["be_moved"] = True
                    trail["breakeven_moved"] = True  # legacy compat
                    actions_taken.append(f"Buffered BE @ {be_sl:.4f} (1.5R reached)")
                    await self._notify(
                        f"Buffered BE: {symbol} | SL: {be_sl:.4f} (+0.25R buffer) | R: {r_multiple:.1f}"
                    )

        # ── Phase 3: TP2 check ──
        if trail.get("tp1_taken") and tp2 and risk > 0:
            tp2_hit = False
            if pos.side == "long" and current_price >= tp2:
                tp2_hit = True
            elif pos.side == "short" and current_price <= tp2:
                tp2_hit = True

            if tp2_hit:
                success = await self.close_position(symbol, amount_pct=100.0, reason="TP2 full close")
                if success:
                    actions_taken.append(f"TP2 full close @ {current_price:.4f}")
                    await self._notify(
                        f"TP2 Hit: {symbol} | Tamamı kapatıldı @ {current_price:.4f} | R: {r_multiple:.1f}"
                    )

        # ── Phase 4: Trailing stop (2.0x risk, only after BE) ──
        if trail.get("be_moved") and risk > 0:
            trail_distance = risk * 2.0  # aligned with backtest

            if pos.side == "long":
                new_trail = current_price - trail_distance
            else:
                new_trail = current_price + trail_distance

            # Only move trail in favorable direction
            should_update = False
            current_sl = pos.stop_loss or trail.get("trail_price", 0.0)
            if not trail.get("trail_active"):
                # First trail activation: only if new_trail > current SL
                if pos.side == "long" and new_trail > current_sl:
                    should_update = True
                    trail["trail_active"] = True
                elif pos.side == "short" and new_trail < current_sl:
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
                    actions_taken.append(f"Trailing SL: {new_trail:.4f} (2.0x risk)")

        return {
            "symbol": symbol,
            "side": pos.side,
            "entry": entry,
            "current_price": current_price,
            "pnl": current_pnl,
            "r_multiple": round(r_multiple, 2),
            "tp1_taken": trail.get("tp1_taken", False),
            "be_moved": trail.get("be_moved", False),
            "trail_active": trail.get("trail_active", False),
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
