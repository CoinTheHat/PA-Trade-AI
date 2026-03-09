"""
Signal Engine — Core analysis pipeline + strategy loader.

PA Engine is the sole decision maker. This module provides:
  - run_core_analysis(): SMC/ICT indicator pipeline
  - Signal dataclass: universal signal format
  - load_strategy(): dynamic strategy loader (used for exit logic)
  - has_displacement(): ICT displacement candle helper
"""

import importlib
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional

import pandas as pd

from core.utils import get_logger
from core import market_structure, fvg_detector, order_block, liquidity, session_tracker, ftr_detector

logger = get_logger(__name__)


@dataclass
class Signal:
    """Trading signal produced by PA Engine or strategy pipeline."""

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
    df: pd.DataFrame, swing_length: int = 5, timeframe: str | None = None
) -> pd.DataFrame:
    """Run all core analysis modules on a single DataFrame.

    Args:
        timeframe: optional TF label (e.g. "15m", "4h"). When set,
                   session_tracker is skipped for 4h+ TFs where intraday
                   session data is meaningless.
    """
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
            _log.warning("SMC detector '%s' failed: %s", name, _e)

    # Session tracker is only meaningful for intraday TFs (< 4h).
    _htf_set = {"4h", "6h", "12h", "1d", "1w"}
    if timeframe not in _htf_set:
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


# Public alias for strategy imports
has_displacement = _has_displacement


def load_strategy(strategy_name: str):
    """Dynamically load a strategy class by name.

    Used by position_manager for exit logic (get_exit method).
    """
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
        # Legacy alias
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
