"""
Level Scorer — assigns a strength score (0-500) to each S/R level.

Scoring criteria:
1. Touch count (max 125): how many candles touched the level
2. Volume (max 100): avg volume at touches vs overall avg
3. Recency (max 100): exponential decay based on age
4. Rejection strength (max 100): wick length vs candle range
5. Source type (max 75): HTF OB > MTF OB > FVG > Swing

Inspired by Algola's scored S/R display (e.g. "S: $66,760 (Skor: 240)").
"""

import copy
import math
from typing import Optional

import numpy as np
import pandas as pd

from core.utils import get_logger

logger = get_logger(__name__)


def score_level(
    df: pd.DataFrame,
    level_price: float,
    source_type: str = "swing",
    tf_name: str = "15m",
    band_atr_mult: float = 0.5,
) -> int:
    """Score a single S/R level (0-500).

    Args:
        df: OHLCV DataFrame for the relevant timeframe
        level_price: The price level to score
        source_type: "htf_ob", "mtf_ob", "ltf_ob", "fvg", "swing"
        tf_name: Timeframe name for weighting
        band_atr_mult: ATR multiplier for touch detection band

    Returns:
        Score 0-500
    """
    if df is None or len(df) < 20 or level_price <= 0:
        return 0

    # Calculate ATR for band width
    high = df["high"].values
    low = df["low"].values
    close = df["close"].values
    tr = np.maximum(high - low, np.maximum(np.abs(high - np.roll(close, 1)), np.abs(low - np.roll(close, 1))))
    tr[0] = high[0] - low[0]
    atr = np.mean(tr[-20:])

    if atr <= 0:
        return 0

    band = atr * band_atr_mult
    upper = level_price + band
    lower = level_price - band

    # 1. Touch count (max 125 points)
    # A "touch" = candle high/low within band of level
    touches = ((high >= lower) & (low <= upper))
    touch_count = int(touches.sum())
    touch_score = min(touch_count * 25, 125)

    # 2. Volume at touches (max 100 points)
    vol_score = 0
    if "volume" in df.columns:
        volumes = df["volume"].values
        avg_vol = np.mean(volumes[-50:]) if len(volumes) >= 50 else np.mean(volumes)
        if avg_vol > 0 and touch_count > 0:
            touch_vol = np.mean(volumes[touches]) if touches.any() else 0
            vol_ratio = touch_vol / avg_vol
            vol_score = min(int(vol_ratio * 50), 100)

    # 3. Recency (max 100 points)
    # Exponential decay: more recent = higher score
    recency_score = 0
    if touch_count > 0:
        touch_indices = np.where(touches)[0]
        most_recent_touch = touch_indices[-1]
        age = len(df) - 1 - most_recent_touch
        # half-life depends on timeframe
        half_life = {"1w": 8, "1d": 12, "4h": 20, "1h": 40, "15m": 60, "5m": 80}.get(tf_name, 40)
        recency_score = int(math.exp(-age / half_life) * 100)

    # 4. Rejection strength (max 100 points)
    # Average wick length relative to candle range at touch points
    rejection_score = 0
    if touch_count > 0:
        touch_mask = touches
        candle_ranges = high[touch_mask] - low[touch_mask]
        # Wick = distance from level to nearest extreme
        if level_price > np.mean(close[touch_mask]):
            # Resistance: wick above
            wicks = high[touch_mask] - np.maximum(df["open"].values[touch_mask], close[touch_mask])
        else:
            # Support: wick below
            wicks = np.minimum(df["open"].values[touch_mask], close[touch_mask]) - low[touch_mask]

        valid = candle_ranges > 0
        if valid.any():
            avg_wick_ratio = np.mean(wicks[valid] / candle_ranges[valid])
            rejection_score = min(int(avg_wick_ratio * 200), 100)

    # 5. Source type (max 75 points)
    source_scores = {
        "htf_ob": 75,
        "mtf_ob": 60,
        "ltf_ob": 50,
        "ob": 55,
        "fvg": 45,
        "swing": 35,
        "breaker": 65,
    }
    source_score = source_scores.get(source_type, 30)

    total = touch_score + vol_score + recency_score + rejection_score + source_score
    return min(total, 500)


def score_levels(
    df_dict: dict[str, pd.DataFrame],
    levels: list[dict],
    current_price: float,
) -> list[dict]:
    """Score a list of S/R levels and sort by score descending.

    Args:
        df_dict: {"4h": df, "1h": df, "15m": df}
        levels: List of dicts with at least {"price": float, "source": str}
        current_price: Current market price

    Returns:
        Same list with "score" field added, sorted by score desc.
    """
    levels = copy.deepcopy(levels)
    scored = []
    for level in levels:
        price = level.get("price", 0)
        source = level.get("source", "swing")
        tf = level.get("tf", "15m")

        # Use matching timeframe df for scoring
        df = df_dict.get(tf, list(df_dict.values())[-1] if df_dict else None)
        if df is None:
            level["score"] = 0
            scored.append(level)
            continue

        # Determine source type for scoring
        source_type = source.lower()
        if "htf" in source_type or "4h" in source_type:
            source_type = "htf_ob"
        elif "mtf" in source_type or "1h" in source_type:
            source_type = "mtf_ob"
        elif "ob" in source_type:
            source_type = "ob"
        elif "fvg" in source_type:
            source_type = "fvg"
        elif "breaker" in source_type:
            source_type = "breaker"
        else:
            source_type = "swing"

        level["score"] = score_level(df, price, source_type, tf)

        # Classify as support or resistance based on price
        if price < current_price:
            level["type"] = "support"
        else:
            level["type"] = "resistance"

        scored.append(level)

    # Sort by score descending
    scored.sort(key=lambda x: x.get("score", 0), reverse=True)
    return scored


def get_top_levels(
    scored_levels: list[dict],
    n_supports: int = 2,
    n_resistances: int = 2,
) -> dict:
    """Get top N supports and resistances from scored levels.

    Returns:
        {"supports": [...], "resistances": [...]}
    """
    supports = [l for l in scored_levels if l.get("type") == "support"]
    resistances = [l for l in scored_levels if l.get("type") == "resistance"]

    return {
        "supports": supports[:n_supports],
        "resistances": resistances[:n_resistances],
    }
