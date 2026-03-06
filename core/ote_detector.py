"""
OTE (Optimal Trade Entry) zone detection module.

Detects Fibonacci retracement zones on swing moves for precision entries.
Golden Zone = 0.618–0.786 retracement = highest probability reversal area.

Sihirli Fibo extension targets: -0.236, -0.618, -1.0
"""

import numpy as np
import pandas as pd

from core.utils import validate_ohlcv, get_logger
from strategies.base_strategy import calc_atr

logger = get_logger(__name__)


def detect_ote_zones(
    df: pd.DataFrame,
    lookback: int = 80,
    min_swing_atr_mult: float = 3.0,
) -> list[dict]:
    """Detect OTE (Optimal Trade Entry) zones from recent swing moves.

    Scans swing highs/lows and computes Fibonacci retracement levels.
    Only considers swings with range >= min_swing_atr_mult * ATR.

    Returns list of OTE zone dicts sorted by recency:
        {direction, swing_high, swing_low, golden_top, golden_bottom,
         fib_50, fib_618, fib_705, fib_786,
         ext_236, ext_618, ext_100, age}
    """
    validate_ohlcv(df)

    if len(df) < 30:
        return []

    from core.market_structure import get_swing_levels

    atr = calc_atr(df, 14)
    if atr <= 0:
        return []

    min_range = atr * min_swing_atr_mult
    swings = get_swing_levels(df, lookback=lookback)
    highs = swings.get("swing_highs", [])
    lows = swings.get("swing_lows", [])

    if not highs or not lows:
        return []

    zones = []
    current_price = float(df["close"].iloc[-1])
    n = len(df)
    high_vals = df["high"].values
    low_vals = df["low"].values

    # Build paired swings: find the most recent significant swing pairs
    # For bullish OTE: swing_low → swing_high (pullback buy)
    # For bearish OTE: swing_high → swing_low (pullback sell)

    for sh_idx, sh_price in highs:
        for sl_idx, sl_price in lows:
            swing_range = abs(sh_price - sl_price)
            if swing_range < min_range:
                continue

            # Determine direction by which pivot came first
            if sl_idx < sh_idx:
                # Low came first → upswing → bullish OTE (buy the pullback)
                direction = 1
                # Price must be pulling back (below swing high)
                if current_price >= sh_price:
                    continue
                age = n - 1 - sh_idx
                start, end = sl_idx, sh_idx
            else:
                # High came first → downswing → bearish OTE (sell the pullback)
                direction = -1
                # Price must be pulling back (above swing low)
                if current_price <= sl_price:
                    continue
                age = n - 1 - sl_idx
                start, end = sh_idx, sl_idx

            # Skip very old swings
            if age > lookback:
                continue

            # Skip if swing points are too far apart (noisy, not a clean leg)
            if end - start > 40:
                continue

            # CLEAN IMPULSE CHECK: between the two swing points, the max
            # counter-move should be < 50% of the total range.
            # This filters out random swing pairs with noise in between.
            segment_highs = high_vals[start:end + 1]
            segment_lows = low_vals[start:end + 1]
            if direction == 1:
                # Upswing: max drawdown from running high should be small
                max_counter = float(np.max(segment_highs) - np.min(segment_lows[1:]))  # exclude start
                # But the "running" check is simpler: deepest pullback within the leg
                running_max = segment_highs[0]
                worst_pullback = 0.0
                for k in range(1, len(segment_highs)):
                    running_max = max(running_max, float(segment_highs[k]))
                    pullback = running_max - float(segment_lows[k])
                    worst_pullback = max(worst_pullback, pullback)
            else:
                # Downswing: max rally from running low should be small
                running_min = segment_lows[0]
                worst_pullback = 0.0
                for k in range(1, len(segment_lows)):
                    running_min = min(running_min, float(segment_lows[k]))
                    pullback = float(segment_highs[k]) - running_min
                    worst_pullback = max(worst_pullback, pullback)

            if worst_pullback > swing_range * 0.50:
                continue  # too noisy, not a clean impulse

            # Calculate Fibonacci retracement levels
            fib_levels = _calc_fib_levels(sh_price, sl_price, direction)

            zones.append({
                "direction": direction,
                "swing_high": sh_price,
                "swing_low": sl_price,
                "swing_range": swing_range,
                **fib_levels,
                "age": age,
            })

    # Sort by age (most recent first), deduplicate by proximity
    zones.sort(key=lambda x: x["age"])
    zones = _deduplicate_zones(zones, atr)

    logger.debug("OTE zones detected: %d (lookback=%d)", len(zones), lookback)
    return zones[:6]  # max 6 zones


def get_active_otes(df: pd.DataFrame, lookback: int = 80) -> list[dict]:
    """PA Engine-compatible wrapper: returns zones with top/bottom/strength/age."""
    zones = detect_ote_zones(df, lookback=lookback)
    result = []
    for z in zones:
        result.append({
            "direction": z["direction"],
            "top": z["golden_top"],
            "bottom": z["golden_bottom"],
            "strength": z["swing_range"],
            "age": z["age"],
            **z,  # preserve all original data as source_data
        })
    return result


def _calc_fib_levels(swing_high: float, swing_low: float, direction: int) -> dict:
    """Calculate Fibonacci retracement and extension levels.

    Retracement (pullback levels):
        0.5, 0.618, 0.705, 0.786

    Extensions (target levels — "Sihirli Fibo"):
        -0.236, -0.618, -1.0
    """
    rng = swing_high - swing_low

    if direction == 1:
        # Bullish: retracement from high towards low
        fib_50 = swing_high - rng * 0.5
        fib_618 = swing_high - rng * 0.618
        fib_705 = swing_high - rng * 0.705
        fib_786 = swing_high - rng * 0.786
        golden_top = fib_618
        golden_bottom = fib_786
        # Extensions above swing high
        ext_236 = swing_high + rng * 0.236
        ext_618 = swing_high + rng * 0.618
        ext_100 = swing_high + rng * 1.0
    else:
        # Bearish: retracement from low towards high
        fib_50 = swing_low + rng * 0.5
        fib_618 = swing_low + rng * 0.618
        fib_705 = swing_low + rng * 0.705
        fib_786 = swing_low + rng * 0.786
        golden_top = fib_786
        golden_bottom = fib_618
        # Extensions below swing low
        ext_236 = swing_low - rng * 0.236
        ext_618 = swing_low - rng * 0.618
        ext_100 = swing_low - rng * 1.0

    return {
        "fib_50": fib_50,
        "fib_618": fib_618,
        "fib_705": fib_705,
        "fib_786": fib_786,
        "golden_top": golden_top,
        "golden_bottom": golden_bottom,
        "ext_236": ext_236,
        "ext_618": ext_618,
        "ext_100": ext_100,
    }


def _deduplicate_zones(zones: list[dict], atr: float) -> list[dict]:
    """Remove near-duplicate zones (same direction, overlapping golden zones)."""
    if not zones:
        return zones
    result = [zones[0]]
    for z in zones[1:]:
        duplicate = False
        for r in result:
            if z["direction"] != r["direction"]:
                continue
            # Check if golden zones overlap significantly
            overlap = min(z["golden_top"], r["golden_top"]) - max(z["golden_bottom"], r["golden_bottom"])
            if overlap > 0 and overlap > atr * 0.5:
                duplicate = True
                break
        if not duplicate:
            result.append(z)
    return result
