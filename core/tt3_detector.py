"""
TT3 (Three Tap) detector module.

ALFA CRYPTO Three Tap konsepti:
1. Fiyat bir seviyeye uğrar ve tepki alır → likidite oluşur
2. Aynı seviyeye 2. kez gelir, 1. hareketin likiditesini ALIR, döner
3. 3. gelişte 2. hareketin likiditesini ALMADAN döner → ENTRY

SL = 2. tap'ın extremity'si (en derin nokta)
TP = Range ortalaması → karşı sınır (veya DOL)
"""

import numpy as np
import pandas as pd

from core.utils import validate_ohlcv, get_logger
from strategies.base_strategy import calc_atr

logger = get_logger(__name__)


def detect_tt3_zones(
    df: pd.DataFrame,
    lookback: int = 80,
    cluster_atr_mult: float = 0.5,
) -> list[dict]:
    """Detect Three Tap zones with Alfa Crypto liquidity rules.

    Scans swing highs/lows for the 3-tap pattern:
    - Tap 1: touch level, react
    - Tap 2: sweep tap 1 liquidity (go beyond tap 1), react
    - Tap 3: touch level WITHOUT sweeping tap 2 → active zone

    Returns list of TT3 zone dicts:
        {direction, top, bottom, level, tap_count, taps,
         tap2_extreme, age, strength, side}
    """
    validate_ohlcv(df)

    if len(df) < 30:
        return []

    from core.market_structure import get_swing_levels

    atr = calc_atr(df, 14)
    if atr <= 0:
        return []

    tolerance = atr * cluster_atr_mult
    min_reaction = atr * 1.5  # minimum bounce between taps (filters noise)
    swings = get_swing_levels(df, lookback=lookback)
    swing_highs = swings.get("swing_highs", [])  # [(idx, price), ...]
    swing_lows = swings.get("swing_lows", [])

    high_arr = df["high"].values
    low_arr = df["low"].values
    current_price = float(df["close"].iloc[-1])
    n = len(df)

    zones = []

    # ── Bullish TT3: 3 taps at support (swing lows) ──
    # Tap 2 must sweep tap 1 (lower low), tap 3 must NOT sweep tap 2
    low_groups = _find_tt3_patterns(
        swing_lows, tolerance, side="low",
        highs=high_arr, lows=low_arr, min_reaction=min_reaction,
    )
    for grp in low_groups:
        tap3_idx = grp["tap3"][0]
        age = n - 1 - tap3_idx

        if age > lookback:
            continue

        level = grp["level"]
        # Price must be approaching (within 1.5 ATR)
        if current_price > level + atr * 1.5:
            continue
        # Price shouldn't have broken far below tap2 (invalidated)
        if current_price < grp["tap2_extreme"] - atr * 0.3:
            continue

        zone_half = tolerance * 0.4
        zones.append({
            "direction": 1,
            "top": level + zone_half,
            "bottom": level - zone_half,
            "level": level,
            "tap_count": 3,
            "taps": [grp["tap1"], grp["tap2"], grp["tap3"]],
            "tap2_extreme": grp["tap2_extreme"],
            "age": age,
            "strength": 3.0,
            "side": "sellside_taps",
        })

    # ── Bearish TT3: 3 taps at resistance (swing highs) ──
    # Tap 2 must sweep tap 1 (higher high), tap 3 must NOT sweep tap 2
    high_groups = _find_tt3_patterns(
        swing_highs, tolerance, side="high",
        highs=high_arr, lows=low_arr, min_reaction=min_reaction,
    )
    for grp in high_groups:
        tap3_idx = grp["tap3"][0]
        age = n - 1 - tap3_idx

        if age > lookback:
            continue

        level = grp["level"]
        # Price must be approaching
        if current_price < level - atr * 1.5:
            continue
        # Price shouldn't have broken far above tap2 (invalidated)
        if current_price > grp["tap2_extreme"] + atr * 0.3:
            continue

        zone_half = tolerance * 0.4
        zones.append({
            "direction": -1,
            "top": level + zone_half,
            "bottom": level - zone_half,
            "level": level,
            "tap_count": 3,
            "taps": [grp["tap1"], grp["tap2"], grp["tap3"]],
            "tap2_extreme": grp["tap2_extreme"],
            "age": age,
            "strength": 3.0,
            "side": "buyside_taps",
        })

    zones.sort(key=lambda x: x["age"])
    logger.debug("TT3 zones detected: %d (lookback=%d)", len(zones), lookback)
    return zones[:6]


