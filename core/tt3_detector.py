"""
TT3 (Three Tap) detector module.

ALFA CRYPTO Three Tap konsepti:
1. Fiyat bir seviyeye uğrar ve tepki alır → likidite oluşur
2. Aynı seviyeye 2. kez gelir, 1. hareket sonucu oluşan likiditeyi alır, döner
3. 3. gelişte konsept aktif olur — entry alınır

Mantık:
- Swing high/low seviyelerini cluster'la (yakın seviyeler = aynı seviye)
- 3+ kez dokunulan seviyeleri bul
- Son dokunuş "aktif" ise (fiyat şu an o bölgede) zone döndür
"""

import numpy as np
import pandas as pd

from core.utils import validate_ohlcv, get_logger
from strategies.base_strategy import calc_atr

logger = get_logger(__name__)


def _cluster_levels(levels: list[tuple[int, float]], tolerance: float) -> list[dict]:
    """Cluster nearby price levels into groups.

    Args:
        levels: list of (bar_index, price)
        tolerance: max distance to be in the same cluster

    Returns list of clusters: {price, touches: [(idx, price)], count}
    """
    if not levels:
        return []

    # Sort by price for clustering
    sorted_levels = sorted(levels, key=lambda x: x[1])
    clusters: list[dict] = []

    current_cluster = {"prices": [sorted_levels[0][1]], "touches": [sorted_levels[0]]}

    for i in range(1, len(sorted_levels)):
        idx, price = sorted_levels[i]
        cluster_avg = sum(current_cluster["prices"]) / len(current_cluster["prices"])

        if abs(price - cluster_avg) <= tolerance:
            current_cluster["prices"].append(price)
            current_cluster["touches"].append((idx, price))
        else:
            # Finalize current cluster
            clusters.append({
                "price": sum(current_cluster["prices"]) / len(current_cluster["prices"]),
                "touches": sorted(current_cluster["touches"], key=lambda x: x[0]),
                "count": len(current_cluster["touches"]),
            })
            current_cluster = {"prices": [price], "touches": [(idx, price)]}

    # Finalize last cluster
    clusters.append({
        "price": sum(current_cluster["prices"]) / len(current_cluster["prices"]),
        "touches": sorted(current_cluster["touches"], key=lambda x: x[0]),
        "count": len(current_cluster["touches"]),
    })

    return clusters


def detect_tt3_zones(
    df: pd.DataFrame,
    lookback: int = 80,
    min_taps: int = 3,
    cluster_atr_mult: float = 0.3,
) -> list[dict]:
    """Detect Three Tap zones.

    Finds price levels that have been tapped 3+ times (swing highs or swing lows).
    The zone is active if the most recent tap is recent enough for entry.

    Returns list of TT3 zone dicts:
        {direction, top, bottom, level, tap_count, taps, age, strength}
    """
    validate_ohlcv(df)

    if len(df) < 30:
        return []

    from core.market_structure import get_swing_levels

    atr = calc_atr(df, 14)
    if atr <= 0:
        return []

    tolerance = atr * cluster_atr_mult
    swings = get_swing_levels(df, lookback=lookback)
    highs = swings.get("swing_highs", [])
    lows = swings.get("swing_lows", [])

    current_price = float(df["close"].iloc[-1])
    n = len(df)

    zones = []

    # Cluster swing highs — 3+ taps at resistance = bearish TT3
    high_clusters = _cluster_levels(highs, tolerance)
    for cluster in high_clusters:
        if cluster["count"] < min_taps:
            continue

        level = cluster["price"]
        last_tap_idx = cluster["touches"][-1][0]
        age = n - 1 - last_tap_idx

        # Zone must be recent enough
        if age > lookback:
            continue

        # Price must be approaching the level (within 1.5 ATR)
        if current_price < level - atr * 1.5:
            continue
        # Price shouldn't have broken far above (invalidated)
        if current_price > level + atr * 0.5:
            continue

        zone_half = tolerance * 0.5
        zones.append({
            "direction": -1,  # bearish — resistance being tapped
            "top": level + zone_half,
            "bottom": level - zone_half,
            "level": level,
            "tap_count": cluster["count"],
            "taps": cluster["touches"],
            "age": age,
            "strength": float(cluster["count"]),
            "side": "buyside_taps",
        })

    # Cluster swing lows — 3+ taps at support = bullish TT3
    low_clusters = _cluster_levels(lows, tolerance)
    for cluster in low_clusters:
        if cluster["count"] < min_taps:
            continue

        level = cluster["price"]
        last_tap_idx = cluster["touches"][-1][0]
        age = n - 1 - last_tap_idx

        if age > lookback:
            continue

        # Price must be approaching the level (within 1.5 ATR)
        if current_price > level + atr * 1.5:
            continue
        # Price shouldn't have broken far below (invalidated)
        if current_price < level - atr * 0.5:
            continue

        zone_half = tolerance * 0.5
        zones.append({
            "direction": 1,  # bullish — support being tapped
            "top": level + zone_half,
            "bottom": level - zone_half,
            "level": level,
            "tap_count": cluster["count"],
            "taps": cluster["touches"],
            "age": age,
            "strength": float(cluster["count"]),
            "side": "sellside_taps",
        })

    # Sort by recency
    zones.sort(key=lambda x: x["age"])

    logger.debug("TT3 zones detected: %d (lookback=%d)", len(zones), lookback)
    return zones[:6]


def get_active_tt3s(df: pd.DataFrame, lookback: int = 80) -> list[dict]:
    """PA Engine-compatible wrapper: returns zones with top/bottom/strength/age."""
    return detect_tt3_zones(df, lookback=lookback)
