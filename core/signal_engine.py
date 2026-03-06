"""
Signal Engine — Central orchestrator that ties all core modules together.
Runs ALL strategies per pair, picks highest confidence signal.
"""

import importlib
import json
import os
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional

import pandas as pd

from core.utils import get_logger
from core import market_structure, fvg_detector, order_block, liquidity, session_tracker, ftr_detector
from core.confidence_scorer import get_score_breakdown, ConfidenceBreakdown
from core.risk_manager import calculate_rr, validate_trade, TradeValidation

logger = get_logger(__name__)

# New PA-first strategies (active by default in transition phase)
PA_STRATEGIES = [
    "pa_fakey",                 # False breakout reversal (PA + liquidity sweep hybrid)
    "pa_pullback_confirmation", # Trend pullback + candle confirmation
    "pa_breakout_retest",       # Range breakout + retest continuation
    "pa_fvg_continuation",      # Trend continuation via FVG fill
    "pa_qml",                   # Quasimodo reversal
    "po3_forex",                # PO3 Forex: Asian session AMD
    "po3_crypto",               # PO3 Crypto: Consolidation box AMD
]

# Existing strategies kept as legacy baseline (not deleted)
LEGACY_STRATEGIES = [
    "unicorn_model",        # Highest reliability
    "sweep_mss_fvg",        # Main model
    "funding_rate_squeeze", # Crypto: crowded trade reversal
    "oi_divergence",        # Crypto: OI vs price divergence
    "ob_fvg_confluence",    # Trend continuation
    "vpoc_fvg_confluence",  # Crypto: volume profile + FVG
    "silver_bullet",        # Time-based scalp
    "trend_pullback",       # Fallback — simplest, most frequent
]

# Full registry (used for loading / status and backwards compatibility)
ALL_STRATEGIES = PA_STRATEGIES + LEGACY_STRATEGIES

# Strategy priority for tie-breaking (lower = higher priority)
STRATEGY_PRIORITY = {name: idx for idx, name in enumerate(ALL_STRATEGIES)}


def _get_active_strategy_names(config: dict | None = None) -> list[str]:
    """Resolve active strategy roster for the current scan.

    Transition defaults to PA-only. Legacy strategies are preserved and can be
    re-enabled via config without code changes.

    Config keys:
      - strategy_mode: "pa" (default), "legacy", "hybrid"
      - include_legacy_strategies: bool (optional override; appends legacy set)
      - include_pa_strategies: bool (optional override; appends PA set)
      - strategy_allowlist: list[str] (optional final filter)
    """
    cfg = config or {}
    mode = str(cfg.get("strategy_mode", "pa")).lower()

    if mode == "legacy":
        names = LEGACY_STRATEGIES[:]
    elif mode == "hybrid":
        names = PA_STRATEGIES + LEGACY_STRATEGIES
    else:
        names = PA_STRATEGIES[:]

    if cfg.get("include_pa_strategies") is True:
        names.extend(PA_STRATEGIES)
    if cfg.get("include_legacy_strategies") is True:
        names.extend(LEGACY_STRATEGIES)

    # Keep order, remove duplicates
    deduped = []
    seen = set()
    for name in names:
        if name not in seen:
            deduped.append(name)
            seen.add(name)

    allowlist = cfg.get("strategy_allowlist")
    if isinstance(allowlist, list) and allowlist:
        allowed = {str(x) for x in allowlist}
        deduped = [name for name in deduped if name in allowed]

    return deduped or PA_STRATEGIES[:]


@dataclass
class Signal:
    """Trading signal produced by the signal engine."""

    pair: str
    direction: str  # 'long' | 'short'
    entry_price: float
    stop_loss: float
    take_profit: list[float]  # Tiered TP levels
    risk_reward: float
    confidence_score: int
    confidence_breakdown: dict
    strategy_name: str
    trigger_reason: str
    timeframe: str
    timestamp: datetime
    metadata: dict = field(default_factory=dict)

    # Dual entry: limit order at better price
    limit_entry_price: Optional[float] = None
    limit_stop_loss: Optional[float] = None
    limit_take_profit: Optional[list[float]] = None
    limit_reason: Optional[str] = None

    # Filled by user via Telegram approval flow
    user_leverage: Optional[int] = None
    user_amount: Optional[float] = None
    user_approved: bool = False

    # AI analysis (filled if AI module is enabled)
    ai_analysis: Optional[dict] = None


def run_core_analysis(
    df: pd.DataFrame, swing_length: int = 5
) -> pd.DataFrame:
    """Run all core analysis modules on a single DataFrame."""
    import logging as _logging
    _log = _logging.getLogger(__name__)

    market_structure.detect_swing_points(df, swing_length)
    market_structure.detect_bos(df, swing_length)
    market_structure.detect_choch(df, swing_length)
    market_structure.determine_trend(df, swing_length)

    # SMC detectors may fail on low-liquidity pairs — guard each one
    for name, fn in [
        ("fvg", lambda: fvg_detector.detect_fvg(df)),
        ("fvg_mitigation", lambda: fvg_detector.check_fvg_mitigation(df)),
        ("ob", lambda: order_block.detect_order_blocks(df, swing_length)),
        ("ob_mitigation", lambda: order_block.check_ob_mitigation(df)),
        ("breaker", lambda: order_block.detect_breaker_blocks(df, swing_length)),
        ("ftr", lambda: ftr_detector.detect_ftr(df)),
        ("ftr_mitigation", lambda: ftr_detector.check_ftr_mitigation(df)),
        ("liquidity_pools", lambda: liquidity.detect_liquidity_pools(df, swing_length)),
        ("liquidity_sweep", lambda: liquidity.detect_liquidity_sweep(df)),
        ("equal_hl", lambda: liquidity.detect_equal_highs_lows(df, swing_length)),
    ]:
        try:
            fn()
        except Exception as _e:
            _log.debug("SMC detector '%s' failed: %s", name, _e)

    session_tracker.detect_kill_zones(df)
    session_tracker.get_session_levels(df)
    session_tracker.get_daily_bias(df)
    session_tracker.get_opening_prices(df, interval="1d")
    session_tracker.get_opening_prices(df, interval="1w")

    # RSI 14 (Wilder's smoothing)
    delta = df["close"].diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / 14, adjust=False).mean()
    rs = gain / loss.replace(0, float("nan"))
    df["rsi"] = 100 - (100 / (1 + rs))

    return df


# ── ICT helpers ──────────────────────────────────────────────────────

def _has_displacement(df: pd.DataFrame, direction: int, lookback: int = 6,
                      min_body_pct: float = 0.60, min_range_atr: float = 1.2) -> bool:
    """Check if a displacement candle exists in the last *lookback* bars.

    A displacement candle is a large-bodied candle that signals institutional
    commitment.  It must:
        1.  Have body >= *min_body_pct* of total range  (default 60%)
        2.  Have total range >= *min_range_atr* × ATR   (default 1.2x)
        3.  Be in the correct *direction*  (1 = bullish, -1 = bearish)
    """
    if df is None or len(df) < lookback + 20:
        return False

    from strategies.base_strategy import calc_atr
    atr = calc_atr(df)
    if atr <= 0:
        return False

    recent = df.iloc[-lookback:]
    for _, row in recent.iterrows():
        o, c, h, l = float(row["open"]), float(row["close"]), float(row["high"]), float(row["low"])
        total = h - l
        if total <= 0:
            continue
        body = abs(c - o)
        body_pct = body / total
        range_atr = total / atr

        candle_dir = 1 if c > o else (-1 if c < o else 0)
        if candle_dir == direction and body_pct >= min_body_pct and range_atr >= min_range_atr:
            return True
    return False


# Public aliases for strategy imports
has_displacement = _has_displacement


