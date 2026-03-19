"""
CISD (Change in State of Delivery) chain detector.

Detects the 5-stage sequential ICT model:
  1. Liquidity Formation (equal highs/lows)
  2. Liquidity Sweep (wick beyond equal level, close back)
  3. CISD (candle closes beyond last opposite-direction candle's open)
  4. Displacement + FVG (impulsive move creating imbalance)
  5. Inversed FVG retrace (price returns to FVG for entry)

Requires signal_engine pipeline columns: sweep, sweep_price, equal_highs,
equal_lows, eq_level, fvg, fvg_top, fvg_bottom, fvg_mitigated.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from core.utils import get_logger

logger = get_logger(__name__)

DEFAULT_PARAMS = {
    "eq_sweep_tolerance": 0.012,   # max distance between eq level and sweep price
                                   # Raised 0.008→0.012: wider tolerance for altcoin volatility
    "max_cisd_bars": 8,            # max bars after sweep for CISD confirmation
                                   # Raised 5→8: some setups need 6-7 bars for delivery shift
    "max_fvg_bars": 15,            # max bars after CISD for FVG formation
                                   # Raised 10→15: displacement can build over more bars
    "max_retrace_bars": 30,        # max bars after FVG for price retrace (historical scan)
                                   # Raised 20→30: retrace can take longer on HTF setups
    "max_fvg_age_bars": 80,        # max bars since FVG formation for pending setups
                                   # Raised 60→80: 80×15m = 20h — give more time
    "min_cisd_body_ratio": 0.3,    # CISD candle min body / range ratio
                                   # Lowered 0.4→0.3: some valid CISDs have moderate wicks
    "min_fvg_size_atr": 0.15,      # FVG min size as ATR multiple
                                   # Lowered 0.2→0.15: smaller FVGs on calm markets still valid
    "min_sweep_wick_pct": 0.003,   # min sweep depth (wick_pct)
                                   # Lowered 0.005→0.003: shallow sweeps on alts still valid
    "min_confidence": 5.0,         # min confidence score to return setup
                                   # Lowered 6.0→5.0: let pa_engine scoring do final filtering
}


def find_cisd_setups(
    df: pd.DataFrame,
    atr: float,
    params: dict | None = None,
    volume_available: bool = True,
    require_retrace: bool = False,
    htf_trend: int = 0,
) -> list[dict]:
    """Find valid Liquidity Sweep → CISD → FVG (→ optional Retrace) chains.

    Args:
        df: DataFrame with signal_engine pipeline columns already populated.
        atr: Current ATR value (LTF).
        params: Override default parameters.
        volume_available: Whether volume column is usable for scoring.
        require_retrace: If True (historical/analysis mode), only return chains
            where Stage 5 (retrace to FVG) has already occurred in the data.
            If False (live/backtest mode), return chains after Stage 4 — the
            matcher handles the "is price at the FVG right now?" check.
            Default: False — live/backtest usage requires pending setups.

    Returns:
        List of setup dicts, sorted by confidence descending.
        Each setup includes 'retrace_bar' (int or None) and 'fvg_age' (bars).
    """
    p = {**DEFAULT_PARAMS, **(params or {})}
    n = len(df)
    if n < 30 or atr <= 0:
        return []

    # Required columns check
    required = ["sweep", "sweep_price", "fvg", "fvg_top", "fvg_bottom"]
    for col in required:
        if col not in df.columns:
            logger.debug("CISD: missing column %s — skipping", col)
            return []

    # Extract arrays for fast access
    sweep_vals = df["sweep"].values
    sweep_price_vals = df["sweep_price"].values
    sweep_wick_vals = df["sweep_wick_pct"].values if "sweep_wick_pct" in df.columns else np.zeros(n)
    fvg_vals = df["fvg"].values
    fvg_top_vals = df["fvg_top"].values
    fvg_bot_vals = df["fvg_bottom"].values
    fvg_mit_vals = df["fvg_mitigated"].values if "fvg_mitigated" in df.columns else np.zeros(n, dtype=bool)
    high_vals = df["high"].values
    low_vals = df["low"].values
    open_vals = df["open"].values
    close_vals = df["close"].values
    vol_vals = df["volume"].values if "volume" in df.columns and volume_available else None

    # Equal level data
    has_eq = "equal_highs" in df.columns and "equal_lows" in df.columns
    if has_eq:
        eq_high_vals = df["equal_highs"].values
        eq_low_vals = df["equal_lows"].values
        eq_level_vals = df["eq_level"].values
    else:
        logger.debug("CISD: no equal_highs/equal_lows columns — skipping")
        return []

    # Collect all equal levels for proximity matching
    eq_high_levels = []  # (bar_idx, level)
    eq_low_levels = []
    for i in range(n):
        if eq_high_vals[i] and not np.isnan(eq_level_vals[i]):
            eq_high_levels.append((i, float(eq_level_vals[i])))
        if eq_low_vals[i] and not np.isnan(eq_level_vals[i]):
            eq_low_levels.append((i, float(eq_level_vals[i])))

    # Average volume for scoring
    avg_vol = float(np.mean(vol_vals[-100:])) if vol_vals is not None and len(vol_vals) >= 100 else None

    setups = []

    # Scan for sweeps in the data
    for sweep_bar in range(n):
        s = int(sweep_vals[sweep_bar])
        if s == 0:
            continue

        sweep_price = float(sweep_price_vals[sweep_bar]) if not np.isnan(sweep_price_vals[sweep_bar]) else 0
        sweep_wick = float(sweep_wick_vals[sweep_bar]) if not np.isnan(sweep_wick_vals[sweep_bar]) else 0

        if sweep_wick < p["min_sweep_wick_pct"]:
            continue

        # ── Stage 1: Match sweep to equal level ──
        # Sellside sweep (s=-1) → match to equal lows
        # Buyside sweep (s=1) → match to equal highs
        eq_levels = eq_low_levels if s == -1 else eq_high_levels
        matched_eq = _find_nearest_eq_level(eq_levels, sweep_bar, sweep_price, p["eq_sweep_tolerance"])
        if matched_eq is None:
            continue

        eq_bar, eq_level = matched_eq

        # Trade direction: sellside sweep → bullish (long), buyside sweep → bearish (short)
        direction = 1 if s == -1 else -1

        # ── Stage 3: CISD — find last opposite candle before sweep, then confirmation ──
        cisd_level = _find_cisd_level(open_vals, close_vals, sweep_bar, direction)
        if cisd_level is None:
            continue

        cisd_bar, cisd_body_ratio = _find_cisd_confirmation(
            open_vals, close_vals, high_vals, low_vals,
            sweep_bar, cisd_level, direction,
            p["max_cisd_bars"], p["min_cisd_body_ratio"],
        )
        if cisd_bar is None:
            continue

        # ── Stage 4: Displacement + FVG after CISD ──
        fvg_info = _find_post_cisd_fvg(
            fvg_vals, fvg_top_vals, fvg_bot_vals, fvg_mit_vals,
            cisd_bar, direction, atr,
            p["max_fvg_bars"], p["min_fvg_size_atr"],
        )
        if fvg_info is None:
            continue

        fvg_bar, fvg_top, fvg_bot = fvg_info
        fvg_ce = (fvg_top + fvg_bot) / 2
        fvg_size_atr = (fvg_top - fvg_bot) / atr

        # ── Stage 5: Retrace to FVG ──
        retrace_bar = _find_retrace(
            high_vals, low_vals, close_vals,
            fvg_bar, fvg_top, fvg_bot, direction,
            p["max_retrace_bars"],
        )
        if require_retrace and retrace_bar is None:
            # Historical / analysis mode: skip incomplete chains
            continue

        # Pending-setup mode (require_retrace=False):
        # FVG must still be active — not mitigated by any bar up to current.
        if not require_retrace and retrace_bar is None:
            # Check FVG is unmitigated at the latest bar.
            # fvg_mit_vals[fvg_bar] is set True by check_fvg_mitigation when any
            # subsequent bar closes beyond the FVG boundary.
            if fvg_mit_vals[fvg_bar]:
                continue  # FVG already broken — setup invalid

            # FVG age gate: stale FVGs are unreliable even if unmitigated.
            fvg_age = (n - 1) - fvg_bar
            if fvg_age > p["max_fvg_age_bars"]:
                continue  # Too old (> ~15h on 15m bars)

        # ── Confidence scoring ──
        eq_touch_count = _count_eq_touches(eq_levels, eq_level, p["eq_sweep_tolerance"])
        sweep_depth_atr = sweep_wick * sweep_price / (100 * atr) if atr > 0 else 0
        rejection_bars = _count_rejection_bars(close_vals, sweep_bar, sweep_price, direction)

        # Displacement strength: consecutive large-body candles after CISD
        disp_strength = _displacement_strength(open_vals, close_vals, high_vals, low_vals, cisd_bar, direction, fvg_bar)

        # HTF alignment scoring from real trend data
        if htf_trend == direction:
            htf_score = 10.0   # aligned
        elif htf_trend == 0:
            htf_score = 5.0    # neutral
        else:
            htf_score = 1.0    # counter-trend

        # Sweep depth penalty: > 2.0 ATR may be liquidity run, not sweep
        if sweep_depth_atr > 2.0:
            htf_score = max(htf_score - 3.0, 0.0)

        # Volume score
        vol_score = 5.0  # neutral default
        if vol_vals is not None and avg_vol and avg_vol > 0:
            sweep_vol = float(vol_vals[sweep_bar])
            vol_ratio = sweep_vol / avg_vol
            vol_score = min(10.0, vol_ratio * 5.0)  # 2x avg = 10

        confidence = (
            _score_eq_touches(eq_touch_count) * 0.15 +
            _score_sweep_depth(sweep_depth_atr) * 0.15 +
            _score_rejection_speed(rejection_bars) * 0.15 +
            _score_body_ratio(cisd_body_ratio) * 0.15 +
            _score_fvg_size(fvg_size_atr) * 0.10 +
            _score_displacement(disp_strength) * 0.10 +
            htf_score * 0.10 +
            vol_score * 0.10
        )

        if confidence < p["min_confidence"]:
            continue

        setups.append({
            "direction": direction,
            "sweep_bar": sweep_bar,
            "sweep_price": sweep_price,
            "sweep_depth_atr": round(sweep_depth_atr, 3),
            "sweep_wick_pct": sweep_wick,
            "eq_level": eq_level,
            "eq_bar": eq_bar,
            "eq_touch_count": eq_touch_count,
            "cisd_bar": cisd_bar,
            "cisd_level": cisd_level,
            "cisd_body_ratio": round(cisd_body_ratio, 3),
            "fvg_bar": fvg_bar,
            "fvg_top": fvg_top,
            "fvg_bottom": fvg_bot,
            "fvg_ce": round(fvg_ce, 8),
            "fvg_size_atr": round(fvg_size_atr, 3),
            "fvg_age": (n - 1) - fvg_bar,          # bars since FVG formed
            "retrace_bar": retrace_bar,              # None = retrace not yet occurred
            "pending": retrace_bar is None,          # True = awaiting entry
            "confidence": round(confidence, 2),
            "scoring": {
                "eq_touch_count": round(_score_eq_touches(eq_touch_count), 1),
                "sweep_depth": round(_score_sweep_depth(sweep_depth_atr), 1),
                "rejection_speed": round(_score_rejection_speed(rejection_bars), 1),
                "cisd_body_ratio": round(_score_body_ratio(cisd_body_ratio), 1),
                "fvg_size": round(_score_fvg_size(fvg_size_atr), 1),
                "displacement": round(_score_displacement(disp_strength), 1),
                "sweep_volume": round(vol_score, 1),
            },
        })

    # Sort by confidence descending, then by recency (most recent first)
    setups.sort(key=lambda x: (-x["confidence"], -(x["retrace_bar"] or 0)))

    if setups:
        logger.debug(
            "CISD chains: %d found (best confidence=%.1f, sweep_bar=%d)",
            len(setups), setups[0]["confidence"], setups[0]["sweep_bar"],
        )
    return setups


# ── Helper functions ───────────────────────────────────────────────


def _find_nearest_eq_level(
    eq_levels: list[tuple[int, float]],
    sweep_bar: int,
    sweep_price: float,
    tolerance: float,
) -> tuple[int, float] | None:
    """Find the nearest equal level to a sweep price within tolerance."""
    best = None
    best_dist = float("inf")
    for bar_idx, level in eq_levels:
        if bar_idx >= sweep_bar:
            continue  # eq level must form before sweep
        dist = abs(sweep_price - level) / level if level > 0 else float("inf")
        if dist <= tolerance and dist < best_dist:
            best = (bar_idx, level)
            best_dist = dist
    return best


def _find_cisd_level(
    open_vals: np.ndarray,
    close_vals: np.ndarray,
    sweep_bar: int,
    direction: int,
) -> float | None:
    """Find the CISD level — the open of the opposite-direction candle SERIES before sweep.

    ICT definition: the open of the candle that STARTED the most recent
    opposite-direction delivery series, not just the last single candle.

    For bullish (direction=1): find bearish candle series before sweep → open of FIRST candle
    For bearish (direction=-1): find bullish candle series before sweep → open of FIRST candle
    """
    # Step 1: find the last opposite candle (end of the series)
    series_end = None
    for i in range(sweep_bar, max(sweep_bar - 10, -1), -1):
        o = float(open_vals[i])
        c = float(close_vals[i])
        if direction == 1 and c < o:  # bearish candle
            series_end = i
            break
        if direction == -1 and c > o:  # bullish candle
            series_end = i
            break
    if series_end is None:
        return None

    # Step 2: walk back to find the START of this consecutive series
    series_start = series_end
    for i in range(series_end - 1, max(sweep_bar - 10, -1), -1):
        o = float(open_vals[i])
        c = float(close_vals[i])
        if direction == 1 and c < o:  # still bearish
            series_start = i
        elif direction == -1 and c > o:  # still bullish
            series_start = i
        else:
            break  # series broken

    return float(open_vals[series_start])


def _find_cisd_confirmation(
    open_vals: np.ndarray,
    close_vals: np.ndarray,
    high_vals: np.ndarray,
    low_vals: np.ndarray,
    sweep_bar: int,
    cisd_level: float,
    direction: int,
    max_bars: int,
    min_body_ratio: float,
) -> tuple[int | None, float]:
    """Find bar where price confirms CISD by closing beyond the level.

    Returns (bar_index, body_ratio) or (None, 0).
    """
    n = len(close_vals)
    for i in range(sweep_bar + 1, min(sweep_bar + max_bars + 1, n)):
        c = float(close_vals[i])
        o = float(open_vals[i])
        h = float(high_vals[i])
        l = float(low_vals[i])
        candle_range = h - l
        if candle_range <= 0:
            continue

        body = abs(c - o)
        body_ratio = body / candle_range

        if direction == 1 and c > cisd_level and body_ratio >= min_body_ratio:
            return (i, body_ratio)
        if direction == -1 and c < cisd_level and body_ratio >= min_body_ratio:
            return (i, body_ratio)

    return (None, 0.0)


def _find_post_cisd_fvg(
    fvg_vals: np.ndarray,
    fvg_top_vals: np.ndarray,
    fvg_bot_vals: np.ndarray,
    fvg_mit_vals: np.ndarray,
    cisd_bar: int,
    direction: int,
    atr: float,
    max_bars: int,
    min_size_atr: float,
) -> tuple[int, float, float] | None:
    """Find first valid FVG after CISD confirmation in the same direction.

    Returns (fvg_bar, fvg_top, fvg_bottom) or None.
    """
    n = len(fvg_vals)
    for i in range(cisd_bar + 1, min(cisd_bar + max_bars + 1, n)):
        fvg_dir = int(fvg_vals[i])
        if fvg_dir != direction:
            continue
        if fvg_mit_vals[i]:
            continue

        top = float(fvg_top_vals[i])
        bot = float(fvg_bot_vals[i])
        if np.isnan(top) or np.isnan(bot):
            continue

        size = top - bot
        if atr > 0 and size / atr < min_size_atr:
            continue

        return (i, top, bot)

    return None


def _find_retrace(
    high_vals: np.ndarray,
    low_vals: np.ndarray,
    close_vals: np.ndarray,
    fvg_bar: int,
    fvg_top: float,
    fvg_bot: float,
    direction: int,
    max_bars: int,
) -> int | None:
    """Find bar where price retraces into FVG zone without full mitigation.

    Returns bar index or None.
    """
    n = len(high_vals)
    # Price must first move away from FVG, then come back
    moved_away = False

    for i in range(fvg_bar + 1, min(fvg_bar + max_bars + 1, n)):
        h = float(high_vals[i])
        l = float(low_vals[i])
        c = float(close_vals[i])

        # Check if price moved away from FVG
        if direction == 1:  # bullish — price should go up first, then retrace down to FVG
            if l > fvg_top:
                moved_away = True
            # Full mitigation: close below FVG bottom → FVG used up
            if moved_away and c < fvg_bot:
                return None
            # Retrace: price touches FVG zone
            if moved_away and l <= fvg_top:
                return i
        else:  # bearish — price should go down first, then retrace up to FVG
            if h < fvg_bot:
                moved_away = True
            # Full mitigation: close above FVG top → FVG used up
            if moved_away and c > fvg_top:
                return None
            # Retrace: price touches FVG zone
            if moved_away and h >= fvg_bot:
                return i

    return None


def _count_eq_touches(
    eq_levels: list[tuple[int, float]],
    target_level: float,
    tolerance: float,
) -> int:
    """Count how many equal level points are near the target level."""
    count = 0
    for _, level in eq_levels:
        if level > 0 and abs(level - target_level) / level <= tolerance:
            count += 1
    return count


def _count_rejection_bars(
    close_vals: np.ndarray,
    sweep_bar: int,
    sweep_price: float,
    direction: int,
) -> int:
    """Count bars after sweep until close moves decisively away from sweep level."""
    n = len(close_vals)
    for offset in range(1, min(6, n - sweep_bar)):
        c = float(close_vals[sweep_bar + offset])
        if direction == 1 and c > sweep_price:
            return offset
        if direction == -1 and c < sweep_price:
            return offset
    return 5  # slow rejection


def _displacement_strength(
    open_vals: np.ndarray,
    close_vals: np.ndarray,
    high_vals: np.ndarray,
    low_vals: np.ndarray,
    cisd_bar: int,
    direction: int,
    fvg_bar: int,
) -> float:
    """Score displacement strength: consecutive large-body candles in direction after CISD.

    Returns 0-10 score.
    """
    consec_strong = 0
    for i in range(cisd_bar, min(fvg_bar + 1, len(open_vals))):
        o = float(open_vals[i])
        c = float(close_vals[i])
        h = float(high_vals[i])
        l = float(low_vals[i])
        candle_range = h - l
        if candle_range <= 0:
            continue
        body = abs(c - o)
        body_ratio = body / candle_range
        correct_dir = (direction == 1 and c > o) or (direction == -1 and c < o)
        if correct_dir and body_ratio > 0.5:
            consec_strong += 1
    # 1 candle = 4, 2 = 7, 3+ = 10
    if consec_strong >= 3:
        return 10.0
    if consec_strong == 2:
        return 7.0
    if consec_strong == 1:
        return 4.0
    return 1.0


# ── Scoring functions (0-10 scale) ──────────────────────────────────


def _score_eq_touches(count: int) -> float:
    if count >= 4:
        return 10.0
    if count == 3:
        return 8.0
    if count == 2:
        return 5.0
    return 2.0


def _score_sweep_depth(depth_atr: float) -> float:
    if depth_atr >= 1.0:
        return 10.0
    if depth_atr >= 0.5:
        return 7.0
    if depth_atr >= 0.2:
        return 5.0
    return 2.0


def _score_rejection_speed(bars: int) -> float:
    if bars <= 1:
        return 10.0
    if bars == 2:
        return 8.0
    if bars == 3:
        return 5.0
    return 2.0


def _score_body_ratio(ratio: float) -> float:
    if ratio >= 0.8:
        return 10.0
    if ratio >= 0.6:
        return 7.0
    if ratio >= 0.4:
        return 5.0
    return 2.0


def _score_fvg_size(size_atr: float) -> float:
    if size_atr >= 1.0:
        return 10.0
    if size_atr >= 0.6:
        return 7.0
    if size_atr >= 0.3:
        return 5.0
    return 2.0


def _score_displacement(strength: float) -> float:
    return strength  # already 0-10
