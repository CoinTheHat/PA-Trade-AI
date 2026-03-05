"""
Structure Patterns Module - Quasimodo (QML) and other advanced PA patterns.
"""
import pandas as pd
import numpy as np

from core.utils import validate_ohlcv, get_logger

logger = get_logger(__name__)


def detect_qml(df: pd.DataFrame, zigzag_len: int = 13) -> pd.DataFrame:
    """Detect Quasimodo (QML) Pattern based on ZigZag Pivots.

    Bearish QML (L -> H -> HL -> HH -> LL -> LH -> entry SHORT at LH):
    - Prior uptrend: h2 < h1 (H < HH, higher highs)
    - Structure break: l0 < l1 (LL < HL, broke swing low)
    - Lower-high retest: h0 < h1 (LH < HH)
    - Entry zone: h0 (LH), Head: h1 (HH), MSB: l0 (LL)
    - Detected when t == -1 (after LH pivot confirmed)

    Bullish QML (H -> L -> H -> LL -> HH -> HL -> entry LONG at HL):
    - Prior downtrend: l2 > l1 (L > LL, lower lows)
    - Structure break: h0 > h1 (HH > H, broke swing high)
    - Higher-low retest: l0 > l1 (HL > LL)
    - Entry zone: l0 (HL), Head: l1 (LL), MSB: h0 (HH)
    - Detected when t == 1 (after HL pivot confirmed)
    """
    validate_ohlcv(df)
    n = len(df)

    df["qml_bullish"] = False
    df["qml_bearish"] = False
    df["qml_level"] = np.nan
    df["qml_head"] = np.nan
    df["qml_msb"] = np.nan
    df["qml_left_shoulder"] = np.nan

    if n < zigzag_len * 2:
        return df

    high = df['high'].values
    low = df['low'].values
    close = df['close'].values

    # Determine highest/lowest for zigzag threshold
    to_up = np.zeros(n, dtype=bool)
    to_down = np.zeros(n, dtype=bool)

    for i in range(zigzag_len, n):
        # Pine ta.highest(len) includes the current bar
        hh = np.max(high[i - zigzag_len + 1 : i + 1])
        ll = np.min(low[i - zigzag_len + 1 : i + 1])
        to_up[i] = (high[i] >= hh)
        to_down[i] = (low[i] <= ll)

    trend = np.ones(n, dtype=int)
    
    qml_bullish = np.zeros(n, dtype=bool)
    qml_bearish = np.zeros(n, dtype=bool)
    qml_level = np.full(n, np.nan)
    qml_head = np.full(n, np.nan)
    qml_msb = np.full(n, np.nan)
    qml_left_shoulder = np.full(n, np.nan)

    last_h_val, last_h_idx = np.nan, -1
    last_l_val, last_l_idx = np.nan, -1

    h_arr = []
    l_arr = []

    for i in range(1, n):
        prev_trend = trend[i-1]
        t = prev_trend
        if prev_trend == 1 and to_down[i]:
            t = -1
        elif prev_trend == -1 and to_up[i]:
            t = 1
        trend[i] = t

        # Track absolute highest/lowest during the current trend leg
        if t == 1:
            if np.isnan(last_h_val) or high[i] >= last_h_val:
                last_h_val = high[i]
                last_h_idx = i
        else:
            if np.isnan(last_l_val) or low[i] <= last_l_val:
                last_l_val = low[i]
                last_l_idx = i

        # Trend changed -> Record the prior leg's extreme pivot
        if t != prev_trend:
            if t == 1:
                # We just switched to UP, meaning the DOWN leg ended
                l_arr.append((last_l_val, last_l_idx))
                if len(l_arr) > 5:
                    l_arr.pop(0)
                # Restart HIGH tracking for new UP leg
                last_h_val = high[i]
                last_h_idx = i
            else:
                # We just switched to DOWN, meaning the UP leg ended
                h_arr.append((last_h_val, last_h_idx))
                if len(h_arr) > 5:
                    h_arr.pop(0)
                # Restart LOW tracking for new DOWN leg
                last_l_val = low[i]
                last_l_idx = i

        # Evaluate QML geometric conditions
        if len(h_arr) >= 3 and len(l_arr) >= 3:
            h0, h0i = h_arr[-1]
            h1, h1i = h_arr[-2]
            h2, h2i = h_arr[-3]

            l0, l0i = l_arr[-1]
            l1, l1i = l_arr[-2]
            l2, l2i = l_arr[-3]

            if t == -1:
                # Bearish QML: LH just confirmed (switched to down)
                # h0=LH, h1=HH(head), h2=H; l0=LL(MSB), l1=HL
                be_cond = (h2 < h1) and (l0 < l1) and (h0 < h1) and (h0 < h2) and (close[i] < h1)
                if be_cond:
                    qml_bearish[i] = True
                    qml_level[i] = h0   # LH — right shoulder
                    qml_head[i] = h1    # HH — head
                    qml_msb[i] = l0     # LL — structure break
                    qml_left_shoulder[i] = h2  # H — left shoulder

            elif t == 1:
                # Bullish QML: HL just confirmed (switched to up)
                # l0=HL, l1=LL(head), l2=L; h0=HH(MSB), h1=H
                bu_cond = (l2 > l1) and (h0 > h1) and (l0 > l1) and (l0 > l2) and (close[i] > l1)
                if bu_cond:
                    qml_bullish[i] = True
                    qml_level[i] = l0   # HL — right shoulder
                    qml_head[i] = l1    # LL — head
                    qml_msb[i] = h0     # HH — structure break
                    qml_left_shoulder[i] = l2  # L — left shoulder

    df["qml_bullish"] = pd.Series(qml_bullish, index=df.index)
    df["qml_bearish"] = pd.Series(qml_bearish, index=df.index)
    df["qml_level"] = pd.Series(qml_level, index=df.index)
    df["qml_head"] = pd.Series(qml_head, index=df.index)
    df["qml_msb"] = pd.Series(qml_msb, index=df.index)
    df["qml_left_shoulder"] = pd.Series(qml_left_shoulder, index=df.index)

    logger.debug(
        "QML Patterns detected: %d bullish, %d bearish",
        qml_bullish.sum(),
        qml_bearish.sum(),
    )
    return df