def _premium_discount_check(
    entry_price: float,
    direction_str: str,
    mtf_df: pd.DataFrame,
    atr: float,
) -> str | None:
    """Return rejection reason if entry is in the wrong zone, else None.

    ICT rule:
        LONG  → entry should be in discount  (below equilibrium / 50%)
        SHORT → entry should be in premium   (above equilibrium / 50%)

    Returns None (pass) or a string reason to reject.
    """
    try:
        swings = market_structure.get_swing_levels(mtf_df, lookback=60)
    except Exception:
        return None   # can't compute — skip filter

    highs = [p for _, p in swings.get("swing_highs", [])]
    lows = [p for _, p in swings.get("swing_lows", [])]
    if not highs or not lows:
        return None

    recent_high = max(highs[-5:])
    recent_low = min(lows[-5:])
    dealing_range = recent_high - recent_low

    # If range is too narrow (< 2× ATR), market is ranging — skip filter
    if atr > 0 and dealing_range < atr * 2:
        return None

    equilibrium = (recent_high + recent_low) / 2

    if direction_str == "long" and entry_price > equilibrium:
        pct_above = (entry_price - equilibrium) / dealing_range * 100
        return f"LONG entry premium zone'da (eq {equilibrium:.4f}, +{pct_above:.1f}%)"
    if direction_str == "short" and entry_price < equilibrium:
        pct_below = (equilibrium - entry_price) / dealing_range * 100
        return f"SHORT entry discount zone'da (eq {equilibrium:.4f}, -{pct_below:.1f}%)"

    return None


async def generate_signal(
    df_dict: dict[str, pd.DataFrame],
    strategy,
    config: dict,
    risk_config: dict | None = None,
    account_state: dict | None = None,
    force_entry: bool = False,
    ai_config: dict | None = None,
) -> Optional[Signal]:
    """Generate a trading signal by running ALL strategies.

    Runs every strategy, collects all valid signals, picks the highest confidence one.
    If scores tie, uses strategy priority order. Optionally runs AI scoring (50/50 blend).

    Args:
        df_dict: {"4h": df_4h, "1h": df_1h, "15m": df_15m}
        strategy: Ignored (kept for backward compatibility). All strategies are loaded.
        config: Main config dict
        risk_config: Risk parameters (optional)
        account_state: {balance, open_trades, daily_pnl_pct, drawdown_pct} (optional)
        force_entry: If True, bypass R:R and risk filters (for /analyze display).
        ai_config: AI configuration dict (optional). When enabled, AI contributes 50% to score.

    Returns:
        Signal object if conditions met, None otherwise.
    """
    pair = config.get("current_pair", "UNKNOWN")

    # Determine swing lengths per timeframe
    tf_config = config.get("timeframes", {})
    htf = tf_config.get("htf", "4h")
    mtf = tf_config.get("mtf", "1h")
    ltf = tf_config.get("ltf", "15m")

    swing_lengths = {"4h": 5, "1h": 3, "15m": 2, "1d": 7, "1w": 10}

    # 1. Run core analysis on each timeframe
    for tf_name, df_tf in df_dict.items():
        sl = swing_lengths.get(tf_name, 5)
        try:
            run_core_analysis(df_tf, sl)
        except Exception as e:
            logger.error("Core analysis failed for %s %s: %s", pair, tf_name, e)
            return None

    # 2. Load and run active strategy roster (PA-first by default)
    active_strategy_names = _get_active_strategy_names(config)
    active_priority = {name: idx for idx, name in enumerate(active_strategy_names)}
    candidates = []  # (Signal, priority)

    for strategy_name in active_strategy_names:
        try:
            strat = load_strategy(strategy_name)
        except ImportError:
            logger.warning("Strategy %s not found, skipping", strategy_name)
            continue

        try:
            signal = _run_single_strategy(
                strat, df_dict, config, pair, risk_config, account_state, htf, mtf, ltf,
                force_entry=force_entry,
            )
            if signal is not None:
                priority = active_priority.get(strategy_name, STRATEGY_PRIORITY.get(strategy_name, 99))
                candidates.append((signal, priority))
                logger.info(
                    "Strategy %s produced signal for %s: %s conf=%d",
                    strategy_name, pair, signal.direction, signal.confidence_score,
                )
            else:
                # Log why strategy didn't produce signal
                try:
                    analysis = strat.analyze(df_dict, config)
                    status = analysis.get("_status", "setup_valid=False") if analysis else "analyze()=None"
                    logger.debug("Strategy %s for %s: %s", strategy_name, pair, status)
                except Exception:
                    pass
        except Exception as e:
            logger.error("Strategy %s failed for %s: %s", strategy_name, pair, e)

    if not candidates:
        logger.info(
            "No signal for %s — all %d active strategies returned no setup",
            pair, len(active_strategy_names),
        )
        return None

    # 3. Count multi-model confluence
    long_count = sum(1 for s, _ in candidates if s.direction == "long")
    short_count = sum(1 for s, _ in candidates if s.direction == "short")

    # Apply multi-model bonus to all candidates
    for signal, _ in candidates:
        same_dir_count = long_count if signal.direction == "long" else short_count
        if same_dir_count >= 2:
            signal.confidence_score = min(100, signal.confidence_score + 10)
            signal.metadata["multi_model_count"] = same_dir_count

    # 4. Pick best: highest confidence, then priority for ties
    candidates.sort(key=lambda x: (-x[0].confidence_score, x[1]))
    best_signal = candidates[0][0]
    candidate_snapshot = _build_candidate_telemetry_snapshot(candidates)

    # 4b. Optional AI candidate judge: AI picks between multiple rule-based candidates.
    # Hard risk filters still apply later.
    ai_judge_active = (
        ai_config
        and ai_config.get("enabled", False)
        and ai_config.get("candidate_judge_enabled", True)
        and len(candidates) > 1
    )
    if ai_judge_active:
        try:
            from ai.llm_provider import get_provider
            from ai.market_commentator import judge_trade_candidates

            llm = get_provider(ai_config)
            judge_payload = []
            for idx, (cand, _) in enumerate(candidates[:5]):
                judge_payload.append({
                    "candidate_id": idx,
                    "strategy_name": cand.strategy_name,
                    "direction": cand.direction,
                    "entry_price": cand.entry_price,
                    "stop_loss": cand.stop_loss,
                    "take_profit": cand.take_profit,
                    "risk_reward": cand.risk_reward,
                    "confidence_score": cand.confidence_score,
                    "timeframe": cand.timeframe,
                    "trigger_reason": cand.trigger_reason,
                    "market_state": cand.metadata.get("market_state", ""),
                    "rsi": cand.metadata.get("rsi"),
                    "multi_model_count": cand.metadata.get("multi_model_count", 1),
                })

            judge_result = await judge_trade_candidates(
                llm=llm,
                pair=pair,
                candidates=judge_payload,
                market_type=config.get("market_type", "crypto"),
            )
            if judge_result:
                if judge_result.get("decision") == "skip" and not force_entry:
                    logger.info("AI candidate judge vetoed %s: %s", pair, judge_result.get("reason", "skip"))
                    _log_ai_decision_telemetry(
                        pair=pair,
                        event_type="candidate_judge_skip",
                        candidates=candidate_snapshot,
                        selected_signal=None,
                        extra={"ai_candidate_judge": judge_result},
                    )
                    return None

                selected_id = judge_result.get("selected_candidate_id")
                if isinstance(selected_id, int) and 0 <= selected_id < len(candidates[:5]):
                    best_signal = candidates[selected_id][0]
                    best_signal.metadata["ai_candidate_judge"] = {
                        "decision": judge_result.get("decision", "select"),
                        "reason": judge_result.get("reason", ""),
                        "selected_candidate_id": selected_id,
                        "selected_strategy": best_signal.strategy_name,
                    }
        except Exception as e:
            logger.error("AI candidate judge failed for %s: %s — rule-based fallback", pair, e)

    # 5. Check pre-AI threshold
    threshold = config.get("confidence_threshold", 40)
    post_signal_scoring_enabled = True
    if ai_config:
        post_signal_scoring_enabled = ai_config.get(
            "post_signal_scoring_enabled",
            ai_config.get("scoring_enabled", True),  # backward compatibility
        )

    ai_scoring_active = (
        ai_config
        and ai_config.get("enabled", False)
        and post_signal_scoring_enabled
    )

    if not ai_scoring_active:
        # No AI scoring: apply threshold on rule-based score only
        if best_signal.confidence_score < threshold:
            logger.debug(
                "Rule-based score %d below threshold %d for %s",
                best_signal.confidence_score, threshold, pair,
            )
            return None

    # 6b. Optional AI trade planner: choose entry/SL/TP from constrained options.
    # AI cannot invent prices here; it selects among engine-generated alternatives.
    ai_trade_planner_active = (
        ai_config
        and ai_config.get("enabled", False)
        and ai_config.get("trade_planner_enabled", False)
    )
    if ai_trade_planner_active:
        try:
            from ai.llm_provider import get_provider
            from ai.market_commentator import plan_trade_with_options

            planner_options = _build_ai_trade_planner_options(best_signal, df_dict, config)
            planner_summary = _build_ai_trade_planner_signal_summary(best_signal)
            llm = get_provider(ai_config)
            plan_result = await plan_trade_with_options(
                llm=llm,
                pair=pair,
                strategy_name=best_signal.strategy_name,
                setup_profile=_get_strategy_setup_profile(best_signal.strategy_name),
                signal_summary=planner_summary,
                options=planner_options,
                market_type=config.get("market_type", "crypto"),
            )
            if plan_result:
                if plan_result.get("decision") == "skip" and not force_entry:
                    logger.info(
                        "AI trade planner skipped %s (%s): %s",
                        pair, best_signal.strategy_name, plan_result.get("reason", "skip"),
                    )
                    _log_ai_decision_telemetry(
                        pair=pair,
                        event_type="trade_planner_skip",
                        candidates=candidate_snapshot,
                        selected_signal=best_signal,
                        extra={"ai_trade_plan": plan_result},
                    )
                    return None

                applied = _apply_ai_trade_plan(
                    best_signal,
                    plan_result=plan_result,
                    planner_options=planner_options,
                    risk_config=risk_config,
                    config=config,
                    force_entry=force_entry,
                )
                if applied:
                    pass  # AI plan applied successfully
        except Exception as e:
            logger.error("AI trade planner failed for %s: %s — rule-based plan fallback", pair, e)

    # 7. AI Scoring (two-layer: 50% rule + 50% AI)
    if ai_scoring_active:
        pre_threshold = ai_config.get("pre_threshold", 40)
        if best_signal.confidence_score >= pre_threshold or force_entry:
            try:
                from ai.llm_provider import get_provider
                from ai.market_commentator import analyze_and_score

                llm = get_provider(ai_config)
                signal_data = _build_ai_signal_data(best_signal, df_dict, config)

                ai_result = await analyze_and_score(
                    llm=llm,
                    pair=pair,
                    signal_data=signal_data,
                    rule_based_score=best_signal.confidence_score,
                )

                if ai_result is not None:
                    ai_veto_enabled = ai_config.get("post_signal_veto_enabled", True) if ai_config else True
                    # AI veto: skip = reject (unless force_entry for /analyze)
                    if ai_result.trade_decision == "skip" and ai_veto_enabled and not force_entry:
                        logger.info(
                            "AI VETO %s: decision=skip ai=%d rule=%d",
                            pair, ai_result.ai_score, ai_result.rule_based_score,
                        )
                        _log_ai_decision_telemetry(
                            pair=pair,
                            event_type="post_signal_veto",
                            candidates=candidate_snapshot,
                            selected_signal=best_signal,
                            extra={
                                "ai_scoring": {
                                    "ai_score": ai_result.ai_score,
                                    "rule_based_score": ai_result.rule_based_score,
                                    "final_score": ai_result.final_score,
                                    "trade_decision": ai_result.trade_decision,
                                }
                            },
                        )
                        return None

                    # Update signal with blended score + AI analysis
                    best_signal.confidence_score = ai_result.final_score
                    best_signal.ai_analysis = {
                        "ai_score": ai_result.ai_score,
                        "rule_based_score": ai_result.rule_based_score,
                        "final_score": ai_result.final_score,
                        "trade_decision": ai_result.trade_decision,
                        "analysis": ai_result.analysis,
                        "entry_quality": ai_result.entry_quality,
                        "risk_assessment": ai_result.risk_assessment,
                        "key_levels": ai_result.key_levels,
                        "red_flags": ai_result.red_flags,
                        "recommendation": ai_result.recommendation,
                    }

                    logger.info(
                        "AI scored %s: rule=%d ai=%d final=%d decision=%s quality=%s",
                        pair, ai_result.rule_based_score, ai_result.ai_score,
                        ai_result.final_score, ai_result.trade_decision,
                        ai_result.entry_quality,
                    )
                else:
                    logger.warning("AI returned None for %s — rule-based fallback", pair)
            except Exception as e:
                logger.error("AI scoring failed for %s: %s — rule-based fallback", pair, e)

        # Post-AI threshold check
        if best_signal.confidence_score < threshold and not force_entry:
            logger.debug(
                "Final score %d below threshold %d for %s (post-AI)",
                best_signal.confidence_score, threshold, pair,
            )
            return None

    _log_ai_decision_telemetry(
        pair=pair,
        event_type="signal_finalized",
        candidates=candidate_snapshot,
        selected_signal=best_signal,
        extra=None,
    )
    return best_signal


