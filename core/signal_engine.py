"""
Signal Engine — Central orchestrator that ties all core modules together.
Runs ALL strategies per pair, picks highest confidence signal.
"""

import importlib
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

# Strategy family grouping for multi-model dedup.
# Strategies in the same family (e.g. sweep_mss_fvg + pa_fakey both trigger
# on liquidity sweeps) count as ONE signal for the multi-model bonus.
STRATEGY_FAMILY = {
    "sweep_mss_fvg": "sweep_reversal",
    "pa_fakey": "sweep_reversal",
    "pa_qml": "reversal",
    "pa_pullback_confirmation": "trend_continuation",
    "pa_fvg_continuation": "trend_continuation",
    "ob_fvg_confluence": "trend_continuation",
    "trend_pullback": "trend_continuation",
    "pa_breakout_retest": "breakout",
    "silver_bullet": "time_scalp",
    "unicorn_model": "breaker",
    "po3_forex": "po3",
    "po3_crypto": "po3",
    "funding_rate_squeeze": "funding",
    "oi_divergence": "oi",
    "vpoc_fvg_confluence": "volume_profile",
}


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

    # AI commentary (filled by market_commentator if enabled)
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

    # 3. Count multi-model confluence (with family dedup)
    # Strategies in the same family count as ONE unique signal
    def _unique_family_count(direction: str) -> int:
        families = set()
        for sig, _ in candidates:
            if sig.direction == direction:
                strat_name = sig.metadata.get("strategy", "")
                family = STRATEGY_FAMILY.get(strat_name, strat_name)
                families.add(family)
        return len(families)

    long_families = _unique_family_count("long")
    short_families = _unique_family_count("short")

    # Apply multi-model bonus (+5) only when 2+ distinct families agree
    for signal, _ in candidates:
        family_count = long_families if signal.direction == "long" else short_families
        if family_count >= 2:
            signal.confidence_score = min(100, signal.confidence_score + 5)
            signal.metadata["multi_model_count"] = family_count

    # 4. Pick best: highest confidence, then priority for ties
    candidates.sort(key=lambda x: (-x[0].confidence_score, x[1]))
    best_signal = candidates[0][0]

    # 5. Threshold check (rule-based only)
    threshold = config.get("confidence_threshold", 70)
    if best_signal.confidence_score < threshold and not force_entry:
        logger.debug(
            "Rule-based score %d below threshold %d for %s",
            best_signal.confidence_score, threshold, pair,
        )
        return None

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
        "skip_bonuses": entry_setup.metadata.get("skip_bonuses", []),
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
    """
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
