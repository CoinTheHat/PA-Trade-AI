"""
Approval Handler — multi-step signal approval via Telegram inline keyboards.

Flow: Signal → ONAYLA/REDDET → Leverage → Amount → Confirm → Execute
"""

import asyncio
import threading
from datetime import datetime, timezone
from typing import Optional

from core.utils import get_logger
from core.signal_engine import Signal

logger = get_logger(__name__)


class PendingSignal:
    """Tracks a signal through the approval flow."""

    def __init__(self, signal: Signal):
        self.signal = signal
        self.state = "pending"  # pending → leverage → amount → confirm → executed | rejected | expired
        self.leverage: Optional[int] = None
        self.amount_pct: Optional[int] = None
        self.message_id: Optional[int] = None
        self.chat_id: Optional[int] = None
        self.created_at = datetime.now(timezone.utc)

    @property
    def key(self) -> str:
        setup_idx = ""
        if self.signal.metadata and self.signal.metadata.get("setup_index"):
            setup_idx = f"_s{self.signal.metadata['setup_index']}"
        return f"{self.signal.pair}_{self.signal.direction}{setup_idx}"

    def is_expired(self, timeout_minutes: int = 30) -> bool:
        elapsed = (datetime.now(timezone.utc) - self.created_at).total_seconds()
        return elapsed > timeout_minutes * 60