def _force_get_entry(strategy, df_dict, analysis, config, htf, mtf, ltf):
    """Try to get an entry by temporarily relaxing strategy's R:R config."""
    from strategies.base_strategy import EntrySetup

    # Save original config and patch with relaxed values
    original_config = None
    if hasattr(strategy, 'get_config'):
        original_config = strategy.get_config()

    # Try calling get_entry after patching the strategy's min_rr
    try:
        # Monkey-patch get_config temporarily
        orig_get_config = strategy.get_config
        def _relaxed_config():
            cfg = orig_get_config()
            cfg["min_rr"] = 0.5  # Very relaxed
            cfg["min_target_pct"] = 0.05
            return cfg
        strategy.get_config = _relaxed_config
        entry = strategy.get_entry(df_dict, analysis)
        strategy.get_config = orig_get_config
        return entry
    except Exception:
        if original_config and hasattr(strategy, 'get_config'):
            strategy.get_config = orig_get_config
        return None


def _run_single_strategy(
    strategy, df_dict, config, pair, risk_config, account_state, htf, mtf, ltf,
    force_entry: bool = False,
) -> Optional[Signal]:
    """Run a single strategy and return a Signal if it produces one.

    Args:
        force_entry: If True, bypass R:R and risk filters (for /analyze display).
                     Signal will have low_rr_warning=True in metadata.
    """
    analysis = strategy.analyze(df_dict, config)
    if analysis is None or not analysis.get("setup_valid", False):
        status = analysis.get("_status", "no setup") if analysis else "analyze=None"
        # Log at INFO for top pairs, DEBUG for rest
        _top = ("BTC", "ETH", "SOL")
        if any(t in pair for t in _top):
            logger.info("[%s] %s: %s", strategy.name, pair, status)
        else:
            logger.debug("[%s] %s: %s", strategy.name, pair, status)
        return None

    entry_setup = strategy.get_entry(df_dict, analysis)
    if entry_setup is None:
        if force_entry:
            # Force mode: try get_entry with relaxed config
            logger.info("[%s] %s: force_entry — retrying with relaxed R:R", strategy.name, pair)
            entry_setup = _force_get_entry(strategy, df_dict, analysis, config, htf, mtf, ltf)
        if entry_setup is None:
            logger.info("[%s] %s: ✅ setup valid but get_entry()=None (R:R or filter)", strategy.name, pair)
            return None

    # ── Market entry enforcement ──
    # Strategies may set entry_price to a zone midpoint (historical level).
    # For normal signals we always enter at current market price.
    # 1. If price already moved PAST entry (wrong side) → reject as stale.
    # 2. Otherwise → snap entry_price to current_price (market execution).
    _ltf_df = df_dict.get(ltf, list(df_dict.values())[-1])
    _current_price = float(_ltf_df["close"].iloc[-1])

    if not force_entry:
        _zone_entry = entry_setup.entry_price
        _stale_pct = 0.75  # 0.75% tolerance

        if entry_setup.direction == "short" and _current_price < _zone_entry * (1 - _stale_pct / 100):
            _dist = (_zone_entry - _current_price) / _zone_entry * 100
            logger.info(
                "[%s] %s SHORT: price %.6f already %.2f%% below zone %.6f — stale",
                strategy.name, pair, _current_price, _dist, _zone_entry,
            )
            return None
        if entry_setup.direction == "long" and _current_price > _zone_entry * (1 + _stale_pct / 100):
            _dist = (_current_price - _zone_entry) / _zone_entry * 100
            logger.info(
                "[%s] %s LONG: price %.6f already %.2f%% above zone %.6f — stale",
                strategy.name, pair, _current_price, _dist, _zone_entry,
            )
            return None

        # Snap entry to current market price (no limit orders in signal pipeline)
        if entry_setup.entry_price != _current_price:
            logger.debug(
                "[%s] %s: entry snapped from zone %.6f → market %.6f",
                strategy.name, pair, entry_setup.entry_price, _current_price,
            )
            entry_setup.entry_price = _current_price
            entry_setup.entry_type = "market"

    # ── Premium / Discount filter (ICT dealing-range check) ──
    if not force_entry:
        _mtf_df = df_dict.get(mtf, list(df_dict.values())[1] if len(df_dict) > 1 else list(df_dict.values())[0])
        from strategies.base_strategy import calc_atr as _calc_atr
        _pd_atr = _calc_atr(_mtf_df)
        _pd_reason = _premium_discount_check(
            entry_setup.entry_price, entry_setup.direction, _mtf_df, _pd_atr,
        )
        if _pd_reason:
            logger.info("[%s] %s: %s — rejected", strategy.name, pair, _pd_reason)
            return None

    # Calculate R:R
    tp_list = entry_setup.take_profit if isinstance(entry_setup.take_profit, list) else [entry_setup.take_profit]
    primary_tp = tp_list[-1] if tp_list else entry_setup.entry_price
    rr = calculate_rr(entry_setup.entry_price, entry_setup.stop_loss, primary_tp)

    # Get base confidence from strategy metadata
    base_confidence = entry_setup.metadata.get("base_confidence", 50)

    # Build score data
    ltf_df = df_dict.get(ltf, list(df_dict.values())[-1])
    htf_df = df_dict.get(htf, list(df_dict.values())[0])
    mtf_df = df_dict.get(mtf, list(df_dict.values())[1] if len(df_dict) > 1 else htf_df)

    htf_trend = int(htf_df["trend"].iloc[-1]) if "trend" in htf_df.columns else 0
    mtf_trend = int(mtf_df["trend"].iloc[-1]) if "trend" in mtf_df.columns else 0
    ltf_trend = int(ltf_df["trend"].iloc[-1]) if "trend" in ltf_df.columns else 0

    in_kz = entry_setup.metadata.get("in_kill_zone", False)
    kz_name = entry_setup.metadata.get("kill_zone_name", "")
    htf_ob_conf = entry_setup.metadata.get("htf_ob_confluence", False)
    fvg_ob_overlap = entry_setup.metadata.get("fvg_ob_overlap", False)

    # Recent sweep check
    sweep_occurred = (mtf_df["sweep"] != 0).iloc[-10:].any() if "sweep" in mtf_df.columns else False

    # High volume check
    high_volume = False
    if "volume" in ltf_df.columns:
        recent_vol = ltf_df["volume"].iloc[-1]
        avg_vol = ltf_df["volume"].iloc[-20:].mean()
        if avg_vol > 0 and recent_vol > avg_vol * 1.5:
            high_volume = True

    direction_int = 1 if entry_setup.direction == "long" else -1

    # Determine market type (crypto vs forex) for KZ scoring
    market_type = config.get("market_type", "crypto")

    score_data = {
        "base_score": base_confidence,
        "in_kill_zone": in_kz,
        "kill_zone_name": kz_name,
        "market_type": market_type,
        "htf_ob_confluence": htf_ob_conf,
        "htf_fvg_confluence": False,
        "htf_trend": htf_trend,
        "mtf_trend": mtf_trend,
        "ltf_trend": ltf_trend,
        "signal_direction": direction_int,
        "fvg_ob_overlap": fvg_ob_overlap,
        "recent_sweep": sweep_occurred,
        "high_volume": high_volume,
        # Crypto-specific bonuses
        "funding_extreme": entry_setup.metadata.get("funding_extreme", False),
        "oi_divergence": entry_setup.metadata.get("oi_divergence", False),
        "vpoc_confluence": entry_setup.metadata.get("vpoc_confluence", False),
    }

    breakdown = get_score_breakdown(score_data)

    # Risk validation (skip in force_entry mode)
    low_rr_warning = False
    if risk_config and account_state and not force_entry:
        trade_validation = validate_trade(
            entry_price=entry_setup.entry_price,
            stop_loss=entry_setup.stop_loss,
            take_profit=primary_tp,
            account_balance=account_state.get("balance", 0),
            open_trades=account_state.get("open_trades", 0),
            daily_pnl_pct=account_state.get("daily_pnl_pct", 0),
            current_drawdown_pct=account_state.get("drawdown_pct", 0),
            risk_config=risk_config,
        )
        if not trade_validation.is_valid:
            return None

    # Hard R:R filter — two layers:
    #   1. Global floor from risk_config (portfolio-level safety net)
    #   2. Strategy's own min_rr from get_config() (per-strategy calibration)
    # Effective min = max(global, strategy) — strategy can be stricter, never more lenient
    global_min_rr = 2.0
    if risk_config:
        global_min_rr = risk_config.get("min_rr", risk_config.get("min_risk_reward", 2.0))
        
    # Favor dynamic min_rr from metadata if the strategy calculated it (crucial for market snaps)
    strategy_min_rr = entry_setup.metadata.get("dynamic_min_rr")
    if strategy_min_rr is None:
        strategy_min_rr = strategy.get_config().get("min_rr") if strategy else None
        
    min_rr = max(global_min_rr, float(strategy_min_rr)) if strategy_min_rr is not None else global_min_rr
    
    if rr < min_rr and not force_entry:
        logger.info("[%s] %s: R:R %.2f < min %.1f — rejected following market entry snap", strategy.name, pair, rr, min_rr)
        return None
    low_rr_warning = rr < min_rr

    # Minimum stop distance filter — reject if stop is too close (slippage risk)
    # Crypto needs wider stops; forex can be tighter
    stop_dist_pct = abs(entry_setup.entry_price - entry_setup.stop_loss) / entry_setup.entry_price * 100
    min_stop_pct = 0.1 if market_type == "forex" else 0.5  # 0.5% crypto, 0.1% forex
    if stop_dist_pct < min_stop_pct and not force_entry:
        logger.info(
            "[%s] %s: stop distance %.3f%% < min %.1f%% — rejected (slippage risk)",
            strategy.name, pair, stop_dist_pct, min_stop_pct,
        )
        return None

    # RSI value from LTF
    rsi_val = None
    if "rsi" in ltf_df.columns and not ltf_df["rsi"].isna().all():
        rsi_val = round(float(ltf_df["rsi"].iloc[-1]), 1)

    # Market state from HTF trend
    if htf_trend == 1:
        market_state = "YUKARI"
    elif htf_trend == -1:
        market_state = "ASAGI"
    else:
        market_state = "YATAY"

    signal = Signal(
        pair=pair,
        direction=entry_setup.direction,
        entry_price=entry_setup.entry_price,
        stop_loss=entry_setup.stop_loss,
        take_profit=tp_list,
        risk_reward=round(rr, 2),
        confidence_score=breakdown.total,
        confidence_breakdown=breakdown.to_dict(),
        strategy_name=strategy.name,
        trigger_reason=entry_setup.trigger_reason,
        timeframe=ltf,
        timestamp=datetime.utcnow(),
        metadata={
            "htf_trend": htf_trend,
            "sweep_occurred": sweep_occurred,
            "kill_zone": kz_name,
            "market_type": market_type,
            "entry_type": entry_setup.entry_type,
            "base_confidence": base_confidence,
            "low_rr_warning": low_rr_warning,
            "rsi": rsi_val,
            "market_state": market_state,
            **entry_setup.metadata,
        },
        limit_entry_price=entry_setup.limit_entry_price,
        limit_stop_loss=entry_setup.limit_stop_loss,
        limit_take_profit=entry_setup.limit_take_profit,
        limit_reason=entry_setup.limit_reason,
    )

    return signal


