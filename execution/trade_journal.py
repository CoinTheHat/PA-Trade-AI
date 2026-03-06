"""
Trade Journal — records all trading activity.

Uses PostgreSQL when DATABASE_URL is configured, falls back to JSON file.
All public methods are async for DB compatibility.
"""

import json
import os
import uuid
from datetime import date, datetime, timezone
from typing import Optional

from core.utils import get_logger
from core.signal_engine import Signal
from exchange.base_exchange import OrderResult

logger = get_logger(__name__)

DEFAULT_JOURNAL_PATH = "logs/trade_journal.json"


class TradeJournal:
    """Persistent trade journal — PostgreSQL or JSON fallback."""

    def __init__(self, db=None, path: str = DEFAULT_JOURNAL_PATH):
        """
        Args:
            db: DatabaseManager instance (None = JSON fallback)
            path: JSON file path (used only when db is None)
        """
        self.db = db
        self.path = path
        self._trades: list[dict] = []  # JSON fallback only

        # Load JSON if no DB
        if not self._use_db:
            self._load_json()

    @property
    def _use_db(self) -> bool:
        return self.db is not None and self.db.is_connected

    # ── JSON fallback methods ──

    def _load_json(self) -> None:
        if os.path.exists(self.path):
            try:
                with open(self.path, "r", encoding="utf-8") as f:
                    self._trades = json.load(f)
                logger.debug("Loaded %d trades from JSON", len(self._trades))
            except (json.JSONDecodeError, IOError) as e:
                logger.error("Failed to load journal: %s", e)
                self._trades = []
        else:
            self._trades = []

    def _save_json(self) -> None:
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        try:
            with open(self.path, "w", encoding="utf-8") as f:
                json.dump(self._trades, f, indent=2, default=str)
        except IOError as e:
            logger.error("Failed to save journal: %s", e)

    # ── Record operations ──

    async def record_signal(self, signal: Signal) -> str:
        """Record a new signal (before execution). Returns trade ID."""
        trade_id = f"T{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}_{uuid.uuid4().hex[:8]}_{signal.pair.replace('/', '')}_{signal.direction[0].upper()}"

        if self._use_db:
            try:
                await self.db.execute(
                    """INSERT INTO trades (id, pair, direction, entry_price, stop_loss,
                       take_profit, risk_reward, confidence, confidence_breakdown,
                       strategy_name, trigger_reason, timeframe, signal_time,
                       status, leverage, amount, metadata, ai_analysis)
                    VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15,$16,$17,$18)""",
                    trade_id, signal.pair, signal.direction,
                    signal.entry_price, signal.stop_loss,
                    json.dumps(signal.take_profit), signal.risk_reward,
                    signal.confidence_score,
                    json.dumps(signal.confidence_breakdown) if signal.confidence_breakdown else None,
                    signal.strategy_name, signal.trigger_reason, signal.timeframe,
                    signal.timestamp if isinstance(signal.timestamp, datetime) else datetime.now(timezone.utc),
                    "signal", signal.user_leverage, signal.user_amount,
                    json.dumps(signal.metadata, default=str) if signal.metadata else None,
                    json.dumps(signal.ai_analysis) if signal.ai_analysis else None,
                )
            except Exception as e:
                logger.error("DB record_signal failed: %s", e)
        else:
            trade = {
                "id": trade_id,
                "pair": signal.pair,
                "direction": signal.direction,
                "entry_price": signal.entry_price,
                "stop_loss": signal.stop_loss,
                "take_profit": signal.take_profit,
                "risk_reward": signal.risk_reward,
                "confidence_score": signal.confidence_score,
                "confidence_breakdown": signal.confidence_breakdown,
                "strategy_name": signal.strategy_name,
                "trigger_reason": signal.trigger_reason,
                "timeframe": signal.timeframe,
                "signal_time": signal.timestamp.isoformat() if isinstance(signal.timestamp, datetime) else str(signal.timestamp),
                "status": "signal",
                "leverage": signal.user_leverage,
                "amount": signal.user_amount,
                "order_id": None, "fill_price": None, "fill_time": None,
                "exit_price": None, "exit_time": None, "exit_reason": None,
                "pnl": None, "pnl_pct": None, "fees": 0.0,
                "metadata": signal.metadata,
                "ai_analysis": signal.ai_analysis,
            }
            self._trades.append(trade)
            self._save_json()

        logger.info("Signal recorded: %s | %s %s", trade_id, signal.pair, signal.direction)
        return trade_id

    async def record_entry(
        self, signal: Signal, order_result: OrderResult,
        leverage: int = 1, amount: float = 0.0, trade_id: Optional[str] = None,
    ) -> str:
        """Record a trade entry (after order filled). Returns trade ID."""
        fill_time = order_result.timestamp or datetime.now(timezone.utc).isoformat()

        if self._use_db:
            if trade_id:
                target_id = trade_id
            else:
                row = await self.db.fetch_one(
                    "SELECT id FROM trades WHERE pair=$1 AND direction=$2 AND status='signal' ORDER BY created_at DESC LIMIT 1",
                    signal.pair, signal.direction,
                )
                if row:
                    target_id = row["id"]
                else:
                    target_id = await self.record_signal(signal)

            try:
                await self.db.execute(
                    """UPDATE trades SET status='open', order_id=$1, fill_price=$2,
                       fill_time=$3, leverage=$4, amount=$5, fees=$6 WHERE id=$7""",
                    order_result.order_id, order_result.price,
                    fill_time, leverage, amount, order_result.fee, target_id,
                )
                logger.info("Entry recorded: %s | %s @ %.4f", target_id, signal.pair, order_result.price)
                return target_id
            except Exception as e:
                logger.error("DB record_entry failed: %s", e)
                return ""
        else:
            # JSON fallback
            if trade_id:
                trade = self._find_trade(trade_id)
            else:
                trade = self._find_by_signal(signal)
                if not trade:
                    trade_id = await self.record_signal(signal)
                    trade = self._find_trade(trade_id)

            if trade:
                trade["status"] = "open"
                trade["order_id"] = order_result.order_id
                trade["fill_price"] = order_result.price
                trade["fill_time"] = fill_time
                trade["leverage"] = leverage
                trade["amount"] = amount
                trade["fees"] = order_result.fee
                self._save_json()
                logger.info("Entry recorded: %s | %s @ %.4f", trade["id"], signal.pair, order_result.price)
                return trade["id"]
            return ""

    async def record_exit(
        self, symbol: str, exit_price: float,
        amount_pct: float = 100.0, reason: str = "", trade_id: Optional[str] = None,
    ) -> None:
        """Record a trade exit."""
        now = datetime.now(timezone.utc)

        if self._use_db:
            if trade_id:
                row = await self.db.fetch_one("SELECT * FROM trades WHERE id=$1", trade_id)
            else:
                row = await self.db.fetch_one(
                    "SELECT * FROM trades WHERE pair=$1 AND status='open' ORDER BY created_at DESC LIMIT 1",
                    symbol,
                )
            if not row:
                logger.warning("No open trade found for exit: %s", symbol)
                return

            fill_price = row["fill_price"] or row["entry_price"] or 0
            direction = row["direction"]
            leverage = row["leverage"] or 1
            amount = row["amount"] or 0

            if direction == "long":
                pnl_pct = ((exit_price - fill_price) / fill_price) * 100 * leverage if fill_price else 0
            else:
                pnl_pct = ((fill_price - exit_price) / fill_price) * 100 * leverage if fill_price else 0

            pnl = amount * fill_price * (pnl_pct / 100) if amount and fill_price else 0
            status = "closed" if amount_pct >= 100 else "partial_close"

            try:
                await self.db.execute(
                    """UPDATE trades SET status=$1, exit_price=$2, exit_time=$3,
                       exit_reason=$4, pnl=$5, pnl_pct=$6 WHERE id=$7""",
                    status, exit_price, now.isoformat(), reason,
                    round(pnl, 4), round(pnl_pct, 2), row["id"],
                )
                logger.info("Exit recorded: %s | %s @ %.4f | PnL: %.2f%%", row["id"], symbol, exit_price, pnl_pct)
            except Exception as e:
                logger.error("DB record_exit failed: %s", e)
        else:
            # JSON fallback
            if trade_id:
                trade = self._find_trade(trade_id)
            else:
                trade = self._find_open_by_symbol(symbol)
            if not trade:
                logger.warning("No open trade found for exit: %s", symbol)
                return

            fill_price = trade.get("fill_price", trade.get("entry_price", 0))
            direction = trade.get("direction", "long")
            leverage = trade.get("leverage", 1) or 1
            amount = trade.get("amount", 0) or 0

            if direction == "long":
                pnl_pct = ((exit_price - fill_price) / fill_price) * 100 * leverage if fill_price else 0
            else:
                pnl_pct = ((fill_price - exit_price) / fill_price) * 100 * leverage if fill_price else 0

            pnl = amount * fill_price * (pnl_pct / 100) if amount and fill_price else 0
            trade["status"] = "closed" if amount_pct >= 100 else "partial_close"
            trade["exit_price"] = exit_price
            trade["exit_time"] = now.isoformat()
            trade["exit_reason"] = reason
            trade["pnl"] = round(pnl, 4)
            trade["pnl_pct"] = round(pnl_pct, 2)
            self._save_json()
            logger.info("Exit recorded: %s | %s @ %.4f | PnL: %.2f%%", trade["id"], symbol, exit_price, pnl_pct)

    async def update_status(self, order_id: str, status: str) -> None:
        """Update trade status by order ID."""
        if self._use_db:
            try:
                await self.db.execute(
                    "UPDATE trades SET status=$1 WHERE order_id=$2", status, order_id,
                )
            except Exception as e:
                logger.error("DB update_status failed: %s", e)
        else:
            for trade in self._trades:
                if trade.get("order_id") == order_id:
                    trade["status"] = status
                    self._save_json()
                    return

    # ── Query operations ──

    async def get_daily_stats(self, target_date: Optional[str] = None) -> dict:
        """Get trading stats for a specific day."""
        if target_date is None:
            target_date = datetime.now(timezone.utc).strftime("%Y-%m-%d")

        if self._use_db:
            try:
                # asyncpg needs a proper date object, not a string
                query_date = date.fromisoformat(target_date)
                row = await self.db.fetch_one(
                    """SELECT
                        COUNT(*) as cnt,
                        COUNT(*) FILTER (WHERE pnl > 0) as wins,
                        COUNT(*) FILTER (WHERE pnl <= 0) as losses,
                        COALESCE(SUM(pnl), 0) as total_pnl,
                        COALESCE(AVG(risk_reward), 0) as avg_rr
                    FROM trades WHERE status='closed' AND exit_time::date = $1""",
                    query_date,
                )
                cnt = row["cnt"] or 0
                return {
                    "date": target_date,
                    "trade_count": cnt,
                    "wins": row["wins"] or 0,
                    "losses": row["losses"] or 0,
                    "win_rate": round((row["wins"] / cnt * 100) if cnt > 0 else 0, 1),
                    "total_pnl": round(float(row["total_pnl"]), 2),
                    "avg_rr": round(float(row["avg_rr"]), 2),
                }
            except Exception as e:
                logger.error("DB get_daily_stats failed: %s", e)

        # JSON fallback
        day_trades = [
            t for t in self._trades
            if t.get("status") == "closed" and t.get("exit_time", "").startswith(target_date)
        ]
        if not day_trades:
            return {"date": target_date, "trade_count": 0, "wins": 0, "losses": 0,
                    "win_rate": 0.0, "total_pnl": 0.0, "avg_rr": 0.0}

        wins = [t for t in day_trades if (t.get("pnl") or 0) > 0]
        losses = [t for t in day_trades if (t.get("pnl") or 0) <= 0]
        total_pnl = sum(t.get("pnl", 0) or 0 for t in day_trades)
        avg_rr = sum(t.get("risk_reward", 0) or 0 for t in day_trades) / len(day_trades)
        return {
            "date": target_date, "trade_count": len(day_trades),
            "wins": len(wins), "losses": len(losses),
            "win_rate": round(len(wins) / len(day_trades) * 100, 1),
            "total_pnl": round(total_pnl, 2), "avg_rr": round(avg_rr, 2),
        }

    async def get_all_trades(self, status: Optional[str] = None) -> list[dict]:
        """Get all trades, optionally filtered by status."""
        if self._use_db:
            try:
                if status:
                    rows = await self.db.fetch("SELECT * FROM trades WHERE status=$1 ORDER BY created_at DESC", status)
                else:
                    rows = await self.db.fetch("SELECT * FROM trades ORDER BY created_at DESC")
                return [dict(r) for r in rows]
            except Exception as e:
                logger.error("DB get_all_trades failed: %s", e)

        if status:
            return [t for t in self._trades if t.get("status") == status]
        return list(self._trades)

    async def get_open_trades(self) -> list[dict]:
        """Get currently open trades."""
        if self._use_db:
            try:
                rows = await self.db.fetch("SELECT * FROM trades WHERE status='open' ORDER BY created_at DESC")
                return [dict(r) for r in rows]
            except Exception as e:
                logger.error("DB get_open_trades failed: %s", e)
        return [t for t in self._trades if t.get("status") == "open"]

    async def get_trade_history(self, pair: Optional[str] = None, limit: int = 50) -> list[dict]:
        """Get closed trade history."""
        if self._use_db:
            try:
                if pair:
                    rows = await self.db.fetch(
                        "SELECT * FROM trades WHERE status='closed' AND pair=$1 ORDER BY exit_time DESC LIMIT $2",
                        pair, limit,
                    )
                else:
                    rows = await self.db.fetch(
                        "SELECT * FROM trades WHERE status='closed' ORDER BY exit_time DESC LIMIT $1", limit,
                    )
                return [dict(r) for r in rows]
            except Exception as e:
                logger.error("DB get_trade_history failed: %s", e)

        closed = [t for t in self._trades if t.get("status") == "closed"]
        if pair:
            closed = [t for t in closed if t.get("pair") == pair]
        return closed[-limit:]

    async def get_overall_stats(self) -> dict:
        """Get overall trading statistics."""
        if self._use_db:
            try:
                row = await self.db.fetch_one(
                    """SELECT
                        COUNT(*) as total,
                        COUNT(*) FILTER (WHERE pnl > 0) as wins,
                        COUNT(*) FILTER (WHERE pnl <= 0) as losses,
                        COALESCE(SUM(pnl), 0) as total_pnl,
                        COALESCE(AVG(pnl), 0) as avg_pnl,
                        COALESCE(MAX(pnl), 0) as best,
                        COALESCE(MIN(pnl), 0) as worst,
                        COALESCE(AVG(risk_reward), 0) as avg_rr,
                        COALESCE(SUM(pnl) FILTER (WHERE pnl > 0), 0) as gross_profit,
                        COALESCE(ABS(SUM(pnl) FILTER (WHERE pnl <= 0)), 0) as gross_loss
                    FROM trades WHERE status='closed'"""
                )
                total = row["total"] or 0
                gross_loss = float(row["gross_loss"])
                return {
                    "total_trades": total,
                    "wins": row["wins"] or 0,
                    "losses": row["losses"] or 0,
                    "win_rate": round((row["wins"] / total * 100) if total > 0 else 0, 1),
                    "total_pnl": round(float(row["total_pnl"]), 2),
                    "avg_pnl": round(float(row["avg_pnl"]), 2),
                    "best_trade": round(float(row["best"]), 2),
                    "worst_trade": round(float(row["worst"]), 2),
                    "avg_rr": round(float(row["avg_rr"]), 2),
                    "profit_factor": round(float(row["gross_profit"]) / gross_loss, 2) if gross_loss > 0 else float("inf"),
                }
            except Exception as e:
                logger.error("DB get_overall_stats failed: %s", e)

        # JSON fallback
        closed = [t for t in self._trades if t.get("status") == "closed"]
        if not closed:
            return {"total_trades": 0, "wins": 0, "losses": 0, "win_rate": 0.0,
                    "total_pnl": 0.0, "avg_pnl": 0.0, "best_trade": 0.0,
                    "worst_trade": 0.0, "avg_rr": 0.0, "profit_factor": 0.0}

        pnls = [t.get("pnl", 0) or 0 for t in closed]
        wins = [p for p in pnls if p > 0]
        losses = [p for p in pnls if p <= 0]
        gross_profit = sum(wins) if wins else 0
        gross_loss = abs(sum(losses)) if losses else 0
        return {
            "total_trades": len(closed), "wins": len(wins), "losses": len(losses),
            "win_rate": round(len(wins) / len(closed) * 100, 1),
            "total_pnl": round(sum(pnls), 2), "avg_pnl": round(sum(pnls) / len(closed), 2),
            "best_trade": round(max(pnls), 2), "worst_trade": round(min(pnls), 2),
            "avg_rr": round(sum(t.get("risk_reward", 0) or 0 for t in closed) / len(closed), 2),
            "profit_factor": round(gross_profit / gross_loss, 2) if gross_loss > 0 else float("inf"),
        }

    async def export_csv(self, output_path: str = "logs/trades_export.csv") -> str:
        """Export all trades to CSV."""
        import csv

        if self._use_db:
            trades = await self.get_all_trades()
        else:
            trades = self._trades

        if not trades:
            logger.warning("No trades to export")
            return ""

        os.makedirs(os.path.dirname(output_path) or ".", exist_ok=True)
        fields = [
            "id", "pair", "direction", "entry_price", "fill_price",
            "stop_loss", "exit_price", "risk_reward", "confidence",
            "strategy_name", "trigger_reason", "leverage", "amount",
            "pnl", "pnl_pct", "fees", "status", "signal_time",
            "fill_time", "exit_time", "exit_reason",
        ]
        with open(output_path, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
            writer.writeheader()
            for trade in trades:
                row = {k: trade.get(k) for k in fields}
                writer.writerow(row)

        logger.info("Exported %d trades to %s", len(trades), output_path)
        return output_path

    # ── JSON fallback helpers ──

    def _find_trade(self, trade_id: str) -> Optional[dict]:
        for trade in self._trades:
            if trade.get("id") == trade_id:
                return trade
        return None

    def _find_by_signal(self, signal: Signal) -> Optional[dict]:
        for trade in reversed(self._trades):
            if (trade.get("pair") == signal.pair
                    and trade.get("direction") == signal.direction
                    and trade.get("status") == "signal"):
                return trade
        return None

    def _find_open_by_symbol(self, symbol: str) -> Optional[dict]:
        for trade in reversed(self._trades):
            if trade.get("pair") == symbol and trade.get("status") == "open":
                return trade
        return None
