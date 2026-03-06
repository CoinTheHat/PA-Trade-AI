"""
OTE (Optimal Trade Entry) zone detection module.

Detects Fibonacci retracement zones on impulse legs for precision entries.
Golden Zone = 0.618-0.786 retracement = highest probability reversal area.

ICT OTE mantigi:
1. Son impulse bacagini bul (swing low -> hemen sonraki swing high, veya tersi)
2. Bu tek bacak uzerine Fibonacci ciz
3. Fiyat golden zone'a (0.618-0.786) geri cekilirse entry al

Sihirli Fibo extension targets: -0.236, -0.618, -1.0
"""

import numpy as np
import pandas as pd

from core.utils import validate_ohlcv, get_logger
from strategies.base_strategy import calc_atr

logger = get_logger(__name__)


def _build_impulse_legs(highs: list[tuple], lows: list[tuple]) -> list[dict]:
    """Build impulse legs from consecutive swing points.

    Merge swing highs and lows into chronological order,
    then extract consecutive pairs as impulse legs.

    Each leg: {start_idx, start_price, end_idx, end_price, direction}
    """
    # Merge all swing points into chronological order
    points = []
    for idx, price in highs:
        points.append((idx, price, "high"))
    for idx, price in lows:
        points.append((idx, price, "low"))

    points.sort(key=lambda x: x[0])

    if len(points) < 2:
        return []

    legs = []
    for i in range(len(points) - 1):
        idx_a, price_a, type_a = points[i]
        idx_b, price_b, type_b = points[i + 1]

        # Skip if same type (two consecutive highs or two consecutive lows)
        if type_a == type_b:
            continue

        if type_a == "low" and type_b == "high":
            # Upswing: low -> high = bullish OTE (buy the pullback)
            legs.append({
                "direction": 1,
                "swing_low": price_a,
                "swing_high": price_b,
                "start_idx": idx_a,
                "end_idx": idx_b,
            })
        elif type_a == "high" and type_b == "low":
            # Downswing: high -> low = bearish OTE (sell the pullback)
            legs.append({
                "direction": -1,
                "swing_high": price_a,
                "swing_low": price_b,
                "start_idx": idx_a,
                "end_idx": idx_b,
            })

    return legs


def detect_ote_zones(
    df: pd.DataFrame,
    lookback: int = 80,
    min_swing_atr_mult: float = 3.0,
) -> list[dict]:
    """Detect OTE zones from recent impulse legs.

    Identifies consecutive swing pairs (impulse legs) and computes
    Fibonacci retracement levels on each valid leg.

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

    current_price = float(df["close"].iloc[-1])
    n = len(df)

    # Build impulse legs from consecutive swing pairs
    legs = _build_impulse_legs(highs, lows)

    zones = []
    for leg in legs:
        swing_range = abs(leg["swing_high"] - leg["swing_low"])
        if swing_range < min_range:
            continue

        direction = leg["direction"]
        end_idx = leg["end_idx"]
        age = n - 1 - end_idx

        # Skip old legs
        if age > lookback:
            continue

        # Price must be pulling back into the zone
        if direction == 1:
            # Bullish: price must be below swing high (retracing)
            if current_price >= leg["swing_high"]:
                continue
            # Price should be above swing low (not broken)
            if current_price <= leg["swing_low"]:
                continue
        else:
            # Bearish: price must be above swing low (retracing)
            if current_price <= leg["swing_low"]:
                continue
            # Price should be below swing high (not broken)
            if current_price >= leg["swing_high"]:
                continue

        fib_levels = _calc_fib_levels(leg["swing_high"], leg["swing_low"], direction)

        zones.append({
            "direction": direction,
            "swing_high": leg["swing_high"],
            "swing_low": leg["swing_low"],
            "swing_range": swing_range,
            **fib_levels,
            "age": age,
        })

    # Sort by age (most recent first), deduplicate by proximity
    zones.sort(key=lambda x: x["age"])
    zones = _deduplicate_zones(zones, atr)

    logger.debug("OTE zones detected: %d (lookback=%d)", len(zones), lookback)
    return zones[:4]  # max 4 zones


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
            **z,
        })
    return result


def _calc_fib_levels(swing_high: float, swing_low: float, direction: int) -> dict:
    """Calculate Fibonacci retracement and extension levels (Sihirli Fibo).

    Retracement (pullback levels):
        0.5, 0.618, 0.65, 0.705, 0.786

    Golden Zone (entry): 0.5 – 0.65
    Stop Zone: 0.705 – 0.786  (SL placed beyond 0.786)

    Extensions (target levels):
        -0.236, -0.618, -1.0
    """
    rng = swing_high - swing_low

    if direction == 1:
        # Bullish: retracement from high towards low
        fib_50 = swing_high - rng * 0.5
        fib_618 = swing_high - rng * 0.618
        fib_65 = swing_high - rng * 0.65
        fib_705 = swing_high - rng * 0.705
        fib_786 = swing_high - rng * 0.786
        # Entry zone: 0.5 – 0.65
        golden_top = fib_50
        golden_bottom = fib_65
        # Stop zone: 0.705 – 0.786 (SL just below 0.786)
        stop_top = fib_705
        stop_bottom = fib_786
        # Extensions above swing high
        ext_236 = swing_high + rng * 0.236
        ext_618 = swing_high + rng * 0.618
        ext_100 = swing_high + rng * 1.0
    else:
        # Bearish: retracement from low towards high
        fib_50 = swing_low + rng * 0.5
        fib_618 = swing_low + rng * 0.618
        fib_65 = swing_low + rng * 0.65
        fib_705 = swing_low + rng * 0.705
        fib_786 = swing_low + rng * 0.786
        # Entry zone: 0.5 – 0.65
        golden_top = fib_65
        golden_bottom = fib_50
        # Stop zone: 0.705 – 0.786 (SL just above 0.786)
        stop_top = fib_786
        stop_bottom = fib_705
        # Extensions below swing low
        ext_236 = swing_low - rng * 0.236
        ext_618 = swing_low - rng * 0.618
        ext_100 = swing_low - rng * 1.0

    return {
        "fib_50": fib_50,
        "fib_618": fib_618,
        "fib_65": fib_65,
        "fib_705": fib_705,
        "fib_786": fib_786,
        "golden_top": golden_top,
        "golden_bottom": golden_bottom,
        "stop_top": stop_top,
        "stop_bottom": stop_bottom,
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
            overlap = min(z["golden_top"], r["golden_top"]) - max(z["golden_bottom"], r["golden_bottom"])
            if overlap > 0 and overlap > atr * 0.5:
                duplicate = True
                break
        if not duplicate:
            result.append(z)
    return result
