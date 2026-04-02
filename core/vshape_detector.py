"""
V-Shape Detector — sert reversal + acik gap tespiti.

Transkriptten:
  - "V-shape = market cok guclu tepki verdi, bu bolgeyi korumak istiyorlar"
  - "V-shape kendini high almadan test etmesin"
  - "Yukarisi acik kaldi. Alamam long."
  - "Acik V-shape var — hic acele etmem gerektirecek bir sey yok"

Core module: tum concept matcher'lar kullanabilir.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from core.utils import get_logger

logger = get_logger(__name__)


def detect_vshapes(
    df: pd.DataFrame,
    atr: float,
    min_move_ratio: float = 2.0,
    min_recovery_ratio: float = 0.6,
    pivot_bars: int = 3,
    lookback_bars: int = 5,
) -> list[dict]:
    """Detect V-Shape reversals in a DataFrame.

    Bullish V (dip): swing low + left drop >= min_move_ratio * ATR
                     + right rise >= left drop * min_recovery_ratio
    Bearish V (top): swing high + left rise >= min_move_ratio * ATR
                     + right drop >= left rise * min_recovery_ratio

    Args:
        df: OHLCV DataFrame with DatetimeIndex.
        atr: ATR value for the timeframe.
        min_move_ratio: Minimum move size as ATR multiple.
        min_recovery_ratio: Right side must recover at least this fraction of left.
        pivot_bars: Bars left/right for pivot detection (shorter than swing = more aggressive).
        lookback_bars: How many bars left/right to measure the V arms.

    Returns:
        List of dicts: {index, direction, tip_price, left_price, right_price,
                        gap_size, is_open, self_tested, timestamp}
    """
    if atr <= 0 or len(df) < pivot_bars * 2 + 1:
        return []

    high = df["high"].values
    low = df["low"].values
    n = len(df)
    vshapes: list[dict] = []

    for i in range(pivot_bars, n - pivot_bars):
        # ── Bullish V-Shape (dip) ──
        if _is_pivot_low(low, i, pivot_bars):
            tip = low[i]
            left_start = max(0, i - lookback_bars)
            left_high = float(np.max(high[left_start:i]))
            drop = left_high - tip

            right_end = min(n, i + lookback_bars + 1)
            right_high = float(np.max(high[i + 1:right_end]))
            rise = right_high - tip

            if drop >= min_move_ratio * atr and rise >= drop * min_recovery_ratio:
                vshapes.append({
                    "index": i,
                    "direction": 1,
                    "tip_price": float(tip),
                    "left_price": float(left_high),
                    "right_price": float(right_high),
                    "gap_size": float(rise),
                    "is_open": True,
                    "self_tested": False,
                    "timestamp": df.index[i] if hasattr(df.index, '__getitem__') else None,
                })

        # ── Bearish V-Shape (top) ──
        if _is_pivot_high(high, i, pivot_bars):
            tip = high[i]
            left_start = max(0, i - lookback_bars)
            left_low = float(np.min(low[left_start:i]))
            rise_h = tip - left_low

            right_end = min(n, i + lookback_bars + 1)
            right_low = float(np.min(low[i + 1:right_end]))
            drop_h = tip - right_low

            if rise_h >= min_move_ratio * atr and drop_h >= rise_h * min_recovery_ratio:
                vshapes.append({
                    "index": i,
                    "direction": -1,
                    "tip_price": float(tip),
                    "left_price": float(left_low),
                    "right_price": float(right_low),
                    "gap_size": float(drop_h),
                    "is_open": True,
                    "self_tested": False,
                    "timestamp": df.index[i] if hasattr(df.index, '__getitem__') else None,
                })

    logger.debug("V-Shapes detected: %d bullish, %d bearish",
                 sum(1 for v in vshapes if v["direction"] == 1),
                 sum(1 for v in vshapes if v["direction"] == -1))
    return vshapes


def update_vshape_states(
    vshapes: list[dict],
    df: pd.DataFrame,
    self_test_threshold: float = 0.30,
) -> list[dict]:
    """Update V-Shape states based on subsequent price action.

    - is_open -> False: price reached V tip (gap filled)
    - self_tested -> True: price retraced into V gap zone without
      taking the high/low first (setup invalidated)

    Args:
        vshapes: List from detect_vshapes().
        df: Current DataFrame (should extend beyond detection point).
        self_test_threshold: Fraction of gap_size that counts as self-test.
    """
    if not vshapes or len(df) == 0:
        return vshapes

    high = df["high"].values
    low = df["low"].values
    n = len(df)

    for v in vshapes:
        idx = v["index"]
        if idx >= n - 1:
            continue

        # Check bars AFTER the V-shape
        for j in range(idx + 1, n):
            if v["direction"] == 1:  # Bullish V
                # Filled: price dropped back to tip
                if low[j] <= v["tip_price"]:
                    v["is_open"] = False
                    break
                # Self-tested: price approached tip without taking the right high
                threshold = v["tip_price"] + v["gap_size"] * self_test_threshold
                if low[j] <= threshold and high[j] < v["right_price"]:
                    v["self_tested"] = True
            else:  # Bearish V
                # Filled: price rose back to tip
                if high[j] >= v["tip_price"]:
                    v["is_open"] = False
                    break
                # Self-tested: price approached tip without taking the right low
                threshold = v["tip_price"] - v["gap_size"] * self_test_threshold
                if high[j] >= threshold and low[j] > v["right_price"]:
                    v["self_tested"] = True

    return vshapes


def get_blocking_vshapes(vshapes: list[dict], price: float) -> dict:
    """Check if any open V-Shape blocks a particular direction.

    Transcript: "Yukarisi acik kaldi. Alamam long."

    Rules:
      - Open bearish V above price -> blocks LONG
      - Open bullish V below price -> blocks SHORT

    Returns:
        {
            'blocks_long': bool,
            'blocks_short': bool,
            'blocking_vshapes': list[dict],
        }
    """
    blocks_long = False
    blocks_short = False
    blocking = []

    for v in vshapes:
        if not v["is_open"] or v["self_tested"]:
            continue

        if v["direction"] == -1 and v["tip_price"] > price:
            # Bearish V above -> long blocked
            blocks_long = True
            blocking.append(v)
        elif v["direction"] == 1 and v["tip_price"] < price:
            # Bullish V below -> short blocked
            blocks_short = True
            blocking.append(v)

    return {
        "blocks_long": blocks_long,
        "blocks_short": blocks_short,
        "blocking_vshapes": blocking,
    }


def get_active_vshapes(vshapes: list[dict], price: float) -> dict:
    """Split open V-Shapes into above/below current price.

    Returns: {'above': [...], 'below': [...]}
    """
    above = [v for v in vshapes if v["is_open"] and v["tip_price"] > price]
    below = [v for v in vshapes if v["is_open"] and v["tip_price"] < price]
    return {"above": above, "below": below}


# ── Internal helpers ──────────────────────────────────────────────


def _is_pivot_low(low: np.ndarray, idx: int, n: int) -> bool:
    """Check if idx is a pivot low (N bars left & right are higher)."""
    val = low[idx]
    for i in range(idx - n, idx):
        if low[i] <= val:
            return False
    for i in range(idx + 1, idx + n + 1):
        if low[i] <= val:
            return False
    return True


def _is_pivot_high(high: np.ndarray, idx: int, n: int) -> bool:
    """Check if idx is a pivot high (N bars left & right are lower)."""
    val = high[idx]
    for i in range(idx - n, idx):
        if high[i] >= val:
            return False
    for i in range(idx + 1, idx + n + 1):
        if high[i] >= val:
            return False
    return True