class ApprovalHandler:
    """Manages the multi-step Telegram approval flow for signals."""

    MAX_PENDING = 50  # Prevent unbounded memory growth

    def __init__(
        self,
        order_manager=None,
        position_manager=None,
        journal=None,
        timeout_minutes: int = 30,
    ):
        """
        Args:
            order_manager: OrderManager instance for execution
            position_manager: PositionManager instance for lifecycle tracking
            journal: TradeJournal instance
            timeout_minutes: Auto-cancel after this many minutes
        """
        self.order_manager = order_manager
        self.position_manager = position_manager
        self.journal = journal
        self.timeout_minutes = timeout_minutes

        # Pending signals: key → PendingSignal
        self._pending: dict[str, PendingSignal] = {}
        self._lock = threading.Lock()

    async def add_signal(self, signal: Signal, message_id: int = 0, chat_id: int = 0) -> str:
        """Register a new signal for approval.

        Returns:
            Signal key for tracking.
        """
        # Enforce memory cap — evict oldest if full
        if len(self._pending) >= self.MAX_PENDING:
            self.cleanup_expired()
            # Still full? Remove oldest
            if len(self._pending) >= self.MAX_PENDING:
                oldest_key = min(self._pending, key=lambda k: self._pending[k].created_at)
                del self._pending[oldest_key]
                logger.warning("Evicted oldest pending signal (cap=%d): %s", self.MAX_PENDING, oldest_key)

        ps = PendingSignal(signal)
        ps.message_id = message_id
        ps.chat_id = chat_id

        self._pending[ps.key] = ps

        # Record in journal
        if self.journal:
            try:
                await self.journal.record_signal(signal)
            except Exception as e:
                logger.error("Journal record failed: %s", e)

        logger.info("Signal pending approval: %s %s", signal.pair, signal.direction)
        return ps.key

    def get_pending(self, key: str) -> Optional[PendingSignal]:
        """Get a pending signal by key."""
        ps = self._pending.get(key)
        if ps and ps.is_expired(self.timeout_minutes):
            ps.state = "expired"
            del self._pending[key]
            logger.info("Signal expired: %s", key)
            return None
        return ps

    def handle_approve(self, pair: str, direction: str) -> Optional[PendingSignal]:
        """Handle ONAYLA button press. Moves to leverage selection."""
        with self._lock:
            key = f"{pair}_{direction}"
            ps = self.get_pending(key)
            if ps:
                ps.state = "leverage"
                logger.info("Signal approved (step 1): %s", key)
            return ps

    def handle_approve_by_key(self, key: str) -> Optional[PendingSignal]:
        """Handle approval by exact key (supports setup-indexed keys like pair_dir_s1)."""
        with self._lock:
            ps = self.get_pending(key)
            if ps:
                ps.state = "leverage"
                logger.info("Signal approved (step 1): %s", key)
            return ps

    def handle_reject(self, pair: str, direction: str) -> Optional[PendingSignal]:
        """Handle REDDET button press. Cancels the signal."""
        with self._lock:
            key = f"{pair}_{direction}"
            ps = self._pending.pop(key, None)
            if ps:
                ps.state = "rejected"
                logger.info("Signal rejected: %s", key)
            return ps

    def handle_reject_by_key(self, key: str) -> Optional[PendingSignal]:
        """Handle rejection by exact key (supports setup-indexed keys)."""
        with self._lock:
            ps = self._pending.pop(key, None)
            if ps:
                ps.state = "rejected"
                logger.info("Signal rejected: %s", key)
            return ps

    def handle_leverage(
        self, pair: str, direction: str, leverage: int
    ) -> Optional[PendingSignal]:
        """Handle leverage button press. Moves to amount selection.

        Returns:
            PendingSignal if found.
        """
        with self._lock:
            key = f"{pair}_{direction}"
            ps = self.get_pending(key)
            if ps and ps.state == "leverage":
                ps.leverage = leverage
                ps.state = "amount"
                logger.info("Leverage selected: %s = %dx", key, leverage)
            return ps

    def handle_amount(
        self, pair: str, direction: str, amount_pct: int
    ) -> Optional[PendingSignal]:
        """Handle amount button press. Moves to confirmation.

        Returns:
            PendingSignal if found.
        """
        with self._lock:
            key = f"{pair}_{direction}"
            ps = self.get_pending(key)
            if ps and ps.state == "amount":
                ps.amount_pct = amount_pct
                ps.state = "confirm"
                logger.info("Amount selected: %s = %d%%", key, amount_pct)
            return ps

    def handle_back_to_leverage(
        self, pair: str, direction: str
    ) -> Optional[PendingSignal]:
        """Handle back button — return to leverage selection."""
        with self._lock:
            key = f"{pair}_{direction}"
            ps = self.get_pending(key)
            if ps:
                ps.state = "leverage"
                ps.leverage = None
                ps.amount_pct = None
            return ps

    async def handle_execute(
        self, pair: str, direction: str, balance: float = 0.0
    ) -> Optional[dict]:
        """Handle GONDER button press. Execute the trade.

        Returns:
            Execution result dict, or None on failure.
        """
        key = f"{pair}_{direction}"
        ps = self._pending.pop(key, None)

        if not ps or ps.state != "confirm":
            logger.warning("Invalid execute attempt: %s (state=%s)", key, ps.state if ps else "none")
            return None

        if not self.order_manager:
            logger.error("No order_manager configured")
            return None

        # Calculate USDT amount
        amount_usdt = balance * (ps.amount_pct / 100) if balance and ps.amount_pct else None

        # Update signal with user choices
        ps.signal.user_leverage = ps.leverage
        ps.signal.user_amount = amount_usdt
        ps.signal.user_approved = True

        try:
            result = await self.order_manager.execute_signal(
                signal=ps.signal,
                leverage=ps.leverage or 1,
                amount_usdt=amount_usdt,
            )

            # Register lifecycle data for PositionManager (3-TP system)
            if result and result.status != "failed" and self.position_manager:
                _entry_oid = ""
                if not result.raw.get("_sl_order_id"):
                    _entry_oid = result.order_id or ""
                self.position_manager.register_trade(
                    pair,
                    tp1=result.raw.get("_tp1"),
                    tp2=result.raw.get("_tp2"),
                    tp_mid=result.raw.get("_tp_mid"),       # 3-TP: 1.5R intermediate
                    tp_final=result.raw.get("_tp_final"),   # 3-TP: signal TP2 (cap 2.5R)
                    original_amount=result.raw.get("_original_amount", 0.0),
                    initial_sl=result.raw.get("_initial_sl", 0.0),
                    sl_order_id=result.raw.get("_sl_order_id", ""),
                    tp1_order_id=result.raw.get("_tp1_order_id", ""),
                    entry_order_id=_entry_oid,
                    entry_price=ps.signal.entry_price,
                    direction=ps.signal.direction,
                )

            ps.state = "executed"

            return {
                "success": result is not None and result.status != "failed",
                "order_id": result.order_id if result else "",
                "pair": pair,
                "direction": direction,
                "leverage": ps.leverage,
                "amount_pct": ps.amount_pct,
                "status": result.status if result else "failed",
            }

        except Exception as e:
            logger.error("Execution failed for %s: %s", key, e)
            return {
                "success": False,
                "error": str(e),
                "pair": pair,
                "direction": direction,
            }

    def handle_cancel(self, pair: str, direction: str) -> Optional[PendingSignal]:
        """Handle IPTAL button at any step."""
        with self._lock:
            key = f"{pair}_{direction}"
            ps = self._pending.pop(key, None)
            if ps:
                ps.state = "cancelled"
                logger.info("Signal cancelled: %s", key)
            return ps

    def cleanup_expired(self) -> list[str]:
        """Remove expired signals. Returns list of expired keys."""
        expired = []
        for key in list(self._pending.keys()):
            ps = self._pending[key]
            if ps.is_expired(self.timeout_minutes):
                ps.state = "expired"
                del self._pending[key]
                expired.append(key)

        if expired:
            logger.info("Cleaned up %d expired signals", len(expired))

        return expired

    @property
    def pending_count(self) -> int:
        return len(self._pending)

    @property
    def pending_signals(self) -> dict[str, PendingSignal]:
        return dict(self._pending)
