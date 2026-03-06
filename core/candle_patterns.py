"""
Shared candle pattern detection module.

Extracted from strategies (pa_fakey.py, pa_pullback_confirmation.py)
to be reusable by the PA Engine and any strategy.
"""

import pandas as pd
import numpy as np

from core.utils import get_logger

logger = get_logger(__name__)


# ── Individual Pattern Detectors ─────────────────────────────────────


def is_bullish_engulfing(df: pd.DataFrame, idx: int = -1) -> bool:
    """Check if candle at idx is a bullish engulfing pattern.

    Bullish engulfing: current bullish candle body completely engulfs
    the previous bearish candle body.
    """
    if len(df) < 2:
        return False
    if idx == 0:
        return False
    row = df.iloc[idx]
    prev = df.iloc[idx - 1]

    o, c = float(row["open"]), float(row["close"])
    po, pc = float(prev["open"]), float(prev["close"])

    if c <= o or pc >= po:
        return False  # current not bullish or previous not bearish

    body_low, body_high = min(o, c), max(o, c)
    prev_body_low, prev_body_high = min(po, pc), max(po, pc)

    return body_low <= prev_body_low and body_high >= prev_body_high


def is_bearish_engulfing(df: pd.DataFrame, idx: int = -1) -> bool:
    """Check if candle at idx is a bearish engulfing pattern."""
    if len(df) < 2:
        return False
    if idx == 0:
        return False
    row = df.iloc[idx]
    prev = df.iloc[idx - 1]

    o, c = float(row["open"]), float(row["close"])
    po, pc = float(prev["open"]), float(prev["close"])

    if c >= o or pc <= po:
        return False  # current not bearish or previous not bullish

    body_low, body_high = min(o, c), max(o, c)
    prev_body_low, prev_body_high = min(po, pc), max(po, pc)

    return body_low <= prev_body_low and body_high >= prev_body_high


def is_bullish_pinbar(df: pd.DataFrame, idx: int = -1) -> bool:
    """Check if candle at idx is a bullish pin bar (hammer).

    Bullish pin: long lower wick (>=45% of range), lower wick > 1.7× body.
    """
    if len(df) < 1:
        return False
    row = df.iloc[idx]
    o, c = float(row["open"]), float(row["close"])
    h, l = float(row["high"]), float(row["low"])
    body = abs(c - o)
    total = max(1e-12, h - l)
    lower_wick = min(o, c) - l

    return (lower_wick / total >= 0.45) and (lower_wick > body * 1.7)


def is_bearish_pinbar(df: pd.DataFrame, idx: int = -1) -> bool:
    """Check if candle at idx is a bearish pin bar (shooting star).

    Bearish pin: long upper wick (>=45% of range), upper wick > 1.7× body.
    """
    if len(df) < 1:
        return False
    row = df.iloc[idx]
    o, c = float(row["open"]), float(row["close"])
    h, l = float(row["high"]), float(row["low"])
    body = abs(c - o)
    total = max(1e-12, h - l)
    upper_wick = h - max(o, c)

    return (upper_wick / total >= 0.45) and (upper_wick > body * 1.7)


def is_inside_bar(df: pd.DataFrame, idx: int = -1) -> bool:
    """Check if candle at idx is an inside bar.

    Inside bar: current bar's high < previous bar's high AND
    current bar's low > previous bar's low.
    """
    if len(df) < 2:
        return False
    if idx == 0:
        return False
    row = df.iloc[idx]
    prev = df.iloc[idx - 1]

    return float(row["high"]) < float(prev["high"]) and float(row["low"]) > float(prev["low"])


# ── Composite Helpers ────────────────────────────────────────────────


def get_reversal_confirmation(
    df: pd.DataFrame,
    direction: int,
    lookback: int = 3,
) -> str | None:
    """Scan last `lookback` candles for a reversal confirmation pattern.

    Args:
        df: OHLCV DataFrame.
        direction: 1 = looking for bullish reversal, -1 = bearish reversal.
        lookback: how many recent candles to check (default 3).

    Returns:
        Pattern name ("engulfing", "pinbar", "inside_bar") or None.
    """
    if df is None or len(df) < 2:
        return None

    end = len(df)
    start = max(1, end - lookback)

    for i in range(end - 1, start - 1, -1):
        if direction == 1:
            if is_bullish_engulfing(df, i):
                return "engulfing"
            if is_bullish_pinbar(df, i):
                return "pinbar"
        else:
            if is_bearish_engulfing(df, i):
                return "engulfing"
            if is_bearish_pinbar(df, i):
                return "pinbar"

    # Inside bar is direction-neutral — broken by the next candle
    for i in range(end - 1, start - 1, -1):
        if is_inside_bar(df, i):
            return "inside_bar"

    return None


def has_displacement(df: pd.DataFrame, direction: int, lookback: int = 5, atr_mult: float = 1.5) -> bool:
    """Check if there's a displacement (strong momentum) candle recently.

    A displacement candle is a candle whose body is >= atr_mult × ATR,
    in the expected direction.
    """
    if df is None or len(df) < lookback + 14:
        return False

    high = df["high"].values
    low = df["low"].values
    close = df["close"].values
    prev_close = np.roll(close, 1)
    prev_close[0] = close[0]
    tr = np.maximum(high - low, np.maximum(np.abs(high - prev_close), np.abs(low - prev_close)))
    atr_vals = pd.Series(tr).rolling(14).mean().values
    open_vals = df["open"].values
    close_vals = df["close"].values
    n = len(df)

    for i in range(lookback):
        idx_in_df = n - lookback + i
        if idx_in_df < 0 or idx_in_df >= n:
            continue
        o, c = float(open_vals[idx_in_df]), float(close_vals[idx_in_df])
        body = abs(c - o)
        atr = float(atr_vals[idx_in_df]) if idx_in_df < len(atr_vals) else 0
        if atr <= 0:
            continue

        if direction == 1 and c > o and body >= atr * atr_mult:
            return True
        if direction == -1 and c < o and body >= atr * atr_mult:
            return True

    return False