def get_active_qml(df: pd.DataFrame, lookback: int = 150) -> list[dict]:
    """Return an active QML zone if one is presently valid within the lookback."""
    if "qml_bullish" not in df.columns:
        detect_qml(df)

    start_idx = max(0, len(df) - lookback)
    active = []

    for i in range(start_idx, len(df)):
        if df["qml_bullish"].iloc[i]:
            # Bullish QML is invalid if price drops below the Head
            head = df["qml_head"].iloc[i]
            invalidated = False
            for j in range(i + 1, len(df)):
                if df["low"].iloc[j] < head:
                    invalidated = True
                    break
            if not invalidated:
                active.append({
                    "index": i,
                    "direction": 1,
                    "level": float(df["qml_level"].iloc[i]),
                    "head": float(head),
                    "msb": float(df["qml_msb"].iloc[i]),
                    "left_shoulder": float(df["qml_left_shoulder"].iloc[i]),
                    "age": len(df) - 1 - i
                })

        elif df["qml_bearish"].iloc[i]:
            # Bearish QML is invalid if price rises above the Head
            head = df["qml_head"].iloc[i]
            invalidated = False
            for j in range(i + 1, len(df)):
                if df["high"].iloc[j] > head:
                    invalidated = True
                    break
            if not invalidated:
                active.append({
                    "index": i,
                    "direction": -1,
                    "level": float(df["qml_level"].iloc[i]),
                    "head": float(head),
                    "msb": float(df["qml_msb"].iloc[i]),
                    "left_shoulder": float(df["qml_left_shoulder"].iloc[i]),
                    "age": len(df) - 1 - i
                })

    # Return the most recent valid pattern
    if active:
        # Sort by age (lowest first/most recent)
        active.sort(key=lambda x: x["age"])
        return active
    return []