def _find_tt3_patterns(
    swings: list[tuple[int, float]],
    tolerance: float,
    side: str,
    highs: np.ndarray | None = None,
    lows: np.ndarray | None = None,
    min_reaction: float = 0.0,
) -> list[dict]:
    """Find valid 3-tap patterns with liquidity sweep rules.

    For lows (bullish):
        tap2 < tap1 (sweeps liquidity), tap3 > tap2 (doesn't sweep)
    For highs (bearish):
        tap2 > tap1 (sweeps liquidity), tap3 < tap2 (doesn't sweep)

    Args:
        min_reaction: minimum price reaction (bounce) between taps.
            For lows: price must rally at least this much above tap level
            between consecutive taps. Filters noise consolidations.

    Returns list of {tap1, tap2, tap3, tap2_extreme, level}
    """
    if len(swings) < 3:
        return []

    MIN_BARS_BETWEEN = 8  # minimum bars between taps (was 5)

    # Sort by time
    sorted_swings = sorted(swings, key=lambda x: x[0])
    patterns = []

    for i in range(len(sorted_swings) - 2):
        tap1_idx, tap1_price = sorted_swings[i]

        for j in range(i + 1, len(sorted_swings) - 1):
            tap2_idx, tap2_price = sorted_swings[j]

            # Minimum time gap between tap1 and tap2
            if tap2_idx - tap1_idx < MIN_BARS_BETWEEN:
                continue

            # Tap 1 and tap 2 must be near the same level (tight: 1.0x tolerance)
            if abs(tap1_price - tap2_price) > tolerance:
                continue

            if side == "low":
                # Tap 2 must sweep tap 1: tap2 < tap1 (lower low)
                if tap2_price >= tap1_price:
                    continue
                # Reaction check: price must bounce UP at least min_reaction between taps
                if min_reaction > 0 and highs is not None:
                    max_high = np.max(highs[tap1_idx:tap2_idx + 1])
                    if max_high - tap1_price < min_reaction:
                        continue  # no meaningful bounce → noise
            else:
                # Tap 2 must sweep tap 1: tap2 > tap1 (higher high)
                if tap2_price <= tap1_price:
                    continue
                # Reaction check: price must drop DOWN at least min_reaction between taps
                if min_reaction > 0 and lows is not None:
                    min_low = np.min(lows[tap1_idx:tap2_idx + 1])
                    if tap1_price - min_low < min_reaction:
                        continue  # no meaningful drop → noise

            for k in range(j + 1, len(sorted_swings)):
                tap3_idx, tap3_price = sorted_swings[k]

                # Minimum time gap between tap2 and tap3
                if tap3_idx - tap2_idx < MIN_BARS_BETWEEN:
                    continue

                # Tap 3 must be near the same level as tap 1/2 (tight)
                avg_level = (tap1_price + tap2_price) / 2
                if abs(tap3_price - avg_level) > tolerance:
                    continue

                if side == "low":
                    # Tap 3 must NOT sweep tap 2: tap3 > tap2
                    if tap3_price <= tap2_price:
                        continue
                    # Reaction between tap2 and tap3
                    if min_reaction > 0 and highs is not None:
                        max_high = np.max(highs[tap2_idx:tap3_idx + 1])
                        if max_high - tap2_price < min_reaction:
                            continue
                    tap2_extreme = tap2_price  # lowest point (SL)
                else:
                    # Tap 3 must NOT sweep tap 2: tap3 < tap2
                    if tap3_price >= tap2_price:
                        continue
                    # Reaction between tap2 and tap3
                    if min_reaction > 0 and lows is not None:
                        min_low = np.min(lows[tap2_idx:tap3_idx + 1])
                        if tap2_price - min_low < min_reaction:
                            continue
                    tap2_extreme = tap2_price  # highest point (SL)

                level = (tap1_price + tap2_price + tap3_price) / 3

                patterns.append({
                    "tap1": (tap1_idx, tap1_price),
                    "tap2": (tap2_idx, tap2_price),
                    "tap3": (tap3_idx, tap3_price),
                    "tap2_extreme": tap2_extreme,
                    "level": level,
                })
                break  # found valid tap3 for this tap2
            else:
                continue  # no valid tap3 found, try next tap2
            break  # tap3 found → stop searching tap2 for this tap1

    # Deduplicate by proximity
    return _deduplicate_tt3(patterns, tolerance)


def _deduplicate_tt3(patterns: list[dict], tolerance: float) -> list[dict]:
    """Remove overlapping TT3 patterns, keep most recent."""
    if not patterns:
        return patterns

    # Sort by recency (tap3 index, most recent first)
    patterns.sort(key=lambda x: -x["tap3"][0])
    result = []

    for p in patterns:
        duplicate = False
        for r in result:
            if abs(p["level"] - r["level"]) <= tolerance:
                duplicate = True
                break
        if not duplicate:
            result.append(p)

    return result


def get_active_tt3s(df: pd.DataFrame, lookback: int = 80) -> list[dict]:
    """PA Engine-compatible wrapper."""
    return detect_tt3_zones(df, lookback=lookback)
