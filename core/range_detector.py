"""
Range / Consolidation detection module.

Detects horizontal consolidation zones where price oscillates between
support and resistance with multiple touch points.

3 Market Phases: Contraction (range) → Expansion (breakout) → Trend

Entry methods:
  A: Range bottom bounce (LONG)
  B: Fakeout below range + reclaim (LONG)
  C: Midpoint reaction (both directions)
  D: Range top rejection (SHORT)
  E: Fib extension reversal (back into range)
"""

import numpy as np
import pandas as pd

from core.utils import validate_ohlcv, get_logger
from strategies.base_strategy import calc_atr

logger = get_logger(__name__)


def detect_ranges(
    df: pd.DataFrame,
    min_touches: int = 3,
    min_bars: int = 15,
    max_bars: int = 80,
    touch_tolerance_atr: float = 0.4,
    range_max_pct: float = 10.0,
    range_min_pct: float = 1.5,
) -> list[dict]:
    """Detect consolidation ranges in price data.

    Scans backward with sliding windows to find horizontal price ranges
    with at least min_touches boundary touches.

    Returns list of range dicts:
        {range_top, range_low, midpoint, top_touches, bottom_touches,
         start_idx, end_idx, duration_bars, score,
         ext_1272_high, ext_1272_low, ext_1414_high, ext_1414_low,
         ext_1500_high, ext_1500_low, broken, broken_dir}
    """
    validate_ohlcv(df)

    n = len(df)
    if n < min_bars + 5:
        return []

    high = df["high"].values
    low = df["low"].values
    close = df["close"].values
    atr = calc_atr(df, 14)
    if atr <= 0:
        return []

    tolerance = atr * touch_tolerance_atr
    ranges = []

    # Sliding window: try different window sizes from large to small
    for window_size in range(max_bars, min_bars - 1, -5):
        start = max(0, n - window_size - 20)
        for begin in range(start, n - min_bars):
            end = min(begin + window_size, n - 1)
            if end - begin < min_bars:
                continue

            segment_high = high[begin:end + 1]
            segment_low = low[begin:end + 1]

            range_top = np.max(segment_high)
            range_low = np.min(segment_low)
            range_pct = (range_top - range_low) / range_low * 100 if range_low > 0 else 999

            # Filter by range size
            if range_pct > range_max_pct or range_pct < range_min_pct:
                continue

            # Count touch points
            top_touches = 0
            bottom_touches = 0
            for k in range(begin, end + 1):
                if abs(high[k] - range_top) <= tolerance:
                    top_touches += 1
                if abs(low[k] - range_low) <= tolerance:
                    bottom_touches += 1

            total_touches = top_touches + bottom_touches
            if total_touches < min_touches:
                continue
            if top_touches < 2 or bottom_touches < 2:
                continue

            # Body clustering: most closes should be in inner 60% of range
            # Real consolidation oscillates around center; trends hug edges
            segment_close = close[begin:end + 1]
            rng_width = range_top - range_low
            inner_bot = range_low + rng_width * 0.2
            inner_top = range_low + rng_width * 0.8
            inside_ratio = float(np.mean(
                (segment_close >= inner_bot) & (segment_close <= inner_top)
            ))
            if inside_ratio < 0.60:
                continue  # trend, not consolidation

            # Balance: closes roughly equal above/below midpoint
            # Slow directional drift passes inside_ratio but fails balance
            midpoint = (range_top + range_low) / 2
            above = float(np.mean(segment_close > midpoint))
            below = float(np.mean(segment_close < midpoint))
            balance = min(above, below) / max(above, below) if max(above, below) > 0 else 0
            if balance < 0.30:
                continue  # one-sided movement, not a range

            midpoint = (range_top + range_low) / 2
            duration = end - begin + 1

            # Range quality score (0-10)
            score = _calc_range_score(
                total_touches, top_touches, bottom_touches,
                duration, range_pct, min_touches,
            )

            # Fibonacci expansion levels
            rng = range_top - range_low
            ext_1272_high = range_top + rng * 0.272
            ext_1272_low = range_low - rng * 0.272
            ext_1414_high = range_top + rng * 0.414
            ext_1414_low = range_low - rng * 0.414
            ext_1500_high = range_top + rng * 0.500
            ext_1500_low = range_low - rng * 0.500

            # Check if range is broken
            broken = False
            broken_dir = 0
            current_price = close[-1]
            if current_price > range_top + tolerance:
                broken = True
                broken_dir = 1  # broke upward
            elif current_price < range_low - tolerance:
                broken = True
                broken_dir = -1  # broke downward

            ranges.append({
                "range_top": float(range_top),
                "range_low": float(range_low),
                "midpoint": float(midpoint),
                "top_touches": top_touches,
                "bottom_touches": bottom_touches,
                "start_idx": begin,
                "end_idx": end,
                "duration_bars": duration,
                "score": score,
                "ext_1272_high": float(ext_1272_high),
                "ext_1272_low": float(ext_1272_low),
                "ext_1414_high": float(ext_1414_high),
                "ext_1414_low": float(ext_1414_low),
                "ext_1500_high": float(ext_1500_high),
                "ext_1500_low": float(ext_1500_low),
                "broken": broken,
                "broken_dir": broken_dir,
            })

    # Deduplicate overlapping ranges, keep highest score
    ranges = _deduplicate_ranges(ranges, atr)
    ranges.sort(key=lambda x: -x["score"])

    logger.debug("Ranges detected: %d", len(ranges))
    return ranges[:5]