def generate_all_strategy_statuses(
    df_dict: dict[str, pd.DataFrame], config: dict
) -> list[dict]:
    """Run all strategies and return their status for /analyze display.

    Returns list of dicts: [{name, display_name, status_text, has_setup}]
    In ai_only mode, returns active concept list instead of strategy statuses.
    """
    # AI-only mode: return concept list
    decision_mode = config.get("decision_mode", "ai_only")
    if decision_mode == "ai_only":
        from ai.market_commentator import TRADING_CONCEPTS
        active_concepts = config.get("active_concepts", list(TRADING_CONCEPTS.keys()))
        results = []
        for cid, concept in TRADING_CONCEPTS.items():
            is_active = cid in active_concepts
            results.append({
                "name": cid,
                "display_name": concept["name"],
                "status_text": "\u2705 Aktif" if is_active else "\u26d4 Devre dışı",
                "has_setup": is_active,
            })
        return results

    results = []
    active_strategy_names = _get_active_strategy_names(config)
    display_names = {
        "pa_fakey": "PA Fakey",
        "pa_pullback_confirmation": "PA Pullback Confirm",
        "pa_breakout_retest": "PA Breakout Retest",
        "pa_fvg_continuation": "PA FVG Continuation",
        "pa_qml": "PA QML",
        "po3_forex": "PO3 Forex",
        "po3_crypto": "PO3 Crypto",
        "sweep_mss_fvg": "Sweep+MSS+FVG",
        "unicorn_model": "Unicorn",
        "silver_bullet": "Silver Bullet",
        "ob_fvg_confluence": "OB+FVG Confluence",
        "trend_pullback": "Trend Pullback",
        "vpoc_fvg_confluence": "VPOC+FVG",
        "funding_rate_squeeze": "Funding Squeeze",
        "oi_divergence": "OI Divergence",
    }

    for strategy_name in active_strategy_names:
        try:
            strat = load_strategy(strategy_name)
        except ImportError:
            results.append({
                "name": strategy_name,
                "display_name": display_names.get(strategy_name, strategy_name),
                "status_text": "\u274c Strateji yuklenemedi",
                "has_setup": False,
            })
            continue

        try:
            status_text = strat.get_status(df_dict, config) if hasattr(strat, "get_status") else "N/A"
            analysis = strat.analyze(df_dict, config)
            has_setup = analysis is not None and analysis.get("setup_valid", False)

            results.append({
                "name": strategy_name,
                "display_name": display_names.get(strategy_name, strategy_name),
                "status_text": status_text,
                "has_setup": has_setup,
            })
        except Exception as e:
            results.append({
                "name": strategy_name,
                "display_name": display_names.get(strategy_name, strategy_name),
                "status_text": f"\u274c Hata: {e}",
                "has_setup": False,
            })

    return results


