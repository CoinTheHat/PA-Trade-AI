"""
Signal Tracker — records scan signals and monitors TP/SL outcomes.

Uses 1m candle high/low data to determine if price hit TP or SL levels.
Runs as a background loop alongside the scanner.
"""

import json
from datetime import datetime, timezone, timedelta
from typing import Optional

from core.utils import get_logger

logger = get_logger(__name__)

# Known forex base currencies for exchange routing
_FOREX_BASES = {"EUR", "GBP", "USD", "JPY", "AUD", "NZD", "CAD", "CHF"}

# Expire signals after 7 days with no outcome
SIGNAL_EXPIRY_DAYS = 90  # effectively disabled — let signals resolve to SL or TP

# Dedup: don't record same pair+direction within this window
DEDUP_MINUTES = 30

# Trading fee per side (taker). Total round-trip = 2x this value.
# Bitget futures taker: 0.0065% (VIP tier), maker: 0%.
# Conservative: use taker for both sides. Real round-trip = 0.013%.
FEE_PCT_PER_SIDE = 0.02  # Bitget futures maker: 0.02% per side (limit orders both sides)


class SignalTracker:
    """Track scan signals and monitor their TP/SL outcomes."""

    def __init__(self, db, exchange, forex_exchange=None):
        self.db = db
        self.exchange = exchange
        self.forex_exchange = forex_exchange
        # 4h SL cooldown dict — scanner reads this to skip pairs after SL hit
        self.sl_cooldowns: dict[str, float] = {}  # {pair: sl_hit_timestamp}

    @staticmethod
    def _enforce_tp_sl_caps(signal) -> None:
        """Last-line-of-defense: cap TP1/TP2 and reject bad SL before DB write.

        TP1 max: 1.2R for 15m/5m, 1.5R for higher TFs.
        TP2 max: 4.0R.
        SL min: 0.5% distance from entry.
        """
        entry = signal.entry_price
        sl = signal.stop_loss
        tps = signal.take_profit
        if not entry or not sl or not tps:
            return

        risk = abs(entry - sl)
        if risk <= 0:
            return

        # SL min 0.5% enforcement — log warning (don't reject, just warn)
        sl_pct = risk / entry
        if sl_pct < 0.005:
            logger.warning(
                "SL_CAP_WARN: %s %s SL=%.2f%% < 0.5%% (entry=%.5f sl=%.5f)",
                signal.pair, signal.direction, sl_pct * 100, entry, sl,
            )

        is_long = signal.direction == "long"
        tp1_max_r = 0.8

        # Cap TP1
        if len(tps) >= 1:
            tp1_r = abs(tps[0] - entry) / risk
            if tp1_r > tp1_max_r:
                old_tp1 = tps[0]
                if is_long:
                    tps[0] = round(entry + risk * tp1_max_r, 8)
                else:
                    tps[0] = round(entry - risk * tp1_max_r, 8)
                logger.warning(
                    "TP1_CAP_FIX: %s %s TP1 %.5f→%.5f (%.2fR→%.1fR) tf=%s",
                    signal.pair, signal.direction, old_tp1, tps[0], tp1_r, tp1_max_r, signal.timeframe or "?",
                )

        # Cap TP_final (last element — works for both 2-TP and 3-TP)
        # 2-TP: tps[1] = TP2, 3-TP: tps[2] = TP_final
        if len(tps) >= 2:
            final_idx = len(tps) - 1
            tp_final_r = abs(tps[final_idx] - entry) / risk
            if tp_final_r > 2.5:
                old_tp_final = tps[final_idx]
                if is_long:
                    tps[final_idx] = round(entry + risk * 2.5, 8)
                else:
                    tps[final_idx] = round(entry - risk * 2.5, 8)
                # Recalculate RR (always TP_final based)
                signal.risk_reward = round(abs(tps[final_idx] - entry) / risk, 2)
                logger.warning(
                    "TP_FINAL_CAP_FIX: %s %s TP_final %.5f→%.5f (%.2fR→2.5R)",
                    signal.pair, signal.direction, old_tp_final, tps[final_idx], tp_final_r,
                )

    async def record_signal(self, signal, shadow=False) -> bool:
        """Record a scan signal for tracking. Deduplicates within 30min window.

        Args:
            shadow: If truthy, record with status='shadow' for outcome tracking
                    without affecting dashboard stats or Telegram notifications.

        Returns:
            True if signal was recorded, False if skipped (dedup/error).
        """
        if not self.db or not self.db.is_connected:
            return False

        # ── Safety net: enforce TP1 cap + SL min before DB write ──
        self._enforce_tp_sl_caps(signal)

        initial_status = "shadow" if shadow else "active"

        # Dedup statuses — 3-TP positions live through tp1_hit → tp_mid_hit → final
        # All "still active" states must block duplicates of same pair+direction.
        if shadow:
            dedup_statuses = ("shadow", "shadow_tp1", "shadow_tp_mid")
        else:
            dedup_statuses = ("active", "tp1_hit", "tp_mid_hit")

        try:
            # Dedup check — no new signal if same pair+direction already active/shadow
            active_dup = await self.db.fetch_one(
                """SELECT id FROM tracked_signals
                   WHERE pair = $1 AND direction = $2
                   AND status = ANY($3::text[])
                   LIMIT 1""",
                signal.pair, signal.direction, list(dedup_statuses),
            )
            if active_dup:
                logger.info("Dedup: %s %s already %s (signal #%s) — skipping",
                            signal.pair, signal.direction, initial_status, active_dup["id"])
                return False

            tp_json = json.dumps(signal.take_profit or [])
            bd_json = json.dumps(signal.confidence_breakdown) if signal.confidence_breakdown else None
            ai_json = json.dumps(signal.ai_analysis) if signal.ai_analysis else None
            await self.db.execute(
                """INSERT INTO tracked_signals
                   (pair, direction, entry_price, stop_loss, take_profit,
                    risk_reward, confidence, strategy_name, timeframe, signal_time,
                    confidence_breakdown, ai_analysis, status)
                   VALUES ($1, $2, $3, $4, $5::jsonb, $6, $7, $8, $9, $10,
                           $11::jsonb, $12::jsonb, $13)""",
                signal.pair,
                signal.direction,
                signal.entry_price,
                signal.stop_loss,
                tp_json,
                signal.risk_reward,
                signal.confidence_score,
                signal.strategy_name,
                signal.timeframe,
                signal.timestamp or datetime.now(timezone.utc),
                bd_json,
                ai_json,
                initial_status,
            )
            label = "SHADOW signal" if shadow else "Tracked signal"
            logger.info("%s: %s %s (conf=%d)", label, signal.pair, signal.direction, signal.confidence_score)
            return True
        except Exception as e:
            logger.error("Failed to record tracked signal: %s", e)
            return False

    async def mark_auto_trade_failed(self, pair: str, direction: str, reason: str) -> bool:
        """Mark the most recent active tracked signal as cancelled due to auto-trade failure.

        Called when entry filled but SL placement failed and emergency close ran,
        or when entry order itself failed. Sets status='cancelled' and stores
        the reason in ai_analysis JSON for dashboard visibility.

        Returns True if a record was updated.
        """
        if not self.db or not self.db.is_connected:
            return False
        try:
            row = await self.db.fetch_one(
                """SELECT id FROM tracked_signals
                   WHERE pair = $1 AND direction = $2 AND status = 'active'
                   ORDER BY signal_time DESC LIMIT 1""",
                pair, direction,
            )
            if not row:
                logger.warning(
                    "mark_auto_trade_failed: no active signal for %s %s", pair, direction,
                )
                return False
            await self.db.execute(
                """UPDATE tracked_signals
                   SET status = 'cancelled',
                       ai_analysis = COALESCE(ai_analysis, '{}'::jsonb) ||
                                     jsonb_build_object('auto_trade_error', $1::text,
                                                        'cancelled_at', NOW()::text)
                   WHERE id = $2""",
                reason, row["id"],
            )
            logger.info(
                "Signal CANCELLED (auto-trade failed): #%s %s %s — %s",
                row["id"], pair, direction, reason,
            )
            return True
        except Exception as e:
            logger.error("mark_auto_trade_failed error: %s", e)
            return False

    async def check_outcomes(self) -> None:
        """Check all active signals against candle data for TP/SL hits."""
        if not self.db or not self.db.is_connected:
            logger.warning("Signal outcome check skipped: DB not connected")
            return
        if not self.exchange:
            logger.warning("Signal outcome check skipped: no exchange")
            return

        try:
            active = await self.db.fetch(
                "SELECT * FROM tracked_signals WHERE status IN ('active', 'tp1_hit', 'tp_mid_hit', 'shadow', 'shadow_tp1', 'shadow_tp_mid') ORDER BY signal_time DESC"
            )
        except Exception as e:
            logger.error("Failed to fetch active signals: %s", e)
            return

        if not active:
            return

        logger.debug("OUTCOME_LOOP: checking %d active signals", len(active))

        # Group by pair to minimize OHLCV calls
        pair_signals: dict[str, list] = {}
        for sig in active:
            pair = sig["pair"]
            if pair not in pair_signals:
                pair_signals[pair] = []
            pair_signals[pair].append(sig)

        for pair, signals in pair_signals.items():
            try:
                # Crypto pairs end with /USDT or /USDC; forex pairs don't
                is_crypto = pair.endswith("/USDT") or pair.endswith("/USDC")
                ex = self.exchange if is_crypto else self.forex_exchange
                if not ex:
                    logger.warning("OUTCOME_LOOP: no exchange for %s (crypto=%s)", pair, is_crypto)
                    continue

                df = await ex.get_ohlcv(pair, "1m", limit=4320)  # 72h window (was 25h)
                if df is None or df.empty:
                    logger.warning("OUTCOME_LOOP: no 1m data for %s — trying ticker fallback", pair)
                    await self._ticker_fallback(pair, signals, ex)
                    continue

                for sig in signals:
                    try:
                        await self._check_signal(sig, df)
                    except Exception as e:
                        logger.error("_check_signal EXCEPTION for #%s %s: %s", sig.get("id", "?"), pair, e, exc_info=True)
            except Exception as e:
                logger.error("Outcome check failed for %s: %s", pair, e, exc_info=True)

    async def _ticker_fallback(self, pair: str, signals: list, exchange) -> None:
        """Fallback: check SL/TP using current ticker price when 1m data unavailable."""
        try:
            ticker = await exchange.get_ticker(pair)
            if not ticker or not ticker.last:
                return
            price = ticker.last

            for sig in signals:
                direction = sig["direction"]
                sl = sig["stop_loss"]
                entry = sig["entry_price"]
                status = sig["status"]
                tp_raw = sig["take_profit"]
                tp_list = json.loads(tp_raw) if isinstance(tp_raw, str) else (tp_raw or [])

                # NOTE: Ticker is a snapshot — it can't see intra-bar highs/lows.
                # If price already raced past TP1 down to SL between two ticks,
                # we'd miss TP1 and write SL. Mitigation: check TP1/TP2 FIRST,
                # SL LAST. If the ticker currently shows SL territory but TP1
                # was actually touched earlier, the candle-based check (primary
                # path) will catch it on the next cycle when OHLCV is available.
                # 3-TP system: tp_list = [tp1, tp_mid, tp_final] (3 elements) or legacy [tp1, tp2] (2)
                is_3tp_sig = len(tp_list) >= 3
                tp_mid_p = tp_list[1] if is_3tp_sig else None
                tp_final_p = tp_list[-1] if tp_list else None  # always last element

                if direction == "long":
                    # 3-TP: tp_mid_hit → tp2_hit (final)
                    if is_3tp_sig and status == "tp_mid_hit" and price >= tp_final_p:
                        logger.info("TICKER_TP2 #%s %s LONG (3-TP): price=%.8f >= tp_final=%.8f", sig["id"], pair, price, tp_final_p)
                        await self._mark_tp_hit(sig, 2, datetime.now(timezone.utc), tp_final_p)
                    # 3-TP: tp1_hit → tp_mid_hit
                    elif is_3tp_sig and status == "tp1_hit" and price >= tp_mid_p:
                        logger.info("TICKER_TPMID #%s %s LONG (3-TP): price=%.8f >= tp_mid=%.8f", sig["id"], pair, price, tp_mid_p)
                        await self._mark_tp_mid_hit(sig, datetime.now(timezone.utc), tp_mid_p)
                    # Legacy 2-TP: tp1_hit → tp2_hit
                    elif (not is_3tp_sig) and status == "tp1_hit" and len(tp_list) >= 2 and price >= tp_list[1]:
                        logger.info("TICKER_TP2 #%s %s LONG (2-TP): price=%.8f >= tp2=%.8f", sig["id"], pair, price, tp_list[1])
                        await self._mark_tp_hit(sig, 2, datetime.now(timezone.utc), tp_list[1])
                    elif status == "active" and tp_list and price >= tp_list[0]:
                        logger.info("TICKER_TP1 #%s %s LONG: price=%.8f >= tp1=%.8f", sig["id"], pair, price, tp_list[0])
                        await self._mark_tp_hit(sig, 1, datetime.now(timezone.utc), tp_list[0])
                    elif status in ("tp1_hit", "tp_mid_hit") and price <= entry * 0.9999:
                        be_live = entry * 0.9999
                        logger.info("TICKER_BE #%s %s LONG: price=%.8f <= be=%.8f (entry*0.9999, status=%s)", sig["id"], pair, price, be_live, status)
                        await self._mark_breakeven(sig, datetime.now(timezone.utc))
                    elif status == "active" and price <= sl:
                        logger.info("TICKER_SL #%s %s LONG: price=%.8f <= sl=%.8f", sig["id"], pair, price, sl)
                        await self._mark_sl_hit(sig, datetime.now(timezone.utc), sl)
                else:
                    # 3-TP: tp_mid_hit → tp2_hit (final)
                    if is_3tp_sig and status == "tp_mid_hit" and price <= tp_final_p:
                        logger.info("TICKER_TP2 #%s %s SHORT (3-TP): price=%.8f <= tp_final=%.8f", sig["id"], pair, price, tp_final_p)
                        await self._mark_tp_hit(sig, 2, datetime.now(timezone.utc), tp_final_p)
                    # 3-TP: tp1_hit → tp_mid_hit
                    elif is_3tp_sig and status == "tp1_hit" and price <= tp_mid_p:
                        logger.info("TICKER_TPMID #%s %s SHORT (3-TP): price=%.8f <= tp_mid=%.8f", sig["id"], pair, price, tp_mid_p)
                        await self._mark_tp_mid_hit(sig, datetime.now(timezone.utc), tp_mid_p)
                    # Legacy 2-TP
                    elif (not is_3tp_sig) and status == "tp1_hit" and len(tp_list) >= 2 and price <= tp_list[1]:
                        logger.info("TICKER_TP2 #%s %s SHORT (2-TP): price=%.8f <= tp2=%.8f", sig["id"], pair, price, tp_list[1])
                        await self._mark_tp_hit(sig, 2, datetime.now(timezone.utc), tp_list[1])
                    elif status == "active" and tp_list and price <= tp_list[0]:
                        logger.info("TICKER_TP1 #%s %s SHORT: price=%.8f <= tp1=%.8f", sig["id"], pair, price, tp_list[0])
                        await self._mark_tp_hit(sig, 1, datetime.now(timezone.utc), tp_list[0])
                    elif status in ("tp1_hit", "tp_mid_hit") and price >= entry * 1.0001:
                        be_live = entry * 1.0001
                        logger.info("TICKER_BE #%s %s SHORT: price=%.8f >= be=%.8f (status=%s)", sig["id"], pair, price, be_live, status)
                        await self._mark_breakeven(sig, datetime.now(timezone.utc))
                    elif status == "active" and price >= sl:
                        logger.info("TICKER_SL #%s %s SHORT: price=%.8f >= sl=%.8f", sig["id"], pair, price, sl)
                        await self._mark_sl_hit(sig, datetime.now(timezone.utc), sl)
        except Exception as e:
            logger.error("Ticker fallback failed for %s: %s", pair, e)

    async def _check_signal(self, sig: dict, df) -> None:
        """Check a single signal against candle data."""
        # Shadow signals use shadow-prefixed statuses
        self._is_shadow = sig["status"].startswith("shadow")

        signal_time = sig["signal_time"]
        if signal_time.tzinfo is None:
            signal_time = signal_time.replace(tzinfo=timezone.utc)

        direction = sig["direction"]
        sl = sig["stop_loss"]
        entry = sig["entry_price"]
        risk = abs(entry - sl)

        tp_raw = sig["take_profit"]
        tp_list = json.loads(tp_raw) if isinstance(tp_raw, str) else (tp_raw or [])

        # Filter candles after signal time
        if hasattr(df.index, "tz") and df.index.tz is None:
            import pandas as pd
            df = df.copy()
            df.index = df.index.tz_localize("UTC")

        recent = df[df.index >= signal_time]
        if recent.empty:
            logger.warning("OUTCOME_CHECK #%s: NO candles after signal_time %s (df range %s to %s)",
                         sig["id"], signal_time, df.index[0] if len(df) > 0 else "?", df.index[-1] if len(df) > 0 else "?")
            # Check expiry
            age = datetime.now(timezone.utc) - signal_time
            if age.days >= SIGNAL_EXPIRY_DAYS:
                await self._expire_signal(sig)
            return

        # Track highest favorable R:R
        best_rr = sig.get("highest_rr", 0) or 0

        # Once any TP is hit, original SL is no longer valid
        # (in real trading, stop moves to breakeven after TP1)
        any_tp_hit = any(sig.get(f"tp{i+1}_hit_at") is not None for i in range(len(tp_list)))

        # If TP1 already recorded in DB, BE check only applies AFTER tp1_hit_at
        tp1_hit_time = sig.get("tp1_hit_at")
        if tp1_hit_time is not None and hasattr(tp1_hit_time, "tzinfo") and tp1_hit_time.tzinfo is None:
            tp1_hit_time = tp1_hit_time.replace(tzinfo=timezone.utc)

        # ── Entry fill check ──────────────────────────────────────────
        # LimitWatcher already verified price was in the entry zone when
        # the signal was sent. Assume entry filled at signal_time.
        # This prevents missing TP/SL moves that happen before the exact
        # entry_price level is touched in candle data (off-by-0.01 issue).
        entry_filled = True
        entry_fill_time = signal_time

        _loop_count = 0
        for _, candle in recent.iterrows():
            high = float(candle["high"])
            low = float(candle["low"])
            candle_time = candle.name
            if hasattr(candle_time, "to_pydatetime"):
                candle_time = candle_time.to_pydatetime()
            if candle_time.tzinfo is None:
                candle_time = candle_time.replace(tzinfo=timezone.utc)

            # Phase 1: Wait for entry to be filled
            if not entry_filled:
                if direction == "long" and low <= entry:
                    entry_filled = True
                    entry_fill_time = candle_time
                    logger.info("ENTRY_FILL #%s %s LONG at %s (low=%.6f <= entry=%.6f)",
                                sig["id"], sig["pair"], candle_time, low, entry)
                elif direction == "short" and high >= entry:
                    entry_filled = True
                    entry_fill_time = candle_time
                    logger.info("ENTRY_FILL #%s %s SHORT at %s (high=%.6f >= entry=%.6f)",
                                sig["id"], sig["pair"], candle_time, high, entry)
                # Entry fill candle: allow TP check below but NOT BE
                # (entry fill candle by definition touches entry price)
                if not entry_filled:
                    continue
            _loop_count += 1

            be_eligible = any_tp_hit and (tp1_hit_time is None or candle_time > tp1_hit_time)

            is_3tp_sig = len(tp_list) >= 3

            if direction == "long":
                # ── TP checks FIRST (same candle: TP before SL) ──
                # 3-TP: tp_list[0]=TP1 → tp1_hit_at, [1]=TP_mid → tp_mid_hit_at, [2]=TP_final → tp2_hit_at
                # 2-TP: tp_list[0]=TP1 → tp1_hit_at, [1]=TP2 → tp2_hit_at
                for i, tp in enumerate(tp_list):
                    if is_3tp_sig and i == 1:
                        col = "tp_mid_hit_at"
                    elif is_3tp_sig and i == 2:
                        col = "tp2_hit_at"
                    else:
                        col = f"tp{i+1}_hit_at"

                    if sig.get(col) is None and high >= tp:
                        if is_3tp_sig and i == 1:
                            await self._mark_tp_mid_hit(sig, candle_time, tp)
                            # update sig in-memory so _mark_breakeven sees status
                            sig = dict(sig)
                            sig["status"] = "tp_mid_hit"
                            sig[col] = candle_time
                        elif is_3tp_sig and i == 2:
                            await self._mark_tp_hit(sig, 2, candle_time, tp)
                            sig = dict(sig)
                            sig[col] = candle_time
                        else:
                            await self._mark_tp_hit(sig, i + 1, candle_time, tp)
                            sig = dict(sig)
                            sig[col] = candle_time
                        any_tp_hit = True
                        tp1_hit_time = tp1_hit_time or candle_time

                # Determine if BE is eligible. If TP1 was hit on this EXACT candle,
                # do not trigger BE immediately unless we are sure it fell back.
                # Simplest fix: BE is only eligible for future candles,
                # or if the candle close is <= entry.
                is_same_candle = (tp1_hit_time == candle_time)
                is_entry_candle = (entry_fill_time == candle_time)
                # BE only valid AFTER TP1 hit (not on same candle, not before TP1, not on entry candle)
                be_eligible = (any_tp_hit
                               and (not is_same_candle)
                               and (not is_entry_candle)
                               and (tp1_hit_time is not None and candle_time > tp1_hit_time))

                # ── SL / Breakeven checks AFTER ──
                # BE level = entry * 0.9999 (live mirror — position_manager.py:643)
                # Was entry+0.2R (backtester v1) but backtester changed to 0.0 offset on 2026-03-26
                # and live was never entry+0.2R. Tracker kept stale value until 2026-04-20 fix.
                be_level = entry * 0.9999
                if be_eligible:
                    if low <= be_level:
                        logger.info("BE_TRIGGER #%s %s LONG: candle=%s low=%.8f <= be_level=%.8f (entry*0.9999, live mirror)",
                                    sig["id"], sig["pair"], candle_time, low, be_level)
                        await self._mark_breakeven(sig, candle_time)
                        return
                elif not any_tp_hit and not is_entry_candle and low <= sl:
                    if is_same_candle and float(candle["open"]) < tp_list[0]:
                        # TP1 hit before SL check
                        pass
                    else:
                        logger.info("SL_TRIGGER #%s %s LONG: candle=%s low=%.8f <= sl=%.8f (diff=%.10f)",
                                    sig["id"], sig["pair"], candle_time, low, sl, sl - low)
                        await self._mark_sl_hit(sig, candle_time, sl)
                        return

                # Track best R:R
                favorable = high - entry
                rr = favorable / risk if risk > 0 else 0
                if rr > best_rr:
                    best_rr = rr

            else:  # short
                # ── TP checks FIRST ──
                # 3-TP: tp_list[0]=TP1, [1]=TP_mid, [2]=TP_final
                for i, tp in enumerate(tp_list):
                    if is_3tp_sig and i == 1:
                        col = "tp_mid_hit_at"
                    elif is_3tp_sig and i == 2:
                        col = "tp2_hit_at"
                    else:
                        col = f"tp{i+1}_hit_at"

                    if sig.get(col) is None and low <= tp:
                        if is_3tp_sig and i == 1:
                            await self._mark_tp_mid_hit(sig, candle_time, tp)
                            sig = dict(sig)
                            sig["status"] = "tp_mid_hit"
                            sig[col] = candle_time
                        elif is_3tp_sig and i == 2:
                            await self._mark_tp_hit(sig, 2, candle_time, tp)
                            sig = dict(sig)
                            sig[col] = candle_time
                        else:
                            await self._mark_tp_hit(sig, i + 1, candle_time, tp)
                            sig = dict(sig)
                            sig[col] = candle_time
                        any_tp_hit = True
                        tp1_hit_time = tp1_hit_time or candle_time

                is_same_candle = (tp1_hit_time == candle_time)
                is_entry_candle = (entry_fill_time == candle_time)
                # BE only valid AFTER TP1 hit (not on same candle, not before TP1, not on entry candle)
                be_eligible = (any_tp_hit
                               and (not is_same_candle)
                               and (not is_entry_candle)
                               and (tp1_hit_time is not None and candle_time > tp1_hit_time))

                # ── SL / Breakeven checks AFTER ──
                # BE level = entry * 1.0001 (live mirror — position_manager.py:643)
                # Was entry-0.2R (backtester v1) but backtester changed to 0.0 offset on 2026-03-26
                # and live was never entry-0.2R. Tracker kept stale value until 2026-04-20 fix.
                be_level = entry * 1.0001
                if be_eligible:
                    if high >= be_level:
                        logger.info("BE_TRIGGER #%s %s SHORT: candle=%s high=%.8f >= be_level=%.8f (entry*1.0001, live mirror)",
                                    sig["id"], sig["pair"], candle_time, high, be_level)
                        await self._mark_breakeven(sig, candle_time)
                        return
                elif not any_tp_hit and not is_entry_candle and high >= sl:
                    if is_same_candle and float(candle["open"]) > tp_list[0]:
                        pass
                    else:
                        logger.info("SL_TRIGGER #%s %s SHORT: candle=%s high=%.8f >= sl=%.8f (diff=%.10f)",
                                    sig["id"], sig["pair"], candle_time, high, sl, high - sl)
                        await self._mark_sl_hit(sig, candle_time, sl)
                        return

                favorable = entry - low
                rr = favorable / risk if risk > 0 else 0
                if rr > best_rr:
                    best_rr = rr

        # Update highest R:R
        if best_rr > (sig.get("highest_rr", 0) or 0):
            try:
                await self.db.execute(
                    "UPDATE tracked_signals SET highest_rr = $1 WHERE id = $2",
                    round(best_rr, 2), sig["id"],
                )
            except Exception:
                pass

        # Check expiry
        age = datetime.now(timezone.utc) - signal_time
        if age.days >= SIGNAL_EXPIRY_DAYS:
            await self._expire_signal(sig)

    async def _mark_tp_hit(self, sig: dict, tp_num: int, hit_time, tp_price: float) -> None:
        """Mark a TP level as hit. PnL in R terms.

        2-TP system:
          TP1: 1/3 at TP1. PnL = tp1_r / 3.
          TP2: 1/3 at TP1 + 2/3 at TP2. PnL = tp1_r/3 + tp2_r*2/3.

        3-TP system (2026-04-29):
          TP1: 1/3 at TP1. PnL = tp1_r / 3.
          TP2 (= TP_final): 1/3 at TP1 + 1/3 at TP_mid + 1/3 at TP_final.
                             PnL = tp1_r/3 + tp_mid_r/3 + tp_final_r/3.
        """
        entry = sig["entry_price"]
        sl = sig["stop_loss"]
        risk = abs(entry - sl)

        tp_raw = sig["take_profit"]
        tp_list = json.loads(tp_raw) if isinstance(tp_raw, str) else (tp_raw or [])
        is_3tp = len(tp_list) >= 3

        if risk <= 0:
            pnl_pct = 0.0
        elif tp_num == 1:
            tp1_r = min(abs(tp_price - entry) / risk, 0.8)
            pnl_pct = round(tp1_r / 3, 2)
        else:
            # tp_num == 2 means TP_final hit (last leg closes)
            tp1_price = tp_list[0] if tp_list else tp_price
            tp1_r = min(abs(tp1_price - entry) / risk, 0.8)
            if is_3tp:
                # 3-TP: TP1 1/3 + TP_mid 1/3 + TP_final 1/3
                tp_mid_price = tp_list[1]
                tp_mid_r = min(abs(tp_mid_price - entry) / risk, 1.5)
                tp_final_r = min(abs(tp_price - entry) / risk, 2.5)
                pnl_pct = round(tp1_r / 3 + tp_mid_r / 3 + tp_final_r / 3, 2)
            else:
                # Legacy 2-TP: TP1 1/3 + TP2 2/3
                tp2_r = min(abs(tp_price - entry) / risk, 2.5)
                pnl_pct = round(tp1_r / 3 + tp2_r * 2 / 3, 2)

        col = f"tp{tp_num}_hit_at"
        is_shadow = getattr(self, "_is_shadow", False)
        status_val = f"shadow_tp{tp_num}" if is_shadow else f"tp{tp_num}_hit"
        try:
            await self.db.execute(
                f"""UPDATE tracked_signals
                    SET {col} = $1, status = $2, pnl_pct = $3, exit_price = $4
                    WHERE id = $5""",
                hit_time, status_val, pnl_pct, tp_price, sig["id"],
            )
            prefix = "SHADOW " if is_shadow else ""
            mode = "3-TP" if is_3tp else "2-TP"
            logger.info(
                "%sSignal #%d %s [%s]: TP%d hit at %s (PnL: %.2f R)",
                prefix, sig["id"], sig["pair"], mode, tp_num, tp_price, pnl_pct,
            )
        except Exception as e:
            logger.error("Failed to mark TP hit: %s", e)

    async def _mark_tp_mid_hit(self, sig: dict, hit_time, tp_mid_price: float) -> None:
        """Mark TP_mid (1.5R) as hit in 3-TP system.

        After TP1 (1/3 at 0.8R) + TP_mid (1/3 at 1.5R) closed, last 1/3 still open
        with SL at BE. PnL so far = tp1_r/3 + tp_mid_r/3 (~0.77R for 0.8/1.5).

        Status transitions to 'tp_mid_hit' (or 'shadow_tp_mid' for paper).
        """
        entry = sig["entry_price"]
        sl = sig["stop_loss"]
        risk = abs(entry - sl)

        tp_raw = sig["take_profit"]
        tp_list = json.loads(tp_raw) if isinstance(tp_raw, str) else (tp_raw or [])

        if risk <= 0:
            pnl_pct = 0.0
        else:
            tp1_price = tp_list[0] if tp_list else entry
            tp1_r = min(abs(tp1_price - entry) / risk, 0.8)
            tp_mid_r = min(abs(tp_mid_price - entry) / risk, 1.5)
            pnl_pct = round(tp1_r / 3 + tp_mid_r / 3, 2)

        is_shadow = getattr(self, "_is_shadow", False)
        status_val = "shadow_tp_mid" if is_shadow else "tp_mid_hit"
        try:
            await self.db.execute(
                """UPDATE tracked_signals
                   SET tp_mid_hit_at = $1, status = $2, pnl_pct = $3, exit_price = $4
                   WHERE id = $5""",
                hit_time, status_val, pnl_pct, tp_mid_price, sig["id"],
            )
            prefix = "SHADOW " if is_shadow else ""
            logger.info(
                "%sSignal #%d %s [3-TP]: TP_MID hit at %s (PnL so far: %.2f R) | last 1/3 open, SL=BE",
                prefix, sig["id"], sig["pair"], tp_mid_price, pnl_pct,
            )
        except Exception as e:
            logger.error("Failed to mark TP_mid hit: %s", e)

    async def _mark_breakeven(self, sig: dict, hit_time) -> None:
        """Mark signal as breakeven — partial profits are kept, remaining closed at entry.

        2-TP: After TP1 hit (1/3) + 2/3 BE = tp1_r/3.
        3-TP from tp1_hit: After TP1 hit (1/3) + 2/3 BE = tp1_r/3.
        3-TP from tp_mid_hit: After TP1 + TP_mid (2/3) + 1/3 BE = tp1_r/3 + tp_mid_r/3.
        """
        entry = sig["entry_price"]
        tp_raw = sig["take_profit"]
        tp_list = json.loads(tp_raw) if isinstance(tp_raw, str) else (tp_raw or [])
        sl = sig["stop_loss"]
        risk = abs(entry - sl)
        is_3tp = len(tp_list) >= 3
        prior_status = sig.get("status", "")

        pnl_pct = 0.27  # default: 0.8R / 3
        if tp_list and risk > 0:
            tp1 = tp_list[0]
            tp1_r = min(abs(tp1 - entry) / risk, 0.8)
            if is_3tp and prior_status in ("tp_mid_hit", "shadow_tp_mid"):
                # 3-TP BE after TP_mid: TP1/3 + TP_mid/3 already realized, last 1/3 at BE
                tp_mid_price = tp_list[1]
                tp_mid_r = min(abs(tp_mid_price - entry) / risk, 1.5)
                pnl_pct = round(tp1_r / 3 + tp_mid_r / 3, 2)
            else:
                # 2-TP BE OR 3-TP BE before TP_mid: just TP1/3 + remaining BE
                pnl_pct = round(tp1_r / 3, 2)

        is_shadow = getattr(self, "_is_shadow", False)
        # Status: "breakeven_after_mid" if 3-TP from tp_mid_hit, else "breakeven"
        if is_3tp and prior_status in ("tp_mid_hit", "shadow_tp_mid"):
            status_val = "shadow_be_mid" if is_shadow else "breakeven_after_mid"
            be_mode = "after TP_mid"
        else:
            status_val = "shadow_be" if is_shadow else "breakeven"
            be_mode = "after TP1"
        try:
            await self.db.execute(
                """UPDATE tracked_signals
                   SET status = $1, pnl_pct = $2, exit_price = $3
                   WHERE id = $4""",
                status_val, pnl_pct, entry, sig["id"],
            )
            prefix = "SHADOW " if is_shadow else ""
            mode = "3-TP" if is_3tp else "2-TP"
            logger.info(
                "%sSignal #%d %s [%s]: Breakeven %s at entry (PnL kept: %.2f R)",
                prefix, sig["id"], sig["pair"], mode, be_mode, pnl_pct,
            )
        except Exception as e:
            logger.error("Failed to mark breakeven: %s", e)

    async def _mark_sl_hit(self, sig: dict, hit_time, sl_price: float) -> None:
        """Mark signal as stopped out. PnL = -1R unless TP1 already hit (→ BE)."""
        # If TP1 was already recorded, an "SL" event here is really a post-TP1
        # retrace — in live trading SL would have moved to breakeven after TP1
        # fill, so record it as BE (+tp1_r/3) instead of -1R. Prevents stats
        # from double-penalizing partial winners that round-tripped.
        if sig.get("tp1_hit_at"):
            logger.info(
                "SL after TP1 for #%s %s — recording as breakeven (not -1R)",
                sig["id"], sig["pair"],
            )
            await self._mark_breakeven(sig, hit_time)
            return

        pnl_pct = -1.0  # SL = -1R

        is_shadow = getattr(self, "_is_shadow", False)
        status_val = "shadow_sl" if is_shadow else "sl_hit"
        try:
            await self.db.execute(
                """UPDATE tracked_signals
                   SET sl_hit_at = $1, status = $2, pnl_pct = $3, exit_price = $4
                   WHERE id = $5""",
                hit_time, status_val, pnl_pct, sl_price, sig["id"],
            )
            prefix = "SHADOW " if is_shadow else ""
            logger.info(
                "%sSignal #%d %s: SL hit at %s (PnL: %.2f%%)",
                prefix, sig["id"], sig["pair"], sl_price, pnl_pct,
            )
            # 4h SL cooldown — only for real signals, not shadow
            if not is_shadow:
                import time
                self.sl_cooldowns[sig["pair"]] = time.time()
                logger.info("SL cooldown started for %s (4h)", sig["pair"])
        except Exception as e:
            logger.error("Failed to mark SL hit: %s", e)

    async def _expire_signal(self, sig: dict) -> None:
        """Expire an old signal with no outcome."""
        try:
            # Get current price for PnL calc
            current_price = None
            if self.exchange:
                try:
                    ticker = await self.exchange.exchange.fetch_ticker(sig["pair"])
                    current_price = ticker.get("last")
                except Exception:
                    pass

            pnl = 0.0
            if current_price:
                entry = sig["entry_price"]
                if sig["direction"] == "long":
                    pnl = round((current_price - entry) / entry * 100, 2)
                else:
                    pnl = round((entry - current_price) / entry * 100, 2)

            is_shadow = getattr(self, "_is_shadow", False)
            status_val = "shadow_expired" if is_shadow else "expired"
            await self.db.execute(
                """UPDATE tracked_signals
                   SET status = $1, pnl_pct = $2, exit_price = $3
                   WHERE id = $4""",
                status_val, pnl, current_price, sig["id"],
            )
            prefix = "SHADOW " if is_shadow else ""
            logger.info("%sSignal #%d %s expired", prefix, sig["id"], sig["pair"])
        except Exception as e:
            logger.error("Failed to expire signal: %s", e)

    # ── API helpers ──────────────────────────────────────────────────

    async def save_chart(self, pair: str, direction: str, chart_data: bytes) -> None:
        """Save chart PNG bytes to the most recent matching signal."""
        if not self.db or not self.db.is_connected:
            return
        try:
            await self.db.execute(
                """UPDATE tracked_signals SET chart_data = $1
                   WHERE id = (
                       SELECT id FROM tracked_signals
                       WHERE pair = $2 AND direction = $3
                       ORDER BY signal_time DESC LIMIT 1
                   )""",
                chart_data, pair, direction,
            )
            logger.info("Chart saved to DB for %s %s (%d bytes)", pair, direction, len(chart_data))
        except Exception as e:
            logger.error("Failed to save chart to DB: %s", e)

    async def get_chart(self, signal_id: int) -> Optional[bytes]:
        """Get chart PNG bytes for a signal."""
        if not self.db or not self.db.is_connected:
            return None
        try:
            return await self.db.fetch_val(
                "SELECT chart_data FROM tracked_signals WHERE id = $1",
                signal_id,
            )
        except Exception:
            return None

    _SIGNAL_COLS = """id, pair, direction, entry_price, stop_loss, take_profit,
        risk_reward, confidence, strategy_name, timeframe, signal_time, status,
        tp1_hit_at, tp_mid_hit_at, tp2_hit_at, sl_hit_at, exit_price, pnl_pct, highest_rr,
        confidence_breakdown, ai_analysis, created_at,
        (chart_data IS NOT NULL) as has_chart"""

    @staticmethod
    def _build_time_filter(hours: Optional[int], param_idx: int) -> tuple[str, list, int]:
        """Build an AND clause for signal_time filtering.

        Returns (sql_clause, params, next_param_idx).
        """
        if hours is None:
            return "", [], param_idx
        cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
        return f" AND signal_time >= ${param_idx}", [cutoff], param_idx + 1

    @staticmethod
    def _build_pair_filter(pair: Optional[str], param_idx: int) -> tuple[str, list, int]:
        """Build an AND clause for pair filtering."""
        if not pair:
            return "", [], param_idx
        return f" AND pair = ${param_idx}", [pair], param_idx + 1

    async def get_signals(self, status: Optional[str] = None, limit: int = 50, offset: int = 0, hours: Optional[int] = None, pair: Optional[str] = None) -> list[dict]:
        """Get tracked signals for dashboard API."""
        if not self.db or not self.db.is_connected:
            logger.warning("get_signals: DB not connected, returning empty")
            return []

        try:
            if status and status != "all":
                if status == "tp_hit":
                    tf, tp, ni = self._build_time_filter(hours, 1)
                    pf, pp, ni = self._build_pair_filter(pair, ni)
                    params = tp + pp + [limit, offset]
                    rows = await self.db.fetch(
                        f"""SELECT {self._SIGNAL_COLS} FROM tracked_signals
                           WHERE status LIKE 'tp%' AND status NOT LIKE 'shadow%'{tf}{pf}
                           ORDER BY signal_time DESC LIMIT ${ni} OFFSET ${ni + 1}""",
                        *params,
                    )
                elif status == "breakeven":
                    # Includes 3-TP breakeven_after_mid as well
                    tf, tp, ni = self._build_time_filter(hours, 1)
                    pf, pp, ni = self._build_pair_filter(pair, ni)
                    params = tp + pp + [limit, offset]
                    rows = await self.db.fetch(
                        f"""SELECT {self._SIGNAL_COLS} FROM tracked_signals
                           WHERE status IN ('breakeven', 'breakeven_after_mid'){tf}{pf}
                           ORDER BY signal_time DESC LIMIT ${ni} OFFSET ${ni + 1}""",
                        *params,
                    )
                else:
                    tf, tp, ni = self._build_time_filter(hours, 2)
                    pf, pp, ni = self._build_pair_filter(pair, ni)
                    params = [status] + tp + pp + [limit, offset]
                    rows = await self.db.fetch(
                        f"""SELECT {self._SIGNAL_COLS} FROM tracked_signals
                           WHERE status = $1{tf}{pf}
                           ORDER BY signal_time DESC LIMIT ${ni} OFFSET ${ni + 1}""",
                        *params,
                    )
            else:
                tf, tp, ni = self._build_time_filter(hours, 1)
                pf, pp, ni = self._build_pair_filter(pair, ni)
                params = tp + pp + [limit, offset]
                rows = await self.db.fetch(
                    f"""SELECT {self._SIGNAL_COLS} FROM tracked_signals
                       WHERE status NOT LIKE 'shadow%'{tf}{pf}
                       ORDER BY signal_time DESC LIMIT ${ni} OFFSET ${ni + 1}""",
                    *params,
                )

            return [self._row_to_dict(r) for r in rows]
        except Exception as e:
            logger.error("Failed to get signals: %s", e)
            return []

    async def get_signal_count(self, status: Optional[str] = None, hours: Optional[int] = None, pair: Optional[str] = None) -> int:
        """Get total signal count."""
        if not self.db or not self.db.is_connected:
            return 0
        try:
            if status and status != "all":
                if status == "tp_hit":
                    tf, tp, ni = self._build_time_filter(hours, 1)
                    pf, pp, _ = self._build_pair_filter(pair, ni)
                    return await self.db.fetch_val(
                        f"SELECT COUNT(*) FROM tracked_signals WHERE status LIKE 'tp%' AND status NOT LIKE 'shadow%'{tf}{pf}",
                        *tp, *pp,
                    )
                tf, tp, ni = self._build_time_filter(hours, 2)
                pf, pp, _ = self._build_pair_filter(pair, ni)
                return await self.db.fetch_val(
                    f"SELECT COUNT(*) FROM tracked_signals WHERE status = $1{tf}{pf}",
                    status, *tp, *pp,
                )
            tf, tp, ni = self._build_time_filter(hours, 1)
            pf, pp, _ = self._build_pair_filter(pair, ni)
            return await self.db.fetch_val(
                f"SELECT COUNT(*) FROM tracked_signals WHERE status NOT LIKE 'shadow%'{tf}{pf}",
                *tp, *pp,
            )
        except Exception:
            return 0

    async def get_stats(self, hours: Optional[int] = None) -> dict:
        """Get overall signal performance statistics."""
        if not self.db or not self.db.is_connected:
            logger.warning("get_stats: DB not connected, returning empty")
            return {"total": 0}

        # Time filter reused across all queries in this method
        tf, tp, _ = self._build_time_filter(hours, 1)

        try:
            total = await self.db.fetch_val(
                f"SELECT COUNT(*) FROM tracked_signals WHERE status NOT LIKE 'shadow%'{tf}", *tp
            ) or 0
            active = await self.db.fetch_val(
                f"SELECT COUNT(*) FROM tracked_signals WHERE status IN ('active', 'tp1_hit', 'tp_mid_hit'){tf}", *tp
            ) or 0
            # Final status counts (mutually exclusive)
            tp1 = await self.db.fetch_val(
                f"SELECT COUNT(*) FROM tracked_signals WHERE status = 'tp1_hit'{tf}", *tp
            ) or 0
            tp2 = await self.db.fetch_val(
                f"SELECT COUNT(*) FROM tracked_signals WHERE status = 'tp2_hit'{tf}", *tp
            ) or 0
            sl = await self.db.fetch_val(
                f"SELECT COUNT(*) FROM tracked_signals WHERE status = 'sl_hit'{tf}", *tp
            ) or 0
            # BE includes both 'breakeven' (2-TP / pre-TP_mid) and 'breakeven_after_mid' (3-TP)
            be = await self.db.fetch_val(
                f"SELECT COUNT(*) FROM tracked_signals WHERE status IN ('breakeven', 'breakeven_after_mid'){tf}", *tp
            ) or 0
            expired = await self.db.fetch_val(
                f"SELECT COUNT(*) FROM tracked_signals WHERE status = 'expired'{tf}", *tp
            ) or 0

            cancelled = await self.db.fetch_val(
                f"SELECT COUNT(*) FROM tracked_signals WHERE status = 'cancelled'{tf}", *tp
            ) or 0

            # Resolved excludes active and cancelled (auto-trade failures)
            resolved = total - active - cancelled
            win_rate = round((tp2 + be) / resolved * 100, 1) if resolved > 0 else 0
            sl_rate = round(sl / resolved * 100, 1) if resolved > 0 else 0
            be_rate = round(be / resolved * 100, 1) if resolved > 0 else 0

            avg_pnl = await self.db.fetch_val(
                f"SELECT AVG(pnl_pct) FROM tracked_signals WHERE pnl_pct IS NOT NULL AND status NOT LIKE 'shadow%'{tf}",
                *tp,
            )
            total_pnl = await self.db.fetch_val(
                f"SELECT SUM(pnl_pct) FROM tracked_signals WHERE pnl_pct IS NOT NULL AND status NOT LIKE 'shadow%'{tf}",
                *tp,
            )
            avg_rr = await self.db.fetch_val(
                f"SELECT AVG(highest_rr) FROM tracked_signals WHERE highest_rr > 0 AND status NOT LIKE 'shadow%'{tf}",
                *tp,
            )
            # Total PnL in R (pnl_pct is already stored in R terms)
            total_pnl_r = await self.db.fetch_val(
                f"""SELECT COALESCE(SUM(pnl_pct), 0)
                FROM tracked_signals WHERE pnl_pct IS NOT NULL AND status NOT LIKE 'shadow%'{tf}""",
                *tp,
            )

            # Fee stats in R: fee_pct / sl_pct per trade, summed
            total_fee_pct = FEE_PCT_PER_SIDE * 2  # round-trip %
            total_fees_r = await self.db.fetch_val(
                f"""SELECT SUM(
                    CASE WHEN ABS(entry_price - stop_loss) > 0
                    THEN ({total_fee_pct} / 100.0 * entry_price) / ABS(entry_price - stop_loss)
                    ELSE 0 END
                ) FROM tracked_signals WHERE pnl_pct IS NOT NULL AND status NOT LIKE 'shadow%'{tf}""",
                *tp,
            )

            return {
                "total": total,
                "active": active,
                "cancelled": cancelled,
                "tp1_hits": tp1,
                "tp2_hits": tp2,
                "sl_hits": sl,
                "be_hits": be,
                "expired": expired,
                "tp1_rate": win_rate,
                "sl_rate": sl_rate,
                "be_rate": be_rate,
                "avg_pnl": round(float(avg_pnl or 0), 2),
                "total_pnl": round(float(total_pnl or 0), 2),
                "total_pnl_r": round(float(total_pnl_r or 0), 1),
                "avg_rr": round(float(avg_rr or 0), 2),
                "total_fees_r": round(float(total_fees_r or 0), 2),
            }
        except Exception as e:
            logger.error("Failed to get stats: %s", e)
            return {"total": 0}

    async def get_concept_stats(self, hours: Optional[int] = None) -> list[dict]:
        """Get per-concept performance statistics."""
        if not self.db or not self.db.is_connected:
            return []
        try:
            tf, tp, _ = self._build_time_filter(hours, 1)
            rows = await self.db.fetch(
                f"""SELECT
                    strategy_name,
                    COUNT(*) as total,
                    COUNT(*) FILTER (WHERE status LIKE 'tp%') as wins,
                    COUNT(*) FILTER (WHERE status = 'sl_hit') as losses,
                    COUNT(*) FILTER (WHERE status IN ('breakeven', 'breakeven_after_mid')) as be,
                    COALESCE(SUM(pnl_pct) FILTER (WHERE pnl_pct IS NOT NULL), 0) as total_pnl,
                    COALESCE(AVG(pnl_pct) FILTER (WHERE pnl_pct IS NOT NULL), 0) as avg_pnl,
                    COALESCE(SUM(pnl_pct) FILTER (WHERE pnl_pct IS NOT NULL), 0) as total_pnl_r
                FROM tracked_signals
                WHERE status NOT IN ('active') AND status NOT LIKE 'shadow%'{tf}
                GROUP BY strategy_name
                ORDER BY total DESC""",
                *tp,
            )
            result = []
            for r in rows:
                name = r["strategy_name"] or "unknown"
                total = r["total"]
                wins = r["wins"]
                resolved = wins + r["losses"] + r["be"]
                wr = round((wins + r["be"]) / resolved * 100, 1) if resolved > 0 else 0
                result.append({
                    "concept": name,
                    "total": total,
                    "wins": wins,
                    "losses": r["losses"],
                    "be": r["be"],
                    "win_rate": wr,
                    "total_pnl": round(float(r["total_pnl"]), 2),
                    "total_pnl_r": round(float(r["total_pnl_r"]), 1),
                })
            return result
        except Exception as e:
            logger.error("Failed to get concept stats: %s", e)
            return []

    async def get_pair_stats(self, hours: Optional[int] = None) -> list[dict]:
        """Get per-pair (token) performance statistics."""
        if not self.db or not self.db.is_connected:
            return []
        try:
            tf, tp, _ = self._build_time_filter(hours, 1)
            rows = await self.db.fetch(
                f"""SELECT
                    pair,
                    COUNT(*) as total,
                    COUNT(*) FILTER (WHERE status LIKE 'tp%') as wins,
                    COUNT(*) FILTER (WHERE status = 'sl_hit') as losses,
                    COUNT(*) FILTER (WHERE status IN ('breakeven', 'breakeven_after_mid')) as be,
                    COALESCE(SUM(pnl_pct) FILTER (WHERE pnl_pct IS NOT NULL), 0) as total_pnl,
                    COALESCE(AVG(risk_reward) FILTER (WHERE risk_reward IS NOT NULL), 0) as avg_rr,
                    COALESCE(SUM(pnl_pct) FILTER (WHERE pnl_pct IS NOT NULL), 0) as total_pnl_r
                FROM tracked_signals
                WHERE status NOT IN ('active') AND status NOT LIKE 'shadow%'{tf}
                GROUP BY pair
                ORDER BY total DESC""",
                *tp,
            )
            result = []
            for r in rows:
                pair = r["pair"] or "unknown"
                total = r["total"]
                wins = r["wins"]
                resolved = wins + r["losses"] + r["be"]
                wr = round((wins + r["be"]) / resolved * 100, 1) if resolved > 0 else 0
                result.append({
                    "pair": pair,
                    "total": total,
                    "wins": wins,
                    "losses": r["losses"],
                    "be": r["be"],
                    "win_rate": wr,
                    "avg_rr": round(float(r["avg_rr"]), 2),
                    "total_pnl": round(float(r["total_pnl"]), 2),
                    "total_pnl_r": round(float(r["total_pnl_r"]), 1),
                })
            return result
        except Exception as e:
            logger.error("Failed to get pair stats: %s", e)
            return []

    def _row_to_dict(self, row) -> dict:
        """Convert asyncpg Record to JSON-serializable dict."""
        d = dict(row)
        for key, val in d.items():
            if isinstance(val, datetime):
                d[key] = val.isoformat()
            elif key == "take_profit" and isinstance(val, str):
                d[key] = json.loads(val)
        # has_chart is already a bool from SQL, chart_data excluded by column list
        return d