def get_active_ranges(df: pd.DataFrame, lookback: int = 200) -> list[dict]:
    """Return currently active (not fully broken) ranges.

    An active range is one where price is still within the range boundaries
    (including tolerance for fakeouts) or recently broke out.
    """
    if len(df) < 20:
        return []

    atr = calc_atr(df, 14)
    if atr <= 0:
        return []

    ranges = detect_ranges(df)
    current_price = float(df["close"].iloc[-1])
    tolerance = atr * 0.5

    active = []
    for r in ranges:
        # Include: price inside range, OR recently broke out (for expansion trades)
        in_range = (r["range_low"] - tolerance) <= current_price <= (r["range_top"] + tolerance)
        at_extension = False

        if not in_range:
            # Check if price is at a Fibonacci extension level
            for ext_key in ["ext_1272_high", "ext_1272_low", "ext_1414_high",
                            "ext_1414_low", "ext_1500_high", "ext_1500_low"]:
                ext_level = r[ext_key]
                if abs(current_price - ext_level) <= atr * 0.5:
                    at_extension = True
                    break

        if in_range or at_extension:
            active.append(r)

    return active


def _calc_range_score(
    total_touches: int,
    top_touches: int,
    bottom_touches: int,
    duration: int,
    range_pct: float,
    min_touches: int,
) -> float:
    """Calculate range quality score (0-10)."""
    score = 0.0

    # Touch count (0-4 pts)
    extra = total_touches - min_touches
    score += min(extra * 0.8, 4.0)

    # Balance between top/bottom touches (0-2 pts)
    if top_touches >= 2 and bottom_touches >= 2:
        balance = min(top_touches, bottom_touches) / max(top_touches, bottom_touches)
        score += balance * 2.0

    # Duration (0-2 pts) — longer ranges are more significant
    if duration >= 30:
        score += 2.0
    elif duration >= 20:
        score += 1.5
    elif duration >= 15:
        score += 1.0

    # Range tightness (0-2 pts) — tighter ranges = stronger breakouts
    if range_pct <= 2.0:
        score += 2.0
    elif range_pct <= 4.0:
        score += 1.0

    return min(10.0, score)


def _deduplicate_ranges(ranges: list[dict], atr: float) -> list[dict]:
    """Remove near-duplicate ranges, keeping the one with highest score."""
    if not ranges:
        return ranges

    ranges.sort(key=lambda x: -x["score"])
    result = []

    for r in ranges:
        duplicate = False
        for kept in result:
            # Check if ranges overlap significantly
            overlap_top = min(r["range_top"], kept["range_top"])
            overlap_bot = max(r["range_low"], kept["range_low"])
            if overlap_top > overlap_bot:
                overlap = overlap_top - overlap_bot
                r_range = r["range_top"] - r["range_low"]
                if r_range > 0 and overlap / r_range > 0.5:
                    duplicate = True
                    break
        if not duplicate:
            result.append(r)

    return result