def load_strategy(strategy_name: str):
    """Dynamically load a strategy class by name."""
    strategy_map = {
        "pa_fakey": ("strategies.pa_fakey", "PaFakey"),
        "pa_pullback_confirmation": ("strategies.pa_pullback_confirmation", "PaPullbackConfirmation"),
        "pa_breakout_retest": ("strategies.pa_breakout_retest", "PaBreakoutRetest"),
        "pa_fvg_continuation": ("strategies.pa_fvg_continuation", "PaFvgContinuation"),
        "pa_qml": ("strategies.pa_qml", "PaQml"),
        "po3_forex": ("strategies.po3_forex", "Po3Forex"),
        "po3_crypto": ("strategies.po3_crypto", "Po3Crypto"),
        "sweep_mss_fvg": ("strategies.sweep_mss_fvg", "SweepMssFvg"),
        "unicorn_model": ("strategies.unicorn_model", "UnicornModel"),
        "silver_bullet": ("strategies.silver_bullet", "SilverBullet"),
        "ob_fvg_confluence": ("strategies.ob_fvg_confluence", "ObFvgConfluence"),
        "trend_pullback": ("strategies.trend_pullback", "TrendPullback"),
        "vpoc_fvg_confluence": ("strategies.vpoc_fvg_confluence", "VpocFvgConfluence"),
        "funding_rate_squeeze": ("strategies.funding_rate_squeeze", "FundingRateSqueeze"),
        "oi_divergence": ("strategies.oi_divergence", "OiDivergence"),
        # Legacy
        "liquidity_sweep_bos_fvg": ("strategies.sweep_mss_fvg", "SweepMssFvg"),
    }

    # PA engine signals use "PA (concept_name)" format — map to pa_breakout_retest
    # for exit logic (structural SL/TP based exits)
    if strategy_name.startswith("PA ("):
        strategy_name = "pa_breakout_retest"

    if strategy_name in strategy_map:
        module_path, class_name = strategy_map[strategy_name]
    else:
        module_path = f"strategies.{strategy_name}"
        class_name = "".join(word.capitalize() for word in strategy_name.split("_"))

    try:
        module = importlib.import_module(module_path)
        strategy_class = getattr(module, class_name)
        instance = strategy_class()
        logger.debug("Loaded strategy: %s (v%s)", instance.name, instance.version)
        return instance
    except (ImportError, AttributeError) as e:
        logger.error("Failed to load strategy '%s': %s", strategy_name, e)
        raise ImportError(f"Strategy '{strategy_name}' not found: {e}") from e


def _build_ai_signal_data(signal: Signal, df_dict: dict, config: dict) -> dict:
    """Build signal_data dict for market_commentator.analyze_and_score()."""
    tf_config = config.get("timeframes", {})
    ltf = tf_config.get("ltf", "15m")
    mtf = tf_config.get("mtf", "1h")

    ltf_df = df_dict.get(ltf)
    mtf_df = df_dict.get(mtf)

    # Extract active FVGs/OBs
    ltf_active_fvgs = []
    ltf_active_obs = []
    try:
        if ltf_df is not None:
            ltf_active_fvgs = fvg_detector.get_active_fvgs(ltf_df, lookback=30)
            ltf_active_obs = order_block.get_active_obs(ltf_df, lookback=50)
    except Exception:
        pass

    # Sweep info from MTF
    sweep_occurred = False
    mtf_sweep_direction = 0
    mtf_sweep_level = 0
    mtf_bos_after_sweep = False
    mtf_choch_after_sweep = False

    if mtf_df is not None:
        try:
            if "sweep" in mtf_df.columns:
                sweep_occurred = bool((mtf_df["sweep"] != 0).iloc[-10:].any())
                last_sweep = mtf_df.loc[mtf_df["sweep"] != 0]
                if len(last_sweep) > 0:
                    mtf_sweep_direction = int(last_sweep["sweep"].iloc[-1])
                    if "liquidity_level" in last_sweep.columns:
                        mtf_sweep_level = float(last_sweep["liquidity_level"].iloc[-1])
            if "bos" in mtf_df.columns:
                mtf_bos_after_sweep = bool((mtf_df["bos"] != 0).iloc[-5:].any())
            if "choch" in mtf_df.columns:
                mtf_choch_after_sweep = bool((mtf_df["choch"] != 0).iloc[-5:].any())
        except Exception:
            pass

    return {
        "direction": signal.direction,
        "entry_price": signal.entry_price,
        "stop_loss": signal.stop_loss,
        "take_profit": signal.take_profit,
        "risk_reward": signal.risk_reward,
        "htf_trend": signal.metadata.get("htf_trend", 0),
        "sweep_occurred": sweep_occurred,
        "mtf_sweep_direction": mtf_sweep_direction,
        "mtf_sweep_level": mtf_sweep_level,
        "mtf_bos_after_sweep": mtf_bos_after_sweep,
        "mtf_choch_after_sweep": mtf_choch_after_sweep,
        "ltf_active_fvgs": ltf_active_fvgs,
        "ltf_active_obs": ltf_active_obs,
        "kill_zone": signal.metadata.get("kill_zone", "none"),
        "multi_tf_confluence": signal.metadata.get("multi_model_count", 1),
    }


