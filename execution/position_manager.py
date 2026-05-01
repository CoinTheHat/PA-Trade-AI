"""
Position Manager — monitors and manages open positions.

Handles plan-order-based TP/SL lifecycle:
  - SL + TP1 plan orders placed at entry (by OrderManager)
  - TP1 fill → cancel old SL → new SL@entry (BE) → TP2 plan order
  - TP2/SL executed by exchange automatically
"""

import asyncio
import json
import os
import time
from typing import Optional

from core.utils import get_logger
from exchange.base_exchange import BaseExchange, Position

logger = get_logger(__name__)

TRAIL_STATE_FILE = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "data", "trail_state.json",
)


class PositionManager:
    """Monitors open positions and manages trailing stops."""

    def __init__(
        self,
        exchange: BaseExchange,
        risk_config: Optional[dict] = None,
        journal=None,
        notifier=None,
        db=None,
    ):
        """
        Args:
            exchange: Connected exchange instance
            risk_config: Risk config with trailing_stop params
            journal: TradeJournal instance
            notifier: Notification callback async fn(message)
            db: DatabaseManager for persistent trail_state (Railway ephemeral FS)
        """
        self.exchange = exchange
        self.risk_config = risk_config or {}
        self.journal = journal
        self.notifier = notifier
        self.db = db

        # Per-symbol lifecycle state (aligned with backtest 3-phase logic):
        #   tp1_taken: bool — 1/3 partial close done
        #   be_moved: bool  — buffered BE activated at 1.5R
        #   trail_active: bool — trailing stop active (only after be_moved)
        #   trail_price: float — current trailing SL level
        #   original_amount: float — position size before partial
        #   tp2: float|None — TP2 target price
        self._trail_state: dict[str, dict] = {}
        self._load_trail_state()

    def _load_trail_state(self) -> None:
        """Load trail state from disk (fallback — DB is authoritative on Railway)."""
        if os.path.exists(TRAIL_STATE_FILE):
            try:
                with open(TRAIL_STATE_FILE, "r") as f:
                    self._trail_state = json.load(f)
                logger.info("Trail state loaded from file: %d positions", len(self._trail_state))
            except Exception as e:
                logger.warning("Failed to load trail state from file: %s", e)
                self._trail_state = {}

    async def initialize_from_db(self) -> None:
        """Rehydrate trail_state from Postgres.

        Called after bot startup. Railway's filesystem is ephemeral — every
        deploy wipes data/trail_state.json. DB is the source of truth for
        open-position lifecycle tracking across deploys.

        Merge strategy: DB takes precedence over file. Any symbol present
        in DB but not file is restored; file-only symbols (shouldn't happen
        in production but possible in dev) are preserved.
        """
        if not self.db or not getattr(self.db, "is_configured", False):
            logger.info("No DB configured — trail_state file-only mode")
            return
        try:
            rows = await self.db.fetch(
                "SELECT symbol, state FROM position_trail_state"
            )
            db_state: dict[str, dict] = {}
            for r in rows:
                raw = r["state"]
                # asyncpg returns JSONB as str in some setups — normalize
                if isinstance(raw, str):
                    try:
                        raw = json.loads(raw)
                    except Exception:
                        continue
                if isinstance(raw, dict):
                    db_state[r["symbol"]] = raw
            # DB wins on conflict
            merged = dict(self._trail_state)
            merged.update(db_state)
            if len(merged) != len(self._trail_state):
                logger.info(
                    "Trail state rehydrated from DB: file=%d, db=%d, merged=%d",
                    len(self._trail_state), len(db_state), len(merged),
                )
            self._trail_state = merged
            # Persist merged state back to file cache
            self._save_trail_state()
        except Exception as e:
            logger.warning("Failed to load trail state from DB: %s", e)

    def _save_trail_state(self) -> None:
        """Persist trail state to disk AND fire async DB upsert."""
        # 1. File (cache for next startup — also primary storage in dev)
        try:
            os.makedirs(os.path.dirname(TRAIL_STATE_FILE), exist_ok=True)
            with open(TRAIL_STATE_FILE, "w") as f:
                json.dump(self._trail_state, f, indent=2)
        except Exception as e:
            logger.warning("Failed to save trail state to file: %s", e)

        # 2. DB (authoritative across Railway deploys) — fire-and-forget
        if self.db and getattr(self.db, "is_configured", False):
            try:
                loop = asyncio.get_event_loop()
                if loop.is_running():
                    asyncio.create_task(self._persist_to_db())
            except Exception as e:
                logger.debug("Skipping DB persist (no event loop): %s", e)

    async def _persist_to_db(self) -> None:
        """Upsert all current trail_state entries into Postgres.

        Also deletes DB rows for symbols no longer in memory (closed trades).
        """
        if not self.db or not getattr(self.db, "is_configured", False):
            return
        try:
            # Upsert current entries
            for symbol, state in self._trail_state.items():
                await self.db.execute(
                    """INSERT INTO position_trail_state (symbol, state, updated_at)
                       VALUES ($1, $2::jsonb, NOW())
                       ON CONFLICT (symbol) DO UPDATE
                       SET state = EXCLUDED.state, updated_at = NOW()""",
                    symbol, json.dumps(state),
                )
            # Prune rows not in current memory state (closed trades)
            if self._trail_state:
                await self.db.execute(
                    "DELETE FROM position_trail_state WHERE symbol != ALL($1::text[])",
                    list(self._trail_state.keys()),
                )
            else:
                await self.db.execute("DELETE FROM position_trail_state")
        except Exception as e:
            logger.warning("Failed to persist trail state to DB: %s", e)

    async def check_positions(self) -> list[dict]:
        """Check all open positions and apply management rules.

        Also cleans up trail_state for positions that no longer exist
        (closed by SL/TP2 plan orders on exchange).

        Returns:
            List of status dicts for each position.
        """
        try:
            positions = await self.exchange.get_open_positions()
        except Exception as e:
            # SAFETY: fetch failed completely — DO NOT cleanup trail_state
            # on empty/errored fetch. This prevents false-positive
            # "position gone" detection from API hiccups / WAF 405.
            logger.error("Failed to fetch positions: %s — SKIP trail_state cleanup this cycle", e)
            return []

        # Hedge-mode side guard. In hedge mode the same symbol can hold a long
        # AND a short position simultaneously (e.g. Algola opens a short on
        # AVAX while we hold a long). Two failure modes to prevent:
        #   1) trail.direction != pos.side: would manage foreign position with
        #      our trail (wrong SL/TP). DEFINITE foreign.
        #   2) no trail at all: ambiguous — could be ours (trail lost on crash)
        #      or Algola's. In hedge mode safer to skip than risk taking over
        #      Algola's position; in one-way mode keep legacy auto-create
        #      (only one position per symbol is possible anyway).
        is_hedge = getattr(self.exchange, "_bitget_hedge_mode", False)
        if not hasattr(self, "_unregistered_warned"):
            self._unregistered_warned: set[tuple[str, str]] = set()
        managed_positions = []
        for pos in positions:
            sym_keys = (pos.symbol, pos.symbol.split(":")[0] if ":" in pos.symbol else pos.symbol)
            our_trail = None
            for k in sym_keys:
                if k in self._trail_state:
                    our_trail = self._trail_state[k]
                    break
            if our_trail is None:
                if is_hedge:
                    key = (pos.symbol, pos.side)
                    if key not in self._unregistered_warned:
                        self._unregistered_warned.add(key)
                        logger.warning(
                            "Hedge mode: unregistered %s %s position — skipping (foreign?). "
                            "Use /track if this is a bot-owned trade with lost trail.",
                            pos.symbol, pos.side,
                        )
                        await self._notify(
                            f"ℹ️ {pos.symbol} {pos.side.upper()}: kayıtsız pozisyon görüldü, "
                            f"hedge mode'da yabancı varsayılıp atlanıyor. Bizimse /track ile ekle."
                        )
                    continue
                # one-way mode: fall through to legacy auto-create in _manage_position
            else:
                trail_dir = our_trail.get("direction")
                if trail_dir and trail_dir != pos.side:
                    logger.debug(
                        "Skip foreign %s position (side=%s, our trail direction=%s)",
                        pos.symbol, pos.side, trail_dir,
                    )
                    continue
            managed_positions.append(pos)

        results = []
        for pos in managed_positions:
            status = await self._manage_position(pos)
            results.append(status)

        # ── Pending limit entry check: cancel if price has moved past TP_mid ──
        # If our limit entry hasn't filled and price has already reached TP_mid
        # (1.5R from entry), the trade thesis is invalid — fiyat zone'a dönmeden
        # gitmiş demek. Filling later puts us in a worse position than planned
        # (often results in immediate retrace into SL — APT 2026-04-29 incident).
        await self._cancel_stale_pending_entries(positions)

        # Clean up trail_state — match (symbol, side) so a foreign opposite-side
        # position on the same symbol doesn't keep our trail "alive" forever.
        open_keys: set[tuple[str, str]] = set()
        for pos in positions:
            base = pos.symbol.split(":")[0] if ":" in pos.symbol else pos.symbol
            open_keys.add((pos.symbol, pos.side))
            open_keys.add((base, pos.side))
        # Backward-compat: keep the symbol-only set for trails missing direction
        open_symbols = set()
        for pos in managed_positions:
            open_symbols.add(pos.symbol)
            base = pos.symbol.split(":")[0] if ":" in pos.symbol else pos.symbol
            open_symbols.add(base)

        # SAFETY PRINCIPLE: NEVER clear trail_state on uncertainty.
        # Only clear when price clearly confirms SL/TP2/BE outcome.
        # If position disappears but price is in the middle, keep waiting
        # forever — the next cycle will retry. This prevents false closures
        # from API hiccups and avoids false "SL hit" notifications.

        closed = []
        for sym in list(self._trail_state.keys()):
            trail_dir = self._trail_state[sym].get("direction")
            # Side-aware visibility check: only "visible" if the open position
            # matches our recorded direction. Prevents Algola's opposite-side
            # position on the same symbol from keeping our trail alive.
            if trail_dir:
                visible = (sym, trail_dir) in open_keys
            else:
                visible = sym in open_symbols  # legacy trails without direction
            if visible:
                # Position visible — reset miss counter silently
                self._trail_state[sym]["_missed_scans"] = 0
                continue

            trail = self._trail_state[sym]
            # Skip cleanup for trades with no plan orders yet (pending limit entry)
            if not trail.get("sl_order_id") and not trail.get("tp1_order_id"):
                continue

            # Position not in open list — could be:
            #   (a) API hiccup — fetch missed it, position still open
            #   (b) SL plan order fired — price at/past SL level
            #   (c) TP2 plan order fired — price at/past TP2 level
            #   (d) BE stopout after TP1 — price near entry
            # We distinguish via mark/last price. If uncertain: keep waiting.
            missed = trail.get("_missed_scans", 0) + 1
            trail["_missed_scans"] = missed

            entry_px = trail.get("entry_price", 0) or 0
            # register_trade stores SL under "initial_sl" — old "sl"/"stop_loss"
            # keys never existed, so this fallback was always 0 (cleanup never
            # detected SL outcome → manually-closed positions lived forever in
            # trail_state, getting re-saved each cycle). Fixed 2026-04-30.
            sl_px = trail.get("initial_sl", 0) or trail.get("sl", 0) or trail.get("stop_loss", 0) or 0
            tp1_px = trail.get("tp1", 0) or 0
            tp_mid_px = trail.get("tp_mid", 0) or 0
            tp2_px = trail.get("tp2", 0) or 0  # TP_final in 3-TP
            direction = trail.get("direction", "long")
            tp1_taken = trail.get("tp1_taken", False)
            tp_mid_taken = trail.get("tp_mid_taken", False)
            is_3tp_pos = trail.get("tp_mid") is not None

            last_price = 0.0
            try:
                tk = await self.exchange.get_ticker(sym)
                last_price = getattr(tk, "last", 0) or 0
            except Exception:
                last_price = 0.0

            outcome = None  # None = uncertain, keep waiting
            if last_price > 0:
                if direction == "long":
                    if sl_px > 0 and last_price <= sl_px * 1.001:
                        outcome = "SL"
                    elif tp2_px > 0 and last_price >= tp2_px * 0.999:
                        outcome = "TP_FINAL" if is_3tp_pos else "TP2"
                    elif tp_mid_taken and entry_px > 0 and abs(last_price - entry_px) / entry_px < 0.003:
                        # 3-TP: TP_mid taken AND price near entry → breakeven_after_mid
                        outcome = "BE_MID"
                    elif tp1_taken and entry_px > 0 and abs(last_price - entry_px) / entry_px < 0.003:
                        outcome = "BE"
                else:  # short
                    if sl_px > 0 and last_price >= sl_px * 0.999:
                        outcome = "SL"
                    elif tp2_px > 0 and last_price <= tp2_px * 1.001:
                        outcome = "TP_FINAL" if is_3tp_pos else "TP2"
                    elif tp_mid_taken and entry_px > 0 and abs(last_price - entry_px) / entry_px < 0.003:
                        outcome = "BE_MID"
                    elif tp1_taken and entry_px > 0 and abs(last_price - entry_px) / entry_px < 0.003:
                        outcome = "BE"

            if outcome is None:
                # After 30 misses (~5 min at 10s cycle) with valid last_price and
                # position consistently absent, treat as manual close. Without
                # this, manually-closed trades whose price isn't near any
                # trigger lived in trail_state forever, re-saving each cycle.
                if missed >= 30 and last_price > 0:
                    outcome = "MANUAL_CLOSE"
                    logger.info(
                        "Position %s manually closed (miss=%d last=%.6f) — cleaning up trail_state",
                        sym, missed, last_price,
                    )
                else:
                    # UNCERTAIN — keep trail_state, retry next cycle. NO notification.
                    # Handles API hiccups: position reappears → counter resets.
                    logger.warning(
                        "Position %s not visible (miss %d) price=%.6f [sl=%.6f tp1=%.6f tp2=%.6f] "
                        "— outcome uncertain, will retry (trail_state PRESERVED)",
                        sym, missed, last_price, sl_px, tp1_px, tp2_px,
                    )
                    continue

            # Clear outcome detected → clean up + notify + record
            logger.info(
                "Position gone: %s (%s) after %d miss(es) last=%.6f sl=%.6f tp2=%.6f",
                sym, outcome, missed, last_price, sl_px, tp2_px,
            )
            await self._notify(f"📊 Pozisyon kapandı: {sym} ({outcome})")
            # Cancel any plan orders still resting on the exchange before we drop
            # trail_state. Whichever leg fired (SL/TP_mid/TP_final), the others
            # remain orphaned; left alone they fire later with no position and
            # produce "No positions to close" failures (BTC 2026-05-01: orphan
            # TP plan from earlier trade fired on price retrace).
            for oid_field, plan_kind in (
                ("sl_order_id", "loss_plan"),
                ("tp1_order_id", "profit_plan"),
                ("tp_mid_order_id", "profit_plan"),
                ("tp_final_order_id", "profit_plan"),
                ("tp2_order_id", "profit_plan"),
            ):
                oid = trail.get(oid_field, "")
                if not oid:
                    continue
                try:
                    if oid_field.startswith("tp") and hasattr(self.exchange, "cancel_limit_reduce_order"):
                        await self.exchange.cancel_limit_reduce_order(oid, sym)
                    elif hasattr(self.exchange, "cancel_plan_order"):
                        await self.exchange.cancel_plan_order(oid, sym, plan_type=plan_kind)
                except Exception as _ce:
                    logger.warning("Orphan cleanup: cancel %s=%s for %s failed: %s", oid_field, oid[:8], sym, _ce)
            try:
                await self._record_bot_exit(sym, trail, outcome)
            except Exception as _e:
                logger.warning("record_bot_exit failed for %s: %s", sym, _e)
            del self._trail_state[sym]
            closed.append(sym)
        if closed:
            self._save_trail_state()

        return results

    async def _cancel_stale_pending_entries(self, open_positions: list) -> None:
        """Cancel pending limit entries whose price has already passed TP_mid.

        Trail with entry_order_id set + sl_order_id empty + no open position
        for that (symbol, side) = pending limit entry. If current_price has
        crossed TP_mid (1.5R), trade thesis is invalid → cancel order and
        clean up trail.

        Why TP_mid as gate?
        - TP1 (0.8R) is small enough that natural retest can still happen
        - TP_mid (1.5R) signals price has left the zone meaningfully
        - Beyond this, "limit fill on retrace" usually leads to SL hit
          (APT 2026-04-29: limit filled after run-up, then went straight to SL)
        """
        if not self._trail_state:
            return

        # Build (symbol, side) set of currently open positions
        open_keys: set[tuple[str, str]] = set()
        for pos in open_positions:
            base = pos.symbol.split(":")[0] if ":" in pos.symbol else pos.symbol
            open_keys.add((pos.symbol, pos.side))
            open_keys.add((base, pos.side))

        for sym in list(self._trail_state.keys()):
            trail = self._trail_state[sym]
            entry_oid = trail.get("entry_order_id", "")
            tp_mid = trail.get("tp_mid")
            direction = trail.get("direction", "long")
            entry_px = trail.get("entry_price", 0)

            # Pending = has entry_order_id, no SL placed yet, no open position
            if not entry_oid:
                continue
            if trail.get("sl_order_id"):
                continue  # entry filled (SL got placed) — not pending anymore
            if (sym, direction) in open_keys:
                continue  # position is open — also not pending

            if not tp_mid or not entry_px:
                continue  # missing data — can't gate

            # Get current price
            try:
                ticker = await self.exchange.get_ticker(sym)
                current_price = getattr(ticker, "last", 0) or 0
            except Exception:
                continue
            if current_price <= 0:
                continue

            # Has price crossed TP_mid?
            crossed = (
                (direction == "long" and current_price >= tp_mid)
                or (direction == "short" and current_price <= tp_mid)
            )
            if not crossed:
                continue

            # Verify order is actually still pending (not filled in the gap
            # between get_open_positions and now). If it filled, leave the
            # trail intact so _manage_position can run next cycle.
            try:
                ccxt_ex = getattr(self.exchange, "exchange", None)
                if ccxt_ex is not None:
                    order_now = await ccxt_ex.fetch_order(entry_oid, sym)
                    o_status = (order_now.get("status") or "").lower()
                    o_filled = float(order_now.get("filled") or 0)
                    if o_status in ("closed", "filled") or o_filled > 0:
                        logger.info(
                            "Pending entry %s for %s filled mid-cycle (status=%s filled=%.6f) — "
                            "keeping trail for management",
                            entry_oid[:8], sym, o_status, o_filled,
                        )
                        # Clear entry_order_id so we don't re-check; next cycle
                        # _manage_position will pick up the open position.
                        trail["entry_order_id"] = ""
                        self._save_trail_state()
                        continue
            except Exception as _foe:
                logger.debug("Pre-cancel fetch_order failed for %s: %s", entry_oid, _foe)
                # Don't proceed with cancel if we can't verify state — safer to
                # retry next cycle than to risk deleting trail for a filled order.
                continue

            logger.warning(
                "Pending limit %s %s past TP_mid (price=%.6f tp_mid=%.6f) — cancelling order %s",
                sym, direction, current_price, tp_mid, entry_oid[:8],
            )
            cancel_ok = False
            try:
                await self.exchange.cancel_order(entry_oid, sym)
                cancel_ok = True
                await self._notify(
                    f"⏭️ {sym} {direction.upper()}: limit emir iptal — fiyat TP_mid'i ({tp_mid:.4f}) "
                    f"geçti, retrace fill riski yüksek. Setup kaçırıldı."
                )
            except Exception as e:
                # Cancel could fail because order just filled in this tiny window
                # → re-verify status before nuking trail.
                logger.warning("Cancel pending entry %s failed: %s — verifying", entry_oid, e)
                try:
                    if ccxt_ex is not None:
                        recheck = await ccxt_ex.fetch_order(entry_oid, sym)
                        rs = (recheck.get("status") or "").lower()
                        rf = float(recheck.get("filled") or 0)
                        if rs in ("closed", "filled") or rf > 0:
                            logger.info(
                                "Cancel race: %s actually filled — keeping trail",
                                entry_oid[:8],
                            )
                            trail["entry_order_id"] = ""
                            self._save_trail_state()
                            continue
                except Exception:
                    pass

            # Mark cancelled in DB if we have a tracker (only when we know
            # it's not a fill)
            try:
                if hasattr(self, "signal_tracker") and self.signal_tracker:
                    await self.signal_tracker.mark_auto_trade_failed(
                        sym, direction, "stale_limit_past_tp_mid",
                    )
            except Exception:
                pass
            if sym in self._trail_state:
                del self._trail_state[sym]
            self._save_trail_state()

    def register_trade(
        self, symbol: str,
        tp1: float | None = None,
        tp2: float | None = None,
        tp_mid: float | None = None,
        tp_final: float | None = None,
        original_amount: float = 0.0,
        initial_sl: float = 0.0,
        sl_order_id: str = "",
        tp1_order_id: str = "",
        entry_order_id: str = "",
        entry_price: float = 0.0,
        direction: str = "long",
    ) -> None:
        """Register a new trade for lifecycle tracking.

        2026-04-29: Added 3-TP support (tp_mid + tp_final).
        - Legacy 2-TP: pass tp2 only (tp_mid=None) — old TP1→TP2 flow
        - 3-TP: pass tp_mid (1.5R) + tp_final (mevcut TP2, 2.5R cap) — TP1→TP_mid→TP_final flow

        Resets any stale state from previous trades on the same symbol.
        Called by the scanner/main loop after OrderManager.execute_signal().
        """
        # Backward-compat: if only tp2 provided, treat as legacy 2-TP
        if tp_final is None and tp2 is not None:
            tp_final = tp2
        if tp2 is None and tp_final is not None:
            tp2 = tp_final  # alias

        self._trail_state[symbol] = {
            "tp1": tp1,
            "tp_mid": tp_mid,        # 3-TP: 1.5R intermediate (None for legacy 2-TP)
            "tp_final": tp_final,    # 3-TP: final target (= old tp2)
            "tp2": tp2,              # backward-compat alias = tp_final
            "original_amount": original_amount,
            "initial_sl": initial_sl,
            "tp1_taken": False,
            "tp_mid_taken": False,   # 3-TP: True after TP_mid fills
            "be_moved": False,
            "trail_active": False,
            "trail_price": 0.0,
            "breakeven_moved": False,
            "sl_order_id": sl_order_id,
            "tp1_order_id": tp1_order_id,
            "tp_mid_order_id": "",   # 3-TP: TP_mid plan order ID
            "tp_final_order_id": "", # 3-TP: TP_final plan order ID (placed after TP_mid fills)
            "tp2_order_id": "",      # backward-compat alias
            "entry_order_id": entry_order_id,  # pending limit entry — empty after fill
            "entry_price": entry_price,
            "direction": direction,
        }
        self._save_trail_state()

    async def _manage_position(self, pos: Position) -> dict:
        """Apply plan-order-based management rules to a position.

        Phase 1 — TP1 plan order fills → cancel old SL → new SL@entry (BE) → TP2 plan
        Phase 2 — TP2 plan order fills → position closed by exchange
        SL plan order fills → position closed by exchange

        All TP/SL are exchange plan orders — no price polling needed for execution.
        This method monitors plan order state and handles transitions.
        """
        symbol = pos.symbol
        entry = pos.entry_price
        current_pnl = pos.unrealized_pnl

        # Get mark price (preferred for TP/SL triggers — less manipulation-prone
        # than last trade price, matches what Bitget's plan orders use).
        # Falls back to ticker.last then entry if both unavailable.
        current_price = 0.0
        try:
            raw = getattr(pos, "raw", {}) or {}
            mp = raw.get("markPrice") or raw.get("info", {}).get("markPrice")
            if mp:
                current_price = float(mp)
        except Exception:
            pass
        if not current_price:
            try:
                ticker = await self.exchange.get_ticker(symbol)
                current_price = ticker.last
            except Exception:
                current_price = entry  # Fallback

        # Calculate R multiple
        state = self._trail_state.get(symbol, {})
        initial_sl = state.get("initial_sl", pos.stop_loss)
        risk = abs(entry - initial_sl) if initial_sl else 0
        r_multiple = 0.0

        if risk > 0:
            if pos.side == "long":
                r_multiple = (current_price - entry) / risk
            else:
                r_multiple = (entry - current_price) / risk

        # Resolve symbol key — trail_state uses clean symbol (e.g., "SOL/USDT")
        # but exchange returns swap symbol (e.g., "SOL/USDT:USDT")
        state_key = symbol
        if state_key not in self._trail_state:
            base = symbol.split(":")[0] if ":" in symbol else symbol
            if base in self._trail_state:
                # Migrate to resolved symbol key
                self._trail_state[symbol] = self._trail_state.pop(base)
                self._save_trail_state()
                state_key = symbol
            else:
                # Truly unregistered (legacy/manual) — init minimal state
                self._trail_state[symbol] = {
                    "tp1_taken": False,
                    "be_moved": False,
                    "trail_active": False,
                    "trail_price": 0.0,
                    "initial_sl": pos.stop_loss,
                    "tp1": None,
                    "tp2": None,
                    "original_amount": pos.amount,
                    "breakeven_moved": False,
                    "sl_order_id": "",
                    "tp1_order_id": "",
                    "tp2_order_id": "",
                    "entry_price": entry,
                    "direction": pos.side,
                }
        trail = self._trail_state[symbol]

        actions_taken = []

        # ── Phase 0: Place initial plan orders if deferred (limit entry just filled) ──
        # Guard: skip if we're already past TP1 transition — a Phase 1 failure should
        # NOT trigger Phase 0 (which uses full-size initial_sl, wrong after TP1 partial).
        if (
            not trail.get("sl_order_id")
            and not trail.get("tp1_taken")
            and trail.get("initial_sl")
            and hasattr(self.exchange, "create_plan_order")
        ):
            # Use REAL position amount from exchange (pos.amount), not stale trail state
            actual_amount = pos.amount
            # Update trail with real amount for later TP2 sizing
            trail["original_amount"] = actual_amount
            close_side = "sell" if trail.get("direction", pos.side) == "long" else "buy"

            # SL via pos_loss (position-level, full-close) — order-level loss_plan
            # silently fires with Bitget 22002 in hedge mode (BTC SHORT 2026-05-01
            # incident). pos_loss bypasses the broken reduceOnly close path.
            sl_ok = False
            last_err = None
            for attempt in range(3):
                try:
                    sl_result = await self.exchange.create_position_sl(
                        symbol=symbol,
                        side=close_side,
                        trigger_price=trail["initial_sl"],
                    )
                    if sl_result.order_id and sl_result.status != "failed":
                        trail["sl_order_id"] = sl_result.order_id
                        actions_taken.append(f"Deferred SL pos_loss placed ({sl_result.order_id[:8]})")
                        logger.info("Deferred SL pos_loss placed for %s: %s", symbol, sl_result.order_id)
                        sl_ok = True
                        # If software SL was active from previous failed attempts, clear it
                        if trail.get("software_sl_active"):
                            trail["software_sl_active"] = False
                            trail["software_sl_warned"] = False
                            await self._notify(
                                f"✅ {symbol}: Exchange SL yerleşti — software SL devre dışı."
                            )
                        break
                except Exception as e:
                    last_err = e
                    logger.warning("Deferred SL attempt %d failed for %s: %s", attempt + 1, symbol, e)
                if attempt < 2:
                    await asyncio.sleep(1)

            if not sl_ok:
                # Exchange SL placement failed 3× — instead of emergency-closing a
                # potentially profitable position, activate SOFTWARE SL fallback.
                # Next ticks will (a) retry Phase 0 SL placement and (b) check if
                # price has crossed initial_sl and market-close if so.
                # Extract real error (raw["error"]) since create_plan_order swallows exceptions
                err_msg = last_err
                if err_msg is None and 'sl_result' in locals():
                    try:
                        err_msg = sl_result.raw.get("error", "unknown")
                    except Exception:
                        err_msg = "unknown"
                logger.error(
                    "DEFERRED SL FAILED for %s — activating SOFTWARE SL fallback (err=%s)",
                    symbol, err_msg,
                )
                if not trail.get("software_sl_warned"):
                    await self._notify(
                        f"⚠️ {symbol}: Exchange SL konulamadı — SOFTWARE SL aktif. "
                        f"Pozisyon açık, bot fiyat takibi yapıyor. Sebep: {err_msg}"
                    )
                    trail["software_sl_warned"] = True
                trail["software_sl_active"] = True
                self._save_trail_state()
                # Do NOT return — fall through so software SL check runs this tick too
                # (in case price already crossed SL during the failed retry window)

            # TP1 plan order (1/3 size) — only place once, guard against duplicates
            # across Phase 0 retries when SL repeatedly fails.
            tp1_price = trail.get("tp1")
            if tp1_price and not trail.get("tp1_order_id"):
                await asyncio.sleep(0.5)  # Rate limit
                tp1_amount = actual_amount / 3.0
                try:
                    tp1_result = await self.exchange.create_limit_reduce_order(
                        symbol=symbol,
                        side=close_side,
                        amount=tp1_amount,
                        price=tp1_price,
                    )
                    if tp1_result.order_id and tp1_result.status != "failed":
                        trail["tp1_order_id"] = tp1_result.order_id
                        actions_taken.append(f"Deferred TP1 limit placed ({tp1_result.order_id[:8]})")
                except Exception as e:
                    logger.warning("Deferred TP1 limit failed for %s: %s", symbol, e)

            self._save_trail_state()

        # ── Software SL fallback check ──
        # If exchange SL placement failed and software_sl_active is set, monitor
        # price every tick and market-close if SL level is crossed. This prevents
        # closing potentially profitable positions just because plan orders fail.
        if trail.get("software_sl_active") and not trail.get("sl_order_id"):
            sw_sl = trail.get("initial_sl")
            direction = trail.get("direction", pos.side)
            sl_hit = False
            if sw_sl and direction == "long" and current_price <= sw_sl:
                sl_hit = True
            elif sw_sl and direction == "short" and current_price >= sw_sl:
                sl_hit = True
            if sl_hit:
                logger.error(
                    "SOFTWARE SL triggered for %s: price=%.6f crossed sl=%.6f",
                    symbol, current_price, sw_sl,
                )
                await self._notify(
                    f"🛑 {symbol}: Software SL tetiklendi @ {current_price:.4f} "
                    f"(SL {sw_sl:.4f}) — market close"
                )
                try:
                    # Hedge mode: regular reduceOnly close via create_order fails
                    # with "No position to close" 22002 (Bitget v2 hedge mode
                    # quirk — verified in 2026-04-30 test). Use closePositions
                    # endpoint instead, which closes by holdSide directly.
                    is_hedge = getattr(self.exchange, "_bitget_hedge_mode", False)
                    if is_hedge and self.exchange.exchange_id == "bitget":
                        base_sym = symbol.split(":")[0] if ":" in symbol else symbol
                        bitget_sym = base_sym.replace("/", "")  # AVAX/USDT → AVAXUSDT
                        cp = await self.exchange.exchange.privateMixPostV2MixOrderClosePositions({
                            "symbol": bitget_sym,
                            "productType": "USDT-FUTURES",
                            "holdSide": pos.side,
                        })
                        if cp.get("code") == "00000":
                            if symbol in self._trail_state:
                                del self._trail_state[symbol]
                            self._save_trail_state()
                        else:
                            logger.error("Software SL close FAILED for %s: %s", symbol, cp)
                            await self._notify(f"🚨🚨 Software SL kapatma başarısız: {symbol} — MANUEL KAPAT!")
                    else:
                        # One-way mode: regular create_order with reduceOnly
                        sw_close_side = "sell" if pos.side == "long" else "buy"
                        close_result = await self.exchange.create_order(
                            symbol=symbol,
                            side=sw_close_side,
                            order_type="market",
                            amount=pos.amount,
                            params={"reduceOnly": True},
                        )
                        if close_result.status == "failed":
                            logger.error("Software SL close FAILED for %s: %s", symbol, close_result.raw)
                            await self._notify(f"🚨🚨 Software SL kapatma başarısız: {symbol} — MANUEL KAPAT!")
                        else:
                            if symbol in self._trail_state:
                                del self._trail_state[symbol]
                            self._save_trail_state()
                except Exception as e:
                    logger.error("Software SL close exception for %s: %s", symbol, e)
                    await self._notify(f"🚨🚨 Software SL exception: {symbol} — MANUEL KAPAT! {e}")
                return {
                    "symbol": symbol, "side": pos.side, "entry": entry,
                    "current_price": current_price, "pnl": current_pnl,
                    "r_multiple": r_multiple, "tp1_taken": False, "be_moved": False,
                    "trail_active": False, "actions": actions_taken + ["software_sl_triggered"],
                }

        # ── Phase 0.25: Detect position growth (limit order filled more after initial protection) ──
        # If current position > stored original_amount by >5%, the limit order filled
        # additional amount after we set up SL/TP1. Log warning so we notice; a full
        # resize requires cancelling and re-placing both orders.
        _orig = trail.get("original_amount", 0) or 0
        if _orig > 0 and not trail.get("tp1_taken") and pos.amount > _orig * 1.05:
            if not trail.get("_amount_drift_warned"):
                drift_pct = (pos.amount - _orig) / _orig * 100
                logger.error(
                    "POSITION DRIFT for %s: pos=%.6f > original=%.6f (+%.1f%%) — "
                    "extra amount NOT covered by SL/TP1",
                    symbol, pos.amount, _orig, drift_pct,
                )
                await self._notify(
                    f"⚠️ {symbol}: pozisyon büyüdü (%{drift_pct:.1f}) — SL/TP1 eski miktar için! Manuel kontrol et."
                )
                trail["_amount_drift_warned"] = True
                self._save_trail_state()

        # ── Phase 0.5: SL exists but TP1 missing → retry TP1 placement ──
        # Covers the case where initial OrderManager placed SL ok but TP1 failed,
        # OR where Phase 0 placed SL but TP1 exception raised.
        if (
            trail.get("sl_order_id")
            and not trail.get("tp1_order_id")
            and not trail.get("tp1_taken")
            and trail.get("tp1")
            and hasattr(self.exchange, "create_plan_order")
        ):
            close_side_r = "sell" if trail.get("direction", pos.side) == "long" else "buy"
            original_amount_r = trail.get("original_amount") or pos.amount
            if original_amount_r > 0:
                tp1_amount_r = original_amount_r / 3.0
                try:
                    tp1_retry = await self.exchange.create_limit_reduce_order(
                        symbol=symbol,
                        side=close_side_r,
                        amount=tp1_amount_r,
                        price=trail["tp1"],
                    )
                    if tp1_retry.order_id and tp1_retry.status != "failed":
                        trail["tp1_order_id"] = tp1_retry.order_id
                        actions_taken.append(f"TP1 retry placed ({tp1_retry.order_id[:8]})")
                        logger.info("TP1 retry placed for %s: %s", symbol, tp1_retry.order_id)
                        self._save_trail_state()
                    else:
                        logger.warning("TP1 retry failed for %s — will retry next cycle", symbol)
                except Exception as _tp1re:
                    logger.warning("TP1 retry exception for %s: %s", symbol, _tp1re)

        # ── Phase 0.75: Defensive SL re-placement ──
        # If trail believes SL is set but exchange shows order is gone (e.g. partial
        # stop-LIMIT trigger that didn't fully fill, manual cancel, exchange glitch),
        # re-place SL at appropriate level. Without this, position can sit open with
        # NO protection (SUI 2026-04-30 incident — stop-LIMIT partial trigger left
        # 1/3 of position with zero SL coverage).
        sl_check_id = trail.get("sl_order_id")
        # ── ONE-SHOT FORENSIC: dump pos.raw + plan-orders ONCE per restart ──
        # Run on the first cycle where this position appears in this process
        # so we can see what Bitget returns for pos_loss without spamming.
        # Marker is process-local (resets on restart) — class-level set.
        if sl_check_id and pos.amount > 0 and not getattr(self, "_forensic_dumped", set()).__contains__(symbol):
            if not hasattr(self, "_forensic_dumped"):
                self._forensic_dumped = set()
            self._forensic_dumped.add(symbol)
            try:
                raw_info = (getattr(pos, "raw", {}) or {}).get("info", {}) or {}
                sl_fields = {k: raw_info.get(k) for k in raw_info.keys() if any(t in k.lower() for t in ('stop','tp','sl','trigger','plan'))}
                logger.warning(
                    "FORENSIC[%s]: pos.stop_loss=%s, pos.raw.info SL-related fields=%s",
                    symbol, getattr(pos, "stop_loss", None), sl_fields,
                )
                if hasattr(self.exchange, "get_plan_orders"):
                    plist = await self.exchange.get_plan_orders(symbol)
                    logger.warning(
                        "FORENSIC[%s]: get_plan_orders returned %s items, ids=%s",
                        symbol,
                        "None" if plist is None else len(plist),
                        [str(p.get("id", "") or (p.get("info", {}) or {}).get("orderId", "")) for p in (plist or [])][:10],
                    )
            except Exception as _fe:
                logger.warning("FORENSIC[%s] dump failed: %s", symbol, _fe)
        # Cooldown: skip defensive RE-PLACE for 30 min after a re-place.
        _last_replace = trail.get("_sl_replace_at", 0) or 0
        in_cooldown = (time.time() - _last_replace) < 1800
        replace_count = trail.get("_sl_replace_count", 0) or 0
        defensive_disabled = replace_count >= 3
        if defensive_disabled and not trail.get("_defensive_disabled_alerted"):
            await self._notify(
                f"🛑 {symbol}: Defensive SL re-place 3× tetiklendi, devre dışı. "
                f"Bitget'ten SL'i manuel kontrol et — gerçek mi yok mu doğrula!"
            )
            trail["_defensive_disabled_alerted"] = True
            self._save_trail_state()
        if (
            sl_check_id
            and pos.amount > 0
            and not trail.get("software_sl_active")
            and not in_cooldown
            and not defensive_disabled
            and hasattr(self.exchange, "create_position_sl")
        ):
            try:
                # Source of truth: position object's stop_loss field (Bitget
                # exposes pos_loss as position.stopLossPrice via CCXT). If it's
                # > 0, the exchange has an SL attached — we're protected, no
                # need to look up plan orders by id. This avoids the entire
                # plan-list endpoint inconsistency (CCXT's bitget mapping
                # silently returns empty for pos_loss planType — ADA 2026-
                # 05-01 spam loop). Plan-list is fallback only.
                sl_alive = True  # Default safe — only flip on definitive evidence
                sl_status = "unknown"
                pos_sl_px = getattr(pos, "stop_loss", None) or 0
                # FORENSIC: dump position.raw on first miss so we can see what
                # fields Bitget actually returns for pos_loss SL. Removed once
                # detection is fixed.
                if not pos_sl_px:
                    raw_keys = list((getattr(pos, "raw", {}) or {}).keys())
                    raw_info = (getattr(pos, "raw", {}) or {}).get("info", {}) or {}
                    info_keys = list(raw_info.keys())
                    relevant = {k: raw_info.get(k) for k in info_keys if "stop" in k.lower() or "tp" in k.lower() or "sl" in k.lower() or "trigger" in k.lower() or "plan" in k.lower()}
                    logger.warning(
                        "FORENSIC pos.raw for %s: stop_loss=%s, raw_keys=%s, info_keys_with_sl=%s, sl_fields=%s",
                        symbol, pos_sl_px, raw_keys[:10], [k for k in info_keys if any(t in k.lower() for t in ('stop','tp','sl','trigger','plan'))], relevant,
                    )
                if pos_sl_px and pos_sl_px > 0:
                    sl_alive = True
                    sl_status = f"pos.stopLoss={pos_sl_px:.6f}"
                else:
                    # Fallback: query plan-order list and look up by id.
                    try:
                        plan_list = await self.exchange.get_plan_orders(symbol)
                    except Exception as _ge:
                        plan_list = None
                        logger.warning("Defensive SL: get_plan_orders failed for %s: %s", symbol, _ge)
                    if plan_list is not None:
                        found = None
                        for po in plan_list:
                            if str(po.get("id", "")) == str(sl_check_id):
                                found = po
                                break
                            info = po.get("info", {}) or {}
                            if str(info.get("orderId", "")) == str(sl_check_id) or str(info.get("planOrderId", "")) == str(sl_check_id):
                                found = po
                                break
                        if found is None:
                            sl_alive = False
                            sl_status = "missing (pos.stopLoss=0, not in plan_list)"
                        else:
                            st = (found.get("status") or "").lower()
                            sl_alive = st in ("open", "untriggered", "new", "live", "")
                            sl_status = f"plan_list:{st or 'unknown'}"
                # Diagnostic on missing detection
                if not sl_alive:
                    pl_count = len(plan_list) if 'plan_list' in locals() and plan_list is not None else -1
                    logger.warning(
                        "Defensive SL: %s for %s (stored_id=%s, pos.stopLoss=%s, plan_list=%d) — re-placing",
                        sl_status, symbol, sl_check_id[:12], pos_sl_px, pl_count,
                    )
                if not sl_alive:
                    # SL gone (triggered/canceled/closed) but position still open
                    # → re-place at correct level (BE if tp1_taken, else initial_sl)
                    direction_sl = trail.get("direction", pos.side)
                    close_side_sl = "sell" if direction_sl == "long" else "buy"
                    if trail.get("tp1_taken"):
                        entry_px_sl = trail.get("entry_price", entry)
                        new_sl_px = entry_px_sl * 0.9999 if direction_sl == "long" else entry_px_sl * 1.0001
                        sl_label = "BE"
                    else:
                        new_sl_px = trail.get("initial_sl", 0)
                        sl_label = "initial"
                    if new_sl_px > 0:
                        try:
                            new_sl_px = float(self.exchange.exchange.price_to_precision(symbol, new_sl_px))
                        except Exception:
                            pass
                        logger.error(
                            "DEFENSIVE SL: stored SL %s for %s is %s but position open (%.4f) — re-placing %s SL @ %.6f",
                            sl_check_id[:8], symbol, sl_status or "missing", pos.amount, sl_label, new_sl_px,
                        )
                        try:
                            rep_sl = await self.exchange.create_position_sl(
                                symbol=symbol,
                                side=close_side_sl,
                                trigger_price=new_sl_px,
                            )
                            if rep_sl.order_id and rep_sl.status != "failed":
                                trail["sl_order_id"] = rep_sl.order_id
                                trail["_sl_replace_at"] = time.time()  # Cooldown anchor
                                trail["_sl_replace_count"] = (trail.get("_sl_replace_count", 0) or 0) + 1
                                actions_taken.append(f"defensive SL re-placed @ {new_sl_px:.4f} ({rep_sl.order_id[:8]})")
                                self._save_trail_state()
                                await self._notify(
                                    f"🛡️ {symbol}: SL emri yoktu, otomatik {sl_label} SL kuruldu @ {new_sl_px:.4f}"
                                )
                            else:
                                logger.error("Defensive SL re-place FAILED for %s", symbol)
                                await self._notify(f"🚨 {symbol}: SL emri yok ve yeniden kurulamadı — MANUEL SL KOY!")
                        except Exception as _rse:
                            logger.error("Defensive SL re-place exception for %s: %s", symbol, _rse)
                            await self._notify(f"🚨 {symbol}: SL emri yok, kurma hatası: {_rse} — MANUEL SL KOY!")
            except Exception as _sce:
                # Don't silently mask — visibility matters when SL is at stake
                logger.warning("Defensive SL check exception for %s: %s", symbol, _sce)

        # ── Phase 1: Check if TP1 plan order has been filled ──
        # Two entry points: (a) fresh TP1 fill detection, (b) pending transition retry
        pending_transition = trail.get("tp1_transition_pending", False)
        tp1_filled = False
        if not trail.get("tp1_taken") and not pending_transition:
            # Price-based gate: if mark price crossed TP1, trust it and move to BE.
            # This is the source of truth — exchange order/position state can lag
            # or hedge-mode report odd sizes, but a price crossing is unambiguous.
            # Covers wick-through-TP1-without-fill too (we'd rather BE than -1R).
            tp1_price = trail.get("tp1")
            direction_p = trail.get("direction", pos.side)
            if tp1_price and current_price > 0:
                price_hit = (
                    (direction_p == "long" and current_price >= tp1_price)
                    or (direction_p == "short" and current_price <= tp1_price)
                )
                if price_hit:
                    logger.info(
                        "TP1 price hit for %s: mark=%.6f crossed tp1=%.6f (%s)",
                        symbol, current_price, tp1_price, direction_p,
                    )
                    tp1_filled = True
                    # Cancel any still-active TP1 limit so it doesn't race BE/TP2 placement.
                    tp1_id = trail.get("tp1_order_id")
                    if tp1_id:
                        try:
                            # Use cancel_limit_reduce_order which routes to plan-cancel
                            # in hedge mode (TPs are profit_plan there) or regular
                            # cancel_order in one-way mode.
                            if hasattr(self.exchange, "cancel_limit_reduce_order"):
                                await self.exchange.cancel_limit_reduce_order(tp1_id, symbol)
                            else:
                                ccxt_ex = getattr(self.exchange, "exchange", None)
                                if ccxt_ex is not None:
                                    await ccxt_ex.cancel_order(tp1_id, symbol)
                            logger.debug("TP1 order %s cancelled after price gate", tp1_id[:8])
                        except Exception as _ce:
                            # Already filled/gone — fine
                            logger.debug("TP1 cancel after price gate for %s: %s", symbol, _ce)

            # Fallback: legacy order/size based detection (kept as safety net)
            if not tp1_filled and trail.get("tp1_order_id"):
                tp1_filled = await self._is_plan_order_filled(symbol, trail["tp1_order_id"], pos)

        if tp1_filled or pending_transition:
            if tp1_filled:
                actions_taken.append(f"TP1 plan filled (1/3 closed)")
                trail["tp1_transition_pending"] = True
                self._save_trail_state()

            # Cancel old SL plan order — MUST succeed before placing new one
            old_sl_id = trail.get("sl_order_id", "")
            sl_cancelled = False
            if old_sl_id and hasattr(self.exchange, "cancel_plan_order"):
                for attempt in range(3):
                    sl_cancelled = await self.exchange.cancel_plan_order(old_sl_id, symbol, plan_type="loss_plan")
                    if sl_cancelled:
                        actions_taken.append(f"Old SL cancelled ({old_sl_id[:8]})")
                        trail["sl_order_id"] = ""  # Clear so we don't try cancelling again
                        break
                    logger.warning("SL cancel attempt %d failed for %s", attempt + 1, symbol)
                    if attempt < 2:
                        await asyncio.sleep(1)

                if not sl_cancelled:
                    logger.error("OLD SL CANCEL FAILED for %s — will retry next cycle", symbol)
                    await self._notify(f"⚠️ Eski SL iptal edilemedi: {symbol} — bir sonraki cycle'da tekrar denenecek")
                    self._save_trail_state()
                    # Keep pending_transition flag so we retry next cycle
                    return {
                        "symbol": symbol, "side": pos.side, "entry": entry,
                        "current_price": current_price, "pnl": current_pnl,
                        "r_multiple": round(r_multiple, 2),
                        "tp1_taken": False, "be_moved": False,
                        "trail_active": False, "actions": actions_taken,
                    }
            else:
                sl_cancelled = True  # No old SL to cancel

            # SL cancelled successfully — now commit TP1 transition
            trail["tp1_taken"] = True
            trail["be_moved"] = True
            trail["breakeven_moved"] = True
            trail["tp1_transition_pending"] = False

            # ── Race guard: verify position still exists before placing new orders ──
            # SL could have triggered between TP1 fill and this point, closing the position
            try:
                fresh = await self.exchange.get_open_positions(symbol)
                fresh_pos = fresh[0] if fresh else None
            except Exception as _frpe:
                logger.warning("Position refresh failed during TP1 transition for %s: %s", symbol, _frpe)
                fresh_pos = pos  # Fall back to cached
            if not fresh_pos or fresh_pos.amount <= 0:
                logger.warning(
                    "Position closed during TP1 transition for %s — skipping BE/TP2 placement",
                    symbol,
                )
                actions_taken.append("Position closed mid-transition — skipped BE/TP2")
                if symbol in self._trail_state:
                    del self._trail_state[symbol]
                self._save_trail_state()
                return {
                    "symbol": symbol, "side": pos.side, "entry": entry,
                    "current_price": current_price, "pnl": current_pnl,
                    "r_multiple": round(r_multiple, 2),
                    "tp1_taken": True, "be_moved": False,
                    "trail_active": False, "actions": actions_taken,
                }

            # Place new SL @ entry (BE) for remaining 2/3
            # Use ACTUAL position amount (post-TP1 fill) not cached estimate
            remaining_amount = fresh_pos.amount
            direction = trail.get("direction", pos.side)
            close_side = "sell" if direction == "long" else "buy"
            entry_price = trail.get("entry_price", entry)
            # Long: SL must be below mark → entry * 0.9999
            # Short: SL must be above mark → entry * 1.0001
            be_price = entry_price * 0.9999 if direction == "long" else entry_price * 1.0001
            # Safety: ensure offset is real (avoid float precision trap)
            if abs(be_price - entry_price) < (entry_price * 1e-6):
                tick = max(entry_price * 0.0001, 1e-8)
                be_price = entry_price - tick if direction == "long" else entry_price + tick
                logger.warning("BE price collapsed to entry for %s — using tick offset %.8f", symbol, tick)
            # Round to market price precision (Bitget rejects extra decimals — error 40808)
            try:
                be_price = float(self.exchange.exchange.price_to_precision(symbol, be_price))
            except Exception as _pe:
                logger.warning("price_to_precision failed for %s: %s — using raw be_price", symbol, _pe)

            # Min order size guard (prevents zero/dust plan orders)
            if remaining_amount <= 0:
                logger.error("Remaining amount is zero for %s — cannot place BE SL", symbol)
                await self._notify(f"⚠️ {symbol}: Kalan miktar sıfır, BE SL atılamadı")
                if symbol in self._trail_state:
                    del self._trail_state[symbol]
                self._save_trail_state()
                return {
                    "symbol": symbol, "side": pos.side, "entry": entry,
                    "current_price": current_price, "pnl": current_pnl,
                    "r_multiple": round(r_multiple, 2),
                    "tp1_taken": True, "be_moved": False,
                    "trail_active": False, "actions": actions_taken,
                }

            # BE SL: 3 attempts, fallback to original initial_sl if BE fails
            # Use pos_loss (position-attached SL) — does NOT consume reduceOnly slot,
            # so it coexists with TP2 limit reduceOnly without "position is insufficient".
            be_sl_ok = False
            if hasattr(self.exchange, "create_position_sl"):
                for be_attempt in range(3):
                    await asyncio.sleep(0.5)  # Rate limit: 2 req/s
                    try:
                        be_sl = await self.exchange.create_position_sl(
                            symbol=symbol,
                            side=close_side,
                            trigger_price=be_price,
                            # Stop-MARKET: avoids partial-fill on wick-then-retrace
                            # (SUI 2026-04-30 incident).
                        )
                        if be_sl.order_id and be_sl.status != "failed":
                            trail["sl_order_id"] = be_sl.order_id
                            actions_taken.append(f"BE SL @ {be_price:.4f} ({be_sl.order_id[:8]})")
                            be_sl_ok = True
                            break
                        logger.warning("BE SL attempt %d failed for %s", be_attempt + 1, symbol)
                    except Exception as e:
                        logger.warning("BE SL attempt %d error for %s: %s", be_attempt + 1, symbol, e)

                if not be_sl_ok:
                    # CRITICAL: fallback to original initial SL to at least keep position protected
                    logger.error("BE SL FAILED 3x for %s — falling back to initial SL", symbol)
                    fallback_sl = trail.get("initial_sl")
                    if fallback_sl:
                        try:
                            await asyncio.sleep(0.5)
                            fb = await self.exchange.create_position_sl(
                                symbol=symbol,
                                side=close_side,
                                trigger_price=fallback_sl,
                                # Stop-MARKET fallback: same partial-fill avoidance
                            )
                            if fb.order_id and fb.status != "failed":
                                trail["sl_order_id"] = fb.order_id
                                actions_taken.append(f"BE fallback: initial SL {fallback_sl:.4f} ({fb.order_id[:8]})")
                                await self._notify(f"⚠️ {symbol}: BE SL fail → initial SL'ye fallback")
                            else:
                                await self._notify(f"🚨 {symbol}: BE SL VE fallback SL başarısız — MANUEL KORU!")
                        except Exception as _fbe:
                            logger.error("Fallback SL exception for %s: %s", symbol, _fbe)
                            await self._notify(f"🚨 {symbol}: BE SL + fallback HATA — MANUEL KORU! {_fbe}")
                    else:
                        await self._notify(f"🚨 {symbol}: BE SL fail, initial_sl YOK — MANUEL KORU!")

            # ── 3-TP system (2026-04-29): place TP_mid (1/3 size) instead of full TP2 ──
            # Legacy 2-TP fallback: if tp_mid is None, place TP2 with 2/3 size (old behavior).
            tp_mid = trail.get("tp_mid")
            tp_final = trail.get("tp_final") or trail.get("tp2")
            is_3tp = tp_mid is not None  # True for 3-TP signals

            if is_3tp:
                # 3-TP: split remaining 2/3 into 2 legs of 1/3 each
                # Place ONLY TP_mid now (1/3 size at 1.5R). TP_final placed AFTER TP_mid fills.
                tp_target_price = tp_mid
                tp_amount = remaining_amount * 0.5 * 0.999  # half of remaining (= 1/3 of original) with safety shave
                tp_label = "TP_MID"
                trail_id_field = "tp_mid_order_id"
            else:
                # Legacy 2-TP: full remaining size at TP_final
                tp_target_price = tp_final
                tp_amount = remaining_amount * 0.999
                tp_label = "TP2"
                trail_id_field = "tp2_order_id"

            # Guard: skip placement if already placed (Phase 1 re-entry / response-lost retry safety)
            already_placed = bool(trail.get(trail_id_field))
            if tp_target_price and hasattr(self.exchange, "create_plan_order") and not already_placed:
                try:
                    tp_amount = float(self.exchange.exchange.amount_to_precision(symbol, tp_amount))
                except Exception as _ae:
                    logger.warning("amount_to_precision failed for %s: %s — using raw %.6f", symbol, _ae, tp_amount)
                if tp_amount <= 0:
                    tp_amount = remaining_amount  # fallback if rounding wiped it
                tp_ok = False
                for tp_attempt in range(3):
                    await asyncio.sleep(0.5)  # Rate limit
                    try:
                        tp_result = await self.exchange.create_limit_reduce_order(
                            symbol=symbol,
                            side=close_side,
                            amount=tp_amount,
                            price=tp_target_price,
                        )
                        if tp_result.order_id and tp_result.status != "failed":
                            trail[trail_id_field] = tp_result.order_id
                            actions_taken.append(f"{tp_label} limit @ {tp_target_price:.4f} ({tp_result.order_id[:8]})")
                            tp_ok = True
                            break
                        logger.warning("%s limit attempt %d failed for %s", tp_label, tp_attempt + 1, symbol)
                    except Exception as e:
                        logger.warning("%s plan attempt %d error for %s: %s", tp_label, tp_attempt + 1, symbol, e)
                if not tp_ok and is_3tp and tp_final:
                    # 3-TP fallback: TP_mid 3x failed (likely minSize) → place TP_final with full remaining
                    # Sacrifices the partial-close at 1.5R but preserves coverage at 2.5R
                    logger.warning("%s plan FAILED 3x for %s — falling back to TP_final with full remaining", tp_label, symbol)
                    try:
                        full_amount = float(self.exchange.exchange.amount_to_precision(symbol, remaining_amount * 0.999))
                    except Exception:
                        full_amount = remaining_amount * 0.999
                    if full_amount <= 0:
                        full_amount = remaining_amount
                    for fb_attempt in range(3):
                        await asyncio.sleep(0.5)
                        try:
                            fb_result = await self.exchange.create_limit_reduce_order(
                                symbol=symbol, side=close_side,
                                amount=full_amount, price=tp_final,
                            )
                            if fb_result.order_id and fb_result.status != "failed":
                                trail["tp2_order_id"] = fb_result.order_id  # store as TP_final
                                trail["tp_mid_skipped"] = True  # mark for outcome tracking
                                actions_taken.append(f"TP_FINAL fallback @ {tp_final:.4f} ({fb_result.order_id[:8]})")
                                await self._notify(f"⚠️ {symbol}: TP_mid minSize altı, TP_final ({tp_final:.4f}) full remaining ile kuruldu")
                                tp_ok = True
                                break
                        except Exception as e:
                            logger.warning("TP_final fallback attempt %d error for %s: %s", fb_attempt + 1, symbol, e)
                    if not tp_ok:
                        await self._notify(f"🚨 {symbol}: TP_mid + TP_final fallback ikisi de başarısız — MANUEL KAPAT!")
                elif not tp_ok:
                    logger.error("%s plan FAILED 3x for %s — will retry next cycle", tp_label, symbol)
                    await self._notify(f"⚠️ {symbol}: {tp_label} emri başarısız — sonraki cycle'da tekrar denenecek")
            elif already_placed:
                logger.info("%s already placed for %s (id=%s) — skipping duplicate placement", tp_label, symbol, trail.get(trail_id_field, "")[:8])

            placed_id = trail.get(trail_id_field, "")
            if is_3tp:
                await self._notify(
                    f"✅ TP1 Hit: {symbol} | 1/3 kapatıldı | R: {r_multiple:.1f}\n"
                    f"SL → entry ({be_price:.4f}) BE\n"
                    f"TP_mid (1.5R) plan {'✅' if placed_id else '❌'} — TP_final 1.5R sonrası eklenecek"
                )
                logger.info(
                    "TP1 plan filled for %s [3-TP] | BE SL=%s | TP_mid=%s",
                    symbol, trail.get("sl_order_id", ""), placed_id,
                )
            else:
                await self._notify(
                    f"✅ TP1 Hit: {symbol} | 1/3 kapatıldı | R: {r_multiple:.1f}\n"
                    f"SL → entry ({be_price:.4f}) BE\n"
                    f"TP2 plan {'✅' if placed_id else '❌'}"
                )
                logger.info(
                    "TP1 plan filled for %s [2-TP legacy] | BE SL=%s | TP2=%s",
                    symbol, trail.get("sl_order_id", ""), placed_id,
                )
            self._save_trail_state()

        # ── Phase 1.5: TP_mid/TP2 retry — after TP1 taken but profit order missing ──
        is_3tp_state = trail.get("tp_mid") is not None
        retry_needed = False
        retry_price = None
        retry_amount_factor = 1.0  # of pos.amount
        retry_id_field = ""
        retry_label = ""

        if is_3tp_state:
            # 3-TP: retry TP_mid (1.5R, 1/2 of remaining = 1/3 of original) only if TP_mid still pending
            # Skip retry if minSize fallback already placed TP_final with full remaining (tp_mid_skipped)
            if (
                trail.get("tp1_taken") and not trail.get("tp_mid_taken")
                and not trail.get("tp_mid_order_id")
                and not trail.get("tp_mid_skipped")  # minSize fallback path — don't retry
                and not trail.get("tp2_order_id")    # TP_final already placed (fallback) — don't retry
                and trail.get("tp_mid")
                and hasattr(self.exchange, "create_plan_order")
            ):
                retry_needed = True
                retry_price = trail["tp_mid"]
                retry_amount_factor = 0.5  # half of remaining
                retry_id_field = "tp_mid_order_id"
                retry_label = "TP_MID"
        else:
            # Legacy 2-TP: retry TP2 (full remaining)
            if (
                trail.get("tp1_taken")
                and not trail.get("tp2_order_id")
                and trail.get("tp2")
                and hasattr(self.exchange, "create_plan_order")
            ):
                retry_needed = True
                retry_price = trail["tp2"]
                retry_amount_factor = 1.0
                retry_id_field = "tp2_order_id"
                retry_label = "TP2"

        if retry_needed:
            close_side_t = "sell" if trail.get("direction", pos.side) == "long" else "buy"
            remaining_t = pos.amount * retry_amount_factor
            if remaining_t > 0:
                try:
                    remaining_t = float(self.exchange.exchange.amount_to_precision(symbol, remaining_t))
                except Exception:
                    pass
                if remaining_t > 0:
                    try:
                        retry_result = await self.exchange.create_limit_reduce_order(
                            symbol=symbol,
                            side=close_side_t,
                            amount=remaining_t,
                            price=retry_price,
                        )
                        if retry_result.order_id and retry_result.status != "failed":
                            trail[retry_id_field] = retry_result.order_id
                            actions_taken.append(f"{retry_label} retry placed ({retry_result.order_id[:8]})")
                            logger.info("%s retry placed for %s: %s", retry_label, symbol, retry_result.order_id)
                            self._save_trail_state()
                        else:
                            logger.warning("%s retry failed for %s — will retry next cycle", retry_label, symbol)
                    except Exception as _re:
                        logger.warning("%s retry exception for %s: %s", retry_label, symbol, _re)

        # ── Phase 1.7 (3-TP only): TP_mid fill detection → place TP_final ──
        # After TP1 already taken, watch for TP_mid (1.5R) to fill.
        # When TP_mid fills, place TP_final plan order for the last 1/3.
        # SL stays at BE (entry).
        if (
            is_3tp_state
            and trail.get("tp1_taken")
            and not trail.get("tp_mid_taken")
            and trail.get("tp_mid_order_id")
        ):
            tp_mid_price = trail.get("tp_mid")
            direction_p = trail.get("direction", pos.side)
            tp_mid_filled = False

            # Price-gate detection (matches TP1 logic): mark price crossed TP_mid
            if tp_mid_price and current_price > 0:
                price_hit = (
                    (direction_p == "long" and current_price >= tp_mid_price)
                    or (direction_p == "short" and current_price <= tp_mid_price)
                )
                if price_hit:
                    logger.info(
                        "TP_MID price hit for %s: mark=%.6f crossed tp_mid=%.6f",
                        symbol, current_price, tp_mid_price,
                    )
                    tp_mid_filled = True
                    # Cancel any pending TP_mid limit order (uses helper that
                    # routes to plan-cancel in hedge mode)
                    tp_mid_id = trail.get("tp_mid_order_id")
                    if tp_mid_id:
                        try:
                            if hasattr(self.exchange, "cancel_limit_reduce_order"):
                                await self.exchange.cancel_limit_reduce_order(tp_mid_id, symbol)
                            else:
                                ccxt_ex = getattr(self.exchange, "exchange", None)
                                if ccxt_ex is not None:
                                    await ccxt_ex.cancel_order(tp_mid_id, symbol)
                            logger.debug("TP_MID order %s cancelled after price gate", tp_mid_id[:8])
                        except Exception:
                            pass

            # Fallback: ask exchange directly (DO NOT use _is_plan_order_filled
            # — that fn's size check assumes TP1 expected_remaining=2/3, which
            # would falsely return True for TP_MID when only TP1 has filled
            # — AAVE 2026-04-30 incident #302: phantom TP_MID + TP_FINAL).
            if not tp_mid_filled and trail.get("tp_mid_order_id"):
                try:
                    ccxt_ex = getattr(self.exchange, "exchange", None)
                    if ccxt_ex is not None:
                        mid_order = await ccxt_ex.fetch_order(trail["tp_mid_order_id"], symbol)
                        mid_status = (mid_order.get("status") or "").lower()
                        mid_filled_qty = float(mid_order.get("filled") or 0)
                        if mid_status == "closed" and mid_filled_qty > 0:
                            logger.info(
                                "TP_MID fill confirmed for %s via fetch_order: filled=%.4f (status=%s)",
                                symbol, mid_filled_qty, mid_status,
                            )
                            tp_mid_filled = True
                except Exception as _fme:
                    logger.debug("TP_MID fetch_order failed for %s: %s", symbol, _fme)

            if tp_mid_filled:
                trail["tp_mid_taken"] = True
                actions_taken.append("TP_MID filled (1/3 closed @ 1.5R)")
                self._save_trail_state()

                # Place TP_final plan order for the LAST 1/3 (= current pos.amount after TP_mid fill)
                tp_final_price = trail.get("tp_final") or trail.get("tp2")
                if tp_final_price and hasattr(self.exchange, "create_plan_order"):
                    # Brief wait for Bitget position size to reflect TP_mid fill (race guard)
                    await asyncio.sleep(1.0)
                    try:
                        fresh = await self.exchange.get_open_positions(symbol)
                        fresh_pos = fresh[0] if fresh else None
                    except Exception:
                        fresh_pos = pos
                    if fresh_pos and fresh_pos.amount > 0:
                        close_side_f = "sell" if direction_p == "long" else "buy"
                        tp_final_amount = fresh_pos.amount * 0.999
                        try:
                            tp_final_amount = float(self.exchange.exchange.amount_to_precision(symbol, tp_final_amount))
                        except Exception:
                            pass
                        if tp_final_amount <= 0:
                            tp_final_amount = fresh_pos.amount

                        tp_final_ok = False
                        for tp_attempt in range(3):
                            await asyncio.sleep(0.5)
                            try:
                                tp_final_result = await self.exchange.create_limit_reduce_order(
                                    symbol=symbol,
                                    side=close_side_f,
                                    amount=tp_final_amount,
                                    price=tp_final_price,
                                )
                                if tp_final_result.order_id and tp_final_result.status != "failed":
                                    trail["tp_final_order_id"] = tp_final_result.order_id
                                    trail["tp2_order_id"] = tp_final_result.order_id  # backward-compat alias
                                    actions_taken.append(f"TP_FINAL limit @ {tp_final_price:.4f} ({tp_final_result.order_id[:8]})")
                                    tp_final_ok = True
                                    break
                                logger.warning("TP_FINAL limit attempt %d failed for %s", tp_attempt + 1, symbol)
                            except Exception as e:
                                logger.warning("TP_FINAL plan attempt %d error for %s: %s", tp_attempt + 1, symbol, e)
                        if not tp_final_ok:
                            logger.error("TP_FINAL plan FAILED 3x for %s — will retry next cycle", symbol)
                            await self._notify(f"⚠️ {symbol}: TP_FINAL emri başarısız — sonraki cycle'da tekrar denenecek")
                        else:
                            await self._notify(
                                f"✅ TP_MID Hit: {symbol} | 1/3 daha kapatıldı @ 1.5R | R: {r_multiple:.1f}\n"
                                f"SL hala BE\n"
                                f"TP_FINAL plan ✅ ({tp_final_price:.4f})"
                            )
                            logger.info(
                                "TP_MID filled for %s | TP_FINAL=%s",
                                symbol, trail.get("tp_final_order_id", ""),
                            )
                self._save_trail_state()

        # ── Phase 1.8 (3-TP only): TP_final retry — after TP_mid taken but TP_final missing ──
        if (
            is_3tp_state
            and trail.get("tp_mid_taken")
            and not trail.get("tp_final_order_id")
            and (trail.get("tp_final") or trail.get("tp2"))
            and hasattr(self.exchange, "create_plan_order")
        ):
            close_side_t = "sell" if trail.get("direction", pos.side) == "long" else "buy"
            remaining_t = pos.amount * 0.999  # Safety shave: avoid "position is insufficient" from rounding drift
            tp_final_price = trail.get("tp_final") or trail.get("tp2")
            if remaining_t > 0:
                try:
                    remaining_t = float(self.exchange.exchange.amount_to_precision(symbol, remaining_t))
                except Exception:
                    pass
                if remaining_t <= 0:
                    remaining_t = pos.amount  # fallback if rounding wiped it
                if remaining_t > 0:
                    try:
                        tp_final_retry = await self.exchange.create_limit_reduce_order(
                            symbol=symbol,
                            side=close_side_t,
                            amount=remaining_t,
                            price=tp_final_price,
                        )
                        if tp_final_retry.order_id and tp_final_retry.status != "failed":
                            trail["tp_final_order_id"] = tp_final_retry.order_id
                            trail["tp2_order_id"] = tp_final_retry.order_id  # backward-compat
                            actions_taken.append(f"TP_FINAL retry placed ({tp_final_retry.order_id[:8]})")
                            logger.info("TP_FINAL retry placed for %s: %s", symbol, tp_final_retry.order_id)
                            self._save_trail_state()
                    except Exception as _tre:
                        logger.warning("TP_FINAL retry exception for %s: %s", symbol, _tre)

        # ── Phase 2: TP2 / SL handled by exchange plan orders ──
        # No polling needed — exchange executes them automatically.
        # If position is gone (checked by check_positions caller), clean up state.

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

    async def _is_plan_order_filled(self, symbol: str, order_id: str, pos: Position) -> bool:
        """Check if TP1 order has been filled.

        Primary check: fetch_order → status == 'closed' with filled > 0.
        This catches the case where a Post-Only maker limit got filled by
        someone else's market order at the ask without the last-trade-price
        (and thus candle high) ever reaching TP1 — a mark-price gate alone
        would miss this. Fallback: legacy size-based verification.
        """
        if not order_id:
            return False

        # ── Primary: ask the exchange directly ──
        try:
            ccxt_ex = getattr(self.exchange, "exchange", None)
            if ccxt_ex is not None:
                order = await ccxt_ex.fetch_order(order_id, symbol)
                status = (order.get("status") or "").lower()
                filled = float(order.get("filled") or 0)
                amount = float(order.get("amount") or 0)
                # 'closed' (CCXT unified) == fully filled. Partial maker fills
                # on TP1 are unlikely given our sizing, but if >= 50% filled
                # treat it as TP1 hit — we'd rather BE than eat -1R.
                if status == "closed" and filled > 0:
                    logger.info(
                        "TP1 fill confirmed for %s via fetch_order: filled=%.4f/%.4f (status=%s)",
                        symbol, filled, amount, status,
                    )
                    return True
                if filled > 0 and amount > 0 and (filled / amount) >= 0.5:
                    logger.info(
                        "TP1 partial fill ≥50%% for %s: filled=%.4f/%.4f (status=%s) — treating as hit",
                        symbol, filled, amount, status,
                    )
                    return True
                if status in ("canceled", "rejected", "expired"):
                    logger.info(
                        "TP1 order %s %s for %s (filled=%.4f) — not a fill",
                        order_id[:8], status, symbol, filled,
                    )
                    # Don't return here — fall through to size check as safety net
        except Exception as _foe:
            logger.debug("fetch_order failed for TP1 %s/%s: %s — falling back to size check", order_id, symbol, _foe)

        try:
            # Fallback: size-based verification
            trail = self._trail_state.get(symbol, {})
            original_amount = trail.get("original_amount", 0)
            if original_amount <= 0:
                logger.warning(
                    "TP1 order %s gone but original_amount unknown for %s — cannot verify",
                    order_id[:8], symbol,
                )
                return False

            # TP1 closes 1/3 → remaining should be ~2/3 of original
            expected_remaining = original_amount * 2.0 / 3.0
            tolerance = original_amount * 0.03  # 3% — tight to avoid SL false positive
            if abs(pos.amount - expected_remaining) <= tolerance:
                logger.info(
                    "TP1 fill confirmed for %s via size: remaining=%.4f ≈ expected=%.4f",
                    symbol, pos.amount, expected_remaining,
                )
                return True

            # Position size doesn't match 2/3 — either order still pending,
            # SL hit (full close), or manual intervention. Do NOT trigger BE/TP2 flow.
            logger.info(
                "TP1 size-check: order %s pending or partial — pos=%.4f vs expected=%.4f for %s",
                order_id[:8], pos.amount, expected_remaining, symbol,
            )
            return False
        except Exception as e:
            logger.warning("Could not check plan order %s for %s: %s", order_id, symbol, e)
            return False

    async def _update_sl(
        self, symbol: str, pos: Position, new_sl: float,
        tp: float | None = None,
    ) -> bool:
        """Update stop-loss for a position via exchange API.

        Uses exchange-specific SL modification. For CCXT exchanges this
        places a new stop-market order after cancelling the old one.

        Args:
            tp: Explicit TP to set (e.g. TP2 after partial close).
                Falls back to pos.take_profit if not provided.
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
            tp_price = tp if tp is not None else pos.take_profit

            if exchange_id == "bitget":
                params = {"stopLossPrice": new_sl}
                if tp_price:
                    params["takeProfitPrice"] = tp_price
            elif exchange_id == "bybit":
                params = {"stopLoss": str(new_sl)}
                if tp_price:
                    params["takeProfit"] = str(tp_price)
            elif exchange_id == "binance":
                params = {"stopLoss": {"triggerPrice": new_sl}}
                if tp_price:
                    params["takeProfit"] = {"triggerPrice": tp_price}
            else:
                params = {"stopLoss": new_sl}
                if tp_price:
                    params["takeProfit"] = tp_price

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
                # Force isolated marginMode on raw CCXT calls (wrapper bypassed here)
                _extra = {"marginMode": "isolated"} if exchange_id == "bitget" else {}
                try:
                    await ccxt_exchange.create_order(
                        symbol, "market", side, pos.amount,
                        params={
                            "stopPrice": new_sl,
                            "triggerPrice": new_sl,
                            "reduceOnly": True,
                            **_extra,
                            **params,
                        }
                    )
                except Exception:
                    # Fallback: try exchange-specific position SL endpoint
                    await ccxt_exchange.create_order(
                        symbol, "market", side, pos.amount,
                        params={"stopLossPrice": new_sl, "reduceOnly": True, **_extra}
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
            self._save_trail_state()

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

    async def _record_bot_exit(self, symbol: str, trail: dict, outcome: str) -> None:
        """Persist real bot-trade exit to `trades` table for dashboard history.

        Called from update_all() when a tracked position disappears from exchange.
        Computes blended avg exit (partial TP1/TP_mid + final leg) and writes real PnL
        so dashboard can show actual tracking fidelity vs signal outcome.

        outcome (2-TP): 'TP2' | 'BE' | 'SL' | 'TP2_or_BE'
        outcome (3-TP): 'TP_FINAL' | 'BE' | 'BE_MID' | 'SL' | 'TP2_or_BE'
        """
        if not self.db or not getattr(self.db, "is_connected", False):
            return

        entry = trail.get("entry_price", 0) or 0
        if entry <= 0:
            return  # Can't compute PnL without entry

        tp1 = trail.get("tp1", 0) or 0
        tp_mid = trail.get("tp_mid", 0) or 0
        tp2 = trail.get("tp2", 0) or 0  # = TP_final in 3-TP
        initial_sl = trail.get("initial_sl", 0) or 0
        direction = trail.get("direction", "long")
        original_amount = trail.get("original_amount", 0) or 0
        tp1_taken = bool(trail.get("tp1_taken"))
        tp_mid_taken = bool(trail.get("tp_mid_taken"))
        tp_mid_skipped = bool(trail.get("tp_mid_skipped"))  # minSize fallback case
        is_3tp = trail.get("tp_mid") is not None

        # Blended avg exit
        # 2-TP: TP1 (1/3) + final leg (2/3)
        # 3-TP: TP1 (1/3) + TP_mid (1/3) + final leg (1/3)
        # 3-TP minSize fallback: TP1 (1/3) + TP_final (2/3) — TP_mid skipped, behaves like 2-TP
        if is_3tp:
            if tp_mid_skipped:
                # minSize fallback: only TP1 + TP_final (like 2-TP) but registered as 3-TP
                if outcome in ("TP_FINAL", "TP2") and tp1_taken and tp1 > 0 and tp2 > 0:
                    avg_exit = (tp1 + tp2 * 2) / 3
                elif outcome == "BE" and tp1_taken and tp1 > 0:
                    avg_exit = (tp1 + entry * 2) / 3
                elif outcome == "SL" and initial_sl > 0:
                    avg_exit = initial_sl
                elif outcome == "TP2_or_BE" and tp1_taken and tp1 > 0:
                    avg_exit = (tp1 + entry * 2) / 3
                else:
                    logger.info("record_bot_exit: cannot determine avg_exit for %s (3-TP minSize-fb, %s)", symbol, outcome)
                    return
            elif outcome == "TP_FINAL" and tp1_taken and tp_mid_taken and tp1 > 0 and tp_mid > 0 and tp2 > 0:
                avg_exit = (tp1 + tp_mid + tp2) / 3
            elif outcome == "BE_MID" and tp1_taken and tp_mid_taken and tp1 > 0 and tp_mid > 0:
                avg_exit = (tp1 + tp_mid + entry) / 3
            elif outcome == "BE" and tp1_taken and tp1 > 0:
                # 3-TP but BE without TP_mid hit (kept TP_mid plan, price reverted to entry)
                avg_exit = (tp1 + entry * 2) / 3
            elif outcome == "SL" and initial_sl > 0:
                avg_exit = initial_sl
            elif outcome == "TP2_or_BE" and tp1_taken and tp1 > 0:
                # Conservative: assume BE on final leg
                if tp_mid_taken and tp_mid > 0:
                    avg_exit = (tp1 + tp_mid + entry) / 3
                else:
                    avg_exit = (tp1 + entry * 2) / 3
            else:
                logger.info("record_bot_exit: cannot determine avg_exit for %s (3-TP, %s)", symbol, outcome)
                return
        else:
            # Legacy 2-TP
            if outcome == "TP2" and tp1_taken and tp1 > 0 and tp2 > 0:
                avg_exit = (tp1 * 1 + tp2 * 2) / 3
            elif outcome == "BE" and tp1_taken and tp1 > 0:
                avg_exit = (tp1 * 1 + entry * 2) / 3
            elif outcome == "SL" and initial_sl > 0:
                avg_exit = initial_sl  # TP1 öncesi full SL
            elif outcome == "TP2_or_BE" and tp1_taken and tp1 > 0:
                # Unknown final leg — conservative BE assumption
                avg_exit = (tp1 * 1 + entry * 2) / 3
            else:
                logger.info("record_bot_exit: cannot determine avg_exit for %s (%s)", symbol, outcome)
                return

        # PnL
        if direction == "long":
            pnl_usd = (avg_exit - entry) * original_amount
            pnl_pct = ((avg_exit - entry) / entry) * 100
        else:
            pnl_usd = (entry - avg_exit) * original_amount
            pnl_pct = ((entry - avg_exit) / entry) * 100

        # Fee approximation (maker TP %0.02, taker SL %0.06)
        # Full size entry is taker; exit split by outcome.
        notional_entry = entry * original_amount
        fee_entry = notional_entry * 0.0006  # entry taker (limit watcher → market)

        if outcome == "SL":
            # Full SL — taker close
            fee_exit = avg_exit * original_amount * 0.0006
        elif tp1_taken:
            third = original_amount / 3
            fee_tp1 = tp1 * third * 0.0002  # maker
            if is_3tp and tp_mid_skipped:
                # minSize fallback: TP1 maker (1/3) + TP_final maker (2/3) — like 2-TP
                if outcome in ("TP_FINAL", "TP2"):
                    fee_final = tp2 * (original_amount * 2 / 3) * 0.0002  # maker
                else:
                    # BE — stop-market taker on 2/3
                    fee_final = entry * (original_amount * 2 / 3) * 0.0006
                fee_exit = fee_tp1 + fee_final
            elif is_3tp and tp_mid_taken:
                fee_mid = tp_mid * third * 0.0002  # maker
                if outcome == "TP_FINAL":
                    fee_final = tp2 * third * 0.0002  # maker
                else:  # BE_MID — taker
                    fee_final = entry * third * 0.0006
                fee_exit = fee_tp1 + fee_mid + fee_final
            elif outcome == "TP2":
                fee_final = tp2 * (original_amount * 2 / 3) * 0.0002  # maker TP2
                fee_exit = fee_tp1 + fee_final
            else:
                # BE — stop-market taker (or 3-TP BE before TP_mid)
                rest = original_amount - third
                fee_final = entry * rest * 0.0006
                fee_exit = fee_tp1 + fee_final
        else:
            fee_exit = avg_exit * original_amount * 0.0002  # fallback maker

        fees = round(fee_entry + fee_exit, 4)
        net_pnl = round(pnl_usd - fees, 4)

        exit_reason_map = {
            "TP2": "tp2_hit",
            "TP_FINAL": "tp2_hit",  # DB schema uyumlu — 3-TP TP_final de tp2_hit kolonuna yazılır
            "BE": "be_exit",
            "BE_MID": "breakeven_after_mid",
            "SL": "sl_hit",
            "TP2_or_BE": "tp2_or_be",
            "MANUAL_CLOSE": "manual_close",
        }
        exit_reason = exit_reason_map.get(outcome, outcome.lower())

        # Normalize symbol — trail_state uses swap format (AAVE/USDT:USDT)
        # but trades.pair is stored as signal.pair (AAVE/USDT). Match both.
        base_symbol = symbol.split(":")[0] if ":" in symbol else symbol

        try:
            # Find the open trade record for this pair — try both formats
            row = await self.db.fetch_one(
                "SELECT id FROM trades WHERE pair IN ($1, $2) AND status IN ('open','signal') "
                "ORDER BY created_at DESC LIMIT 1",
                symbol, base_symbol,
            )
            if not row:
                logger.info(
                    "record_bot_exit: no open trade row for %s (or %s) — skipping",
                    symbol, base_symbol,
                )
                return

            from datetime import datetime, timezone
            now = datetime.now(timezone.utc)

            await self.db.execute(
                """UPDATE trades
                   SET status='closed', exit_price=$1, exit_time=$2,
                       exit_reason=$3, pnl=$4, pnl_pct=$5, fees=$6
                   WHERE id=$7""",
                round(avg_exit, 8), now, exit_reason,
                net_pnl, round(pnl_pct, 4), fees, row["id"],
            )
            logger.info(
                "Bot exit recorded: %s | %s @ %.6f | net PnL: $%.2f (%.2f%%) | fees: $%.2f",
                symbol, exit_reason, avg_exit, net_pnl, pnl_pct, fees,
            )
        except Exception as e:
            logger.error("record_bot_exit DB update failed for %s: %s", symbol, e)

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
        """Send notification if notifier is available (with 5s timeout)."""
        if self.notifier:
            try:
                await asyncio.wait_for(self.notifier(message), timeout=5.0)
            except asyncio.TimeoutError:
                logger.error("Notification timeout (5s): %s", message[:80])
            except Exception as e:
                logger.error("Notification failed: %s", e)