def _compute_limit_entry(signal: Signal, df_dict: dict[str, pd.DataFrame]) -> None:
    """Compute a better-price limit entry alternative for a signal.

    For LONG: limit entry at nearest support (OB bottom, FVG bottom, swing low)
    For SHORT: limit entry at nearest resistance (OB top, FVG top, swing high)

    Modifies signal in-place by setting limit_entry_price, limit_stop_loss,
    limit_take_profit, and limit_reason.
    """
    if getattr(signal, "limit_entry_price", None) is not None:
        return  # AI directly provided a limit entry

    ltf_df = df_dict.get("15m", list(df_dict.values())[-1] if df_dict else None)
    mtf_df = df_dict.get("1h", list(df_dict.values())[1] if len(df_dict) > 1 else ltf_df)
    if ltf_df is None:
        return

    current_price = signal.entry_price
    best_limit = None
    best_reason = None

    if signal.direction == "long":
        # Look for lower entry: OB bottom, FVG bottom, swing low
        candidates = []

        # Active OBs
        active_obs = order_block.get_active_obs(ltf_df, lookback=50)
        for ob in active_obs:
            if ob["direction"] == 1 and ob["bottom"] < current_price:
                candidates.append((ob["bottom"], f"OB bottom ({ob.get('age', '?')} bar)"))

        # Active FVGs
        active_fvgs = fvg_detector.get_active_fvgs(ltf_df, lookback=30)
        for fvg in active_fvgs:
            if fvg["direction"] == 1 and fvg["bottom"] < current_price:
                candidates.append((fvg["bottom"], "FVG bottom"))

        # Swing lows
        swings = market_structure.get_swing_levels(ltf_df, lookback=30)
        for idx, price in swings.get("swing_lows", []):
            if price < current_price and price > signal.stop_loss:
                candidates.append((price, f"Swing low: ${price:,.4f}"))

        # Pick closest to current price (best fill probability)
        # Filter: must be above SL AND at least 30% of original risk away from SL
        original_risk = abs(current_price - signal.stop_loss)
        min_dist = original_risk * 0.3
        candidates = [(p, r) for p, r in candidates
                       if p > signal.stop_loss
                       and abs(p - signal.stop_loss) > min_dist]
        if candidates:
            candidates.sort(key=lambda x: current_price - x[0])
            best_limit, best_reason = candidates[0]
    else:
        # SHORT: look for higher entry
        candidates = []

        active_obs = order_block.get_active_obs(ltf_df, lookback=50)
        for ob in active_obs:
            if ob["direction"] == -1 and ob["top"] > current_price:
                candidates.append((ob["top"], f"OB top ({ob.get('age', '?')} bar)"))

        active_fvgs = fvg_detector.get_active_fvgs(ltf_df, lookback=30)
        for fvg in active_fvgs:
            if fvg["direction"] == -1 and fvg["top"] > current_price:
                candidates.append((fvg["top"], "FVG top"))

        swings = market_structure.get_swing_levels(ltf_df, lookback=30)
        for idx, price in swings.get("swing_highs", []):
            if price > current_price and price < signal.stop_loss:
                candidates.append((price, f"Swing tepe: ${price:,.4f}"))

        # Filter: must be below SL AND at least 30% of original risk away from SL
        original_risk = abs(current_price - signal.stop_loss)
        min_dist = original_risk * 0.3
        candidates = [(p, r) for p, r in candidates
                       if p < signal.stop_loss
                       and abs(p - signal.stop_loss) > min_dist]
        if candidates:
            candidates.sort(key=lambda x: x[0] - current_price)
            best_limit, best_reason = candidates[0]

    if best_limit is not None and best_limit != current_price:
        signal.limit_entry_price = round(best_limit, 8)
        signal.limit_stop_loss = signal.stop_loss  # Same SL
        signal.limit_reason = best_reason

        # Use same TPs as main signal — better entry naturally gives better R:R
        signal.limit_take_profit = signal.take_profit[:]


def _build_candidate_telemetry_snapshot(candidates: list[tuple[Signal, int]]) -> list[dict]:
    """Serialize top candidates for AI telemetry logs."""
    out = []
    for signal, priority in candidates[:10]:
        out.append({
            "strategy_name": signal.strategy_name,
            "direction": signal.direction,
            "entry_price": round(float(signal.entry_price), 8),
            "stop_loss": round(float(signal.stop_loss), 8),
            "take_profit": [round(float(tp), 8) for tp in signal.take_profit],
            "risk_reward": round(float(signal.risk_reward), 2),
            "confidence_score": int(signal.confidence_score),
            "priority": int(priority),
            "trigger_reason": str(signal.trigger_reason)[:180],
        })
    return out


def _serialize_signal_for_telemetry(signal: Signal | None) -> dict | None:
    """Serialize final selected signal for JSONL telemetry."""
    if signal is None:
        return None
    return {
        "pair": signal.pair,
        "strategy_name": signal.strategy_name,
        "direction": signal.direction,
        "entry_price": round(float(signal.entry_price), 8),
        "stop_loss": round(float(signal.stop_loss), 8),
        "take_profit": [round(float(tp), 8) for tp in signal.take_profit],
        "risk_reward": round(float(signal.risk_reward), 2),
        "confidence_score": int(signal.confidence_score),
        "timeframe": signal.timeframe,
        "metadata": {
            "entry_type": signal.metadata.get("entry_type"),
            "time_stop_bars": signal.metadata.get("time_stop_bars"),
            "market_state": signal.metadata.get("market_state"),
            "ai_candidate_judge": signal.metadata.get("ai_candidate_judge"),
            "ai_trade_plan": signal.metadata.get("ai_trade_plan"),
        },
        "ai_analysis": signal.ai_analysis,
    }


def _log_ai_decision_telemetry(
    pair: str,
    event_type: str,
    candidates: list[dict],
    selected_signal: Signal | None,
    extra: dict | None = None,
) -> None:
    """Append AI decision telemetry to JSONL for later analysis."""
    payload = {
        "ts": datetime.utcnow().isoformat() + "Z",
        "pair": pair,
        "event_type": event_type,
        "candidates": candidates,
        "selected_signal": _serialize_signal_for_telemetry(selected_signal),
    }
    if extra:
        payload.update(extra)

    try:
        os.makedirs("logs", exist_ok=True)
        with open("logs/ai_decisions.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(payload, ensure_ascii=False) + "\n")
    except Exception as e:
        logger.debug("AI telemetry log write failed for %s: %s", pair, e)


def _get_strategy_setup_profile(strategy_name: str) -> str:
    """Return a planner profile label for prompting AI with strategy context."""
    name = (strategy_name or "").lower()
    if "fakey" in name:
        return "false_breakout_reversal"
    if "breakout" in name and "retest" in name:
        return "breakout_retest_continuation"
    if "fvg" in name and "continuation" in name:
        return "trend_fvg_continuation"
    if "pullback" in name:
        return "trend_pullback_confirmation"
    if "qml" in name:
        return "quasimodo_reversal"
    if "po3" in name:
        return "session_manipulation_distribution"
    return "generic_price_action"


def _build_ai_trade_planner_signal_summary(signal: Signal) -> dict:
    """Compact summary of selected rule-based setup for AI planner prompt."""
    return {
        "strategy_name": signal.strategy_name,
        "direction": signal.direction,
        "entry_price": round(float(signal.entry_price), 8),
        "stop_loss": round(float(signal.stop_loss), 8),
        "take_profit": [round(float(tp), 8) for tp in signal.take_profit],
        "risk_reward": round(float(signal.risk_reward), 2),
        "confidence_score": int(signal.confidence_score),
        "timeframe": signal.timeframe,
        "trigger_reason": str(signal.trigger_reason)[:200],
        "market_state": signal.metadata.get("market_state"),
        "rsi": signal.metadata.get("rsi"),
    }


def _build_ai_trade_planner_options(
    signal: Signal,
    df_dict: dict[str, pd.DataFrame],
    config: dict,
) -> dict:
    """Build constrained planning options for AI (entry/SL/TP).

    The AI selects IDs only. Engine maps IDs to concrete prices and validates.
    """
    entry = float(signal.entry_price)
    sl = float(signal.stop_loss)
    risk = abs(entry - sl)
    direction = signal.direction
    market_type = config.get("market_type", signal.metadata.get("market_type", "crypto"))
    profile = _get_strategy_setup_profile(signal.strategy_name)
    original_tps = [float(tp) for tp in signal.take_profit] or [entry]

    entry_options = [
        {
            "id": "entry_market",
            "label": "market_now",
            "entry_price": round(entry, 8),
            "entry_type": "market",
            "reason": "rule-based selected entry",
        }
    ]
    if signal.limit_entry_price is not None:
        limit_entry = float(signal.limit_entry_price)
        if direction == "long" and sl < limit_entry < entry:
            entry_options.append({
                "id": "entry_limit",
                "label": "better_limit_retest",
                "entry_price": round(limit_entry, 8),
                "entry_type": "limit",
                "reason": signal.limit_reason or "engine limit alternative",
            })
            mid_entry = (entry + limit_entry) / 2.0
            if sl < mid_entry < entry:
                entry_options.append({
                    "id": "entry_mid_pullback",
                    "label": "partial_pullback_limit",
                    "entry_price": round(mid_entry, 8),
                    "entry_type": "limit",
                    "reason": "midpoint between market and limit entry",
                })
        elif direction == "short" and entry < limit_entry < sl:
            entry_options.append({
                "id": "entry_limit",
                "label": "better_limit_retest",
                "entry_price": round(limit_entry, 8),
                "entry_type": "limit",
                "reason": signal.limit_reason or "engine limit alternative",
            })
            mid_entry = (entry + limit_entry) / 2.0
            if entry < mid_entry < sl:
                entry_options.append({
                    "id": "entry_mid_pullback",
                    "label": "partial_pullback_limit",
                    "entry_price": round(mid_entry, 8),
                    "entry_type": "limit",
                    "reason": "midpoint between market and limit entry",
                })

    sl_options = [{
        "id": "sl_structural",
        "label": "structural_default",
        "stop_loss": round(sl, 8),
        "style": "balanced",
        "reason": "rule-based structural invalidation",
    }]

    if risk > 0:
        if direction == "long":
            tighter = entry - (risk * 0.9)
            wider = entry - (risk * 1.1)
            aggressive = entry - (risk * 0.8)
            valid_tighter = 0 < tighter < entry
            valid_wider = 0 < wider < entry
            valid_aggr = 0 < aggressive < entry
        else:
            tighter = entry + (risk * 0.9)
            wider = entry + (risk * 1.1)
            aggressive = entry + (risk * 0.8)
            valid_tighter = tighter > entry
            valid_wider = wider > entry
            valid_aggr = aggressive > entry

        if valid_tighter:
            sl_options.append({
                "id": "sl_tighter",
                "label": "tighter_stop",
                "stop_loss": round(tighter, 8),
                "style": "aggressive",
                "reason": "tighter than structural (~0.9R)",
            })
        if valid_wider:
            sl_options.append({
                "id": "sl_wider",
                "label": "wider_stop",
                "stop_loss": round(wider, 8),
                "style": "conservative",
                "reason": "wider buffer than structural (~1.1R)",
            })
        if profile in ("false_breakout_reversal", "quasimodo_reversal") and valid_aggr:
            sl_options.append({
                "id": "sl_aggressive_reversal",
                "label": "aggressive_reversal_stop",
                "stop_loss": round(aggressive, 8),
                "style": "aggressive",
                "reason": "tighter invalidation for reversal rejection setup",
            })

    tp_plan_options = [
        {
            "id": "tp_strategy_default",
            "label": "strategy_targets",
            "mode": "strategy_targets",
            "preview_take_profit": [round(tp, 8) for tp in original_tps],
            "reason": "use strategy-generated structural TP levels",
        },
        {
            "id": "tp_rr_conservative",
            "label": "1.2R_2.0R",
            "mode": "rr_multiples",
            "rr_targets": [1.2, 2.0],
            "reason": "faster realization / lower hold risk",
        },
        {
            "id": "tp_rr_balanced",
            "label": "1.5R_3.0R",
            "mode": "rr_multiples",
            "rr_targets": [1.5, 3.0],
            "reason": "balanced partial + runner",
        },
        {
            "id": "tp_rr_runner",
            "label": "2.0R_4.0R",
            "mode": "rr_multiples",
            "rr_targets": [2.0, 4.0],
            "reason": "trend continuation / expansion runner plan",
        },
    ]

    # Profile hints guide AI toward strategy-appropriate plans without forcing it.
    if profile in ("false_breakout_reversal", "quasimodo_reversal"):
        preferred_tp = ["tp_strategy_default", "tp_rr_conservative", "tp_rr_balanced"]
    elif profile in ("trend_fvg_continuation", "breakout_retest_continuation"):
        preferred_tp = ["tp_strategy_default", "tp_rr_balanced", "tp_rr_runner"]
    elif profile == "session_manipulation_distribution":
        preferred_tp = ["tp_strategy_default", "tp_rr_conservative", "tp_rr_balanced"]
    else:
        preferred_tp = ["tp_strategy_default", "tp_rr_balanced"]

    strategy_specific_options = _build_strategy_specific_planner_options(profile)

    return {
        "profile": profile,
        "market_type": market_type,
        "entry_options": entry_options,
        "sl_options": sl_options,
        "tp_plan_options": tp_plan_options,
        "preferred_tp_plan_ids": preferred_tp,
        "strategy_specific_options": strategy_specific_options,
        "notes": [
            "AI must choose only option IDs",
            "Final risk filters and clamps are enforced by engine",
        ],
    }


def _build_strategy_specific_planner_options(profile: str) -> dict:
    """Per-strategy planner option sets used by AI profile_plan selection.

    These options are advisory/telemetry-friendly and can be used by execution
    management later (time stop, management style, etc.).
    """
    base = {"profile": profile}
    mapping = {
        "quasimodo_reversal": {
            "confirmation_mode": ["touch_reject", "candle_close_confirm"],
            "entry_patience": ["aggressive_touch", "balanced_retest"],
            "tp_style": ["conservative", "balanced"],
            "neckline_bias": ["target_neckline_first", "direct_runner"],
        },
        "breakout_retest_continuation": {
            "retest_quality": ["wick_reject", "body_hold", "deep_retest"],
            "breakout_acceptance": ["strict_close_outside", "balanced"],
            "tp_style": ["balanced", "runner"],
            "failed_retest_guard": ["strict", "balanced"],
        },
        "trend_fvg_continuation": {
            "fvg_fill_depth": ["shallow", "midpoint", "deep"],
            "continuation_confirmation": ["instant_reject", "candle_confirm"],
            "tp_style": ["balanced", "runner"],
            "entry_patience": ["now", "retest"],
        },
        "session_manipulation_distribution": {
            "phase_focus": ["manipulation_reversal", "distribution_continuation"],
            "session_alignment": ["strict_session", "flexible_session"],
            "tp_style": ["conservative", "balanced"],
            "time_sensitivity": ["high", "medium"],
        },
        "false_breakout_reversal": {
            "trap_quality": ["strong_rejection", "close_back_inside"],
            "entry_patience": ["aggressive", "balanced"],
            "tp_style": ["conservative", "balanced"],
            "range_targeting": ["mid_first", "opposite_bound"],
        },
        "trend_pullback_confirmation": {
            "pullback_depth": ["shallow", "balanced", "deep"],
            "confirmation_mode": ["candle_confirm", "zone_touch"],
            "tp_style": ["balanced", "runner"],
            "entry_patience": ["now", "retest"],
        },
    }
    base.update(mapping.get(profile, {
        "entry_patience": ["aggressive", "balanced", "conservative"],
        "tp_style": ["conservative", "balanced", "runner"],
    }))
    return base


def _materialize_tp_plan(
    direction: str,
    entry_price: float,
    stop_loss: float,
    base_signal: Signal,
    tp_plan: dict,
) -> list[float]:
    """Convert a TP plan option into concrete TP prices."""
    mode = tp_plan.get("mode")
    if mode == "strategy_targets":
        targets = [float(tp) for tp in (base_signal.take_profit or [])]
        return targets if targets else [entry_price]

    if mode == "rr_multiples":
        rr_targets = tp_plan.get("rr_targets") or [2.0]
        risk = abs(entry_price - stop_loss)
        if risk <= 0:
            return [entry_price]
        out = []
        for rr_mult in rr_targets:
            rr_mult = float(rr_mult)
            if direction == "long":
                out.append(round(entry_price + risk * rr_mult, 8))
            else:
                out.append(round(entry_price - risk * rr_mult, 8))
        return out

    return [float(tp) for tp in (base_signal.take_profit or [entry_price])]


def _apply_ai_trade_plan(
    signal: Signal,
    plan_result: dict,
    planner_options: dict,
    risk_config: dict | None,
    config: dict,
    force_entry: bool = False,
) -> bool:
    """Apply AI-selected plan if valid; otherwise preserve rule-based plan.

    Returns True only when a valid plan is applied.
    """
    if plan_result.get("decision") != "plan":
        signal.metadata["ai_trade_plan"] = {
            "decision": plan_result.get("decision", "skip"),
            "applied": False,
            "reason": plan_result.get("reason", ""),
            "red_flags": plan_result.get("red_flags", []),
            "profile_plan": plan_result.get("profile_plan", {}),
        }
        return False

    entry_options = {o["id"]: o for o in planner_options.get("entry_options", []) if "id" in o}
    sl_options = {o["id"]: o for o in planner_options.get("sl_options", []) if "id" in o}
    tp_plan_options = {o["id"]: o for o in planner_options.get("tp_plan_options", []) if "id" in o}

    entry_opt = entry_options.get(plan_result.get("entry_option_id"))
    sl_opt = sl_options.get(plan_result.get("sl_option_id"))
    tp_opt = tp_plan_options.get(plan_result.get("tp_plan_option_id"))
    if not (entry_opt and sl_opt and tp_opt):
        return False

    new_entry = float(entry_opt["entry_price"])
    new_sl = float(sl_opt["stop_loss"])
    new_tp = _materialize_tp_plan(signal.direction, new_entry, new_sl, signal, tp_opt)
    if not new_tp:
        return False

    # Hard directional sanity checks
    if signal.direction == "long":
        if not (new_sl < new_entry):
            return False
        if any(tp <= new_entry for tp in new_tp):
            return False
    else:
        if not (new_sl > new_entry):
            return False
        if any(tp >= new_entry for tp in new_tp):
            return False

    final_tp = float(new_tp[-1])
    new_rr = calculate_rr(new_entry, new_sl, final_tp)
    if new_rr <= 0:
        return False

    market_type = config.get("market_type", signal.metadata.get("market_type", "crypto"))
    stop_dist_pct = abs(new_entry - new_sl) / new_entry * 100 if new_entry else 0
    min_stop_pct = 0.1 if market_type == "forex" else 0.5

    min_rr = 2.0
    if risk_config:
        min_rr = risk_config.get("min_rr", risk_config.get("min_risk_reward", 2.0))

    if not force_entry:
        if new_rr < min_rr:
            signal.metadata["ai_trade_plan"] = {
                "decision": "plan",
                "applied": False,
                "reason": f"planner RR {new_rr:.2f} < min {min_rr:.2f}",
                "planner_reason": plan_result.get("reason", ""),
                "selected": {
                    "entry_option_id": plan_result.get("entry_option_id"),
                    "sl_option_id": plan_result.get("sl_option_id"),
                    "tp_plan_option_id": plan_result.get("tp_plan_option_id"),
                },
                "red_flags": plan_result.get("red_flags", []),
            }
            return False
        if stop_dist_pct < min_stop_pct:
            signal.metadata["ai_trade_plan"] = {
                "decision": "plan",
                "applied": False,
                "reason": f"planner stop distance {stop_dist_pct:.3f}% < min {min_stop_pct:.1f}%",
                "planner_reason": plan_result.get("reason", ""),
                "selected": {
                    "entry_option_id": plan_result.get("entry_option_id"),
                    "sl_option_id": plan_result.get("sl_option_id"),
                    "tp_plan_option_id": plan_result.get("tp_plan_option_id"),
                },
                "red_flags": plan_result.get("red_flags", []),
            }
            return False

    original_plan = {
        "entry_price": signal.entry_price,
        "stop_loss": signal.stop_loss,
        "take_profit": signal.take_profit[:],
        "risk_reward": signal.risk_reward,
    }

    signal.entry_price = round(new_entry, 8)
    signal.stop_loss = round(new_sl, 8)
    signal.take_profit = [round(float(tp), 8) for tp in new_tp]
    signal.risk_reward = round(float(new_rr), 2)
    signal.metadata["entry_type"] = entry_opt.get("entry_type", signal.metadata.get("entry_type", "market"))
    signal.metadata["ai_trade_plan"] = {
        "decision": "plan",
        "applied": True,
        "reason": plan_result.get("reason", ""),
        "profile_plan": plan_result.get("profile_plan", {}),
        "selected": {
            "entry_option_id": entry_opt.get("id"),
            "sl_option_id": sl_opt.get("id"),
            "tp_plan_option_id": tp_opt.get("id"),
        },
        "selected_labels": {
            "entry": entry_opt.get("label"),
            "sl": sl_opt.get("label"),
            "tp": tp_opt.get("label"),
        },
        "time_stop_bars": plan_result.get("time_stop_bars"),
        "red_flags": plan_result.get("red_flags", []),
        "pre_plan": original_plan,
        "post_plan": {
            "entry_price": signal.entry_price,
            "stop_loss": signal.stop_loss,
            "take_profit": signal.take_profit[:],
            "risk_reward": signal.risk_reward,
        },
    }
    derived_time_stop = _derive_time_stop_from_profile_plan(
        signal.strategy_name,
        plan_result.get("profile_plan", {}),
    )
    final_time_stop = plan_result.get("time_stop_bars") or derived_time_stop
    if final_time_stop:
        signal.metadata["time_stop_bars"] = int(final_time_stop)
        signal.metadata["ai_trade_plan"]["time_stop_bars"] = int(final_time_stop)
    return True


def _derive_time_stop_from_profile_plan(strategy_name: str, profile_plan: dict) -> int | None:
    """Map profile-specific planner choices to a default time stop."""
    if not isinstance(profile_plan, dict) or not profile_plan:
        return None
    profile = _get_strategy_setup_profile(strategy_name)

    if profile == "session_manipulation_distribution":
        sens = profile_plan.get("time_sensitivity")
        if sens == "high":
            return 8
        if sens == "medium":
            return 16
    if profile in ("false_breakout_reversal", "quasimodo_reversal"):
        tp_style = profile_plan.get("tp_style")
        return 10 if tp_style == "conservative" else 20
    if profile in ("trend_fvg_continuation", "breakout_retest_continuation", "trend_pullback_confirmation"):
        tp_style = profile_plan.get("tp_style")
        return 18 if tp_style == "runner" else 12

    return None
