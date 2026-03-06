"""
FTR (Failure to Return) zone detection module.

Detects zones where price created a strong impulse move and then failed to
return to the origin zone. When price eventually comes back to these zones,
they act as strong support/resistance (trend continuation entries).

Pipeline: detect_ftr → check_ftr_mitigation → get_active_ftrs
"""

import pandas as pd
import numpy as np

from core.utils import validate_ohlcv, get_logger

logger = get_logger(__name__)


def detect_ftr(
    df: pd.DataFrame,
    min_impulse_bars: int = 3,
    min_fail_bars: int = 5,
    atr_period: int = 14,
) -> pd.DataFrame:
    """Detect Failure to Return zones.

    Bullish FTR: Strong bearish impulse → base zone (last bullish candle before impulse)
                 → price fails to return to base for min_fail_bars → zone is FTR support.
    Bearish FTR: Strong bullish impulse → base zone (last bearish candle before impulse)
                 → price fails to return to base for min_fail_bars → zone is FTR resistance.

    Adds columns:
        ftr (int): 1=bullish FTR (support), -1=bearish FTR (resistance), 0=none
        ftr_top (float): upper boundary of FTR zone
        ftr_bottom (float): lower boundary of FTR zone
        ftr_strength (float): impulse strength (displacement / ATR)
        ftr_mitigated (bool): whether price has returned and swept through the zone
    """
    validate_ohlcv(df)

    n = len(df)
    if n < min_impulse_bars + min_fail_bars + 5:
        df["ftr"] = 0
        df["ftr_top"] = np.nan
        df["ftr_bottom"] = np.nan
        df["ftr_strength"] = np.nan
        if "ftr_mitigated" not in df.columns:
            df["ftr_mitigated"] = False
        return df

    close = df["close"].values
    open_ = df["open"].values
    high = df["high"].values
    low = df["low"].values

    # ATR for displacement threshold
    tr = np.maximum(
        high - low,
        np.maximum(
            np.abs(high - np.roll(close, 1)),
            np.abs(low - np.roll(close, 1)),
        ),
    )
    tr[0] = high[0] - low[0]
    atr = pd.Series(tr).rolling(atr_period, min_periods=1).mean().values

    ftr = np.zeros(n, dtype=int)
    ftr_top = np.full(n, np.nan)
    ftr_bottom = np.full(n, np.nan)
    ftr_strength = np.full(n, np.nan)

    # Scan for impulse moves
    for i in range(min_impulse_bars + 1, n - min_fail_bars):
        local_atr = atr[i] if atr[i] > 0 else 1e-10

        # --- Check for BEARISH impulse (strong down move) → creates BULLISH FTR ---
        bearish_count = 0
        impulse_move = 0.0
        for j in range(i - min_impulse_bars + 1, i + 1):
            if close[j] < open_[j]:  # bearish candle
                bearish_count += 1
                impulse_move += abs(open_[j] - close[j])

        if bearish_count >= min_impulse_bars:
            # Strong bearish impulse found — check displacement
            disp_ratio = impulse_move / local_atr
            if disp_ratio >= 1.5:
                # Find base zone: last bullish candle before the impulse
                base_idx = None
                for k in range(i - min_impulse_bars, -1, -1):
                    if close[k] > open_[k]:  # bullish candle = base
                        base_idx = k
                        break

                if base_idx is not None:
                    zone_top = max(open_[base_idx], close[base_idx])
                    zone_bottom = min(open_[base_idx], close[base_idx])

                    # Check failure to return: price doesn't touch zone for min_fail_bars
                    failed = True
                    check_end = min(i + min_fail_bars + 2, n)
                    for m in range(i + 2, check_end):
                        if high[m] >= zone_bottom:  # price returned to zone
                            failed = False
                            break

                    if failed and ftr[base_idx] == 0:
                        ftr[base_idx] = 1  # bullish FTR (support)
                        ftr_top[base_idx] = zone_top
                        ftr_bottom[base_idx] = zone_bottom
                        ftr_strength[base_idx] = disp_ratio

        # --- Check for BULLISH impulse (strong up move) → creates BEARISH FTR ---
        bullish_count = 0
        impulse_move = 0.0
        for j in range(i - min_impulse_bars + 1, i + 1):
            if close[j] > open_[j]:  # bullish candle
                bullish_count += 1
                impulse_move += abs(close[j] - open_[j])

        if bullish_count >= min_impulse_bars:
            disp_ratio = impulse_move / local_atr
            if disp_ratio >= 1.5:
                # Find base zone: last bearish candle before the impulse
                base_idx = None
                for k in range(i - min_impulse_bars, -1, -1):
                    if close[k] < open_[k]:  # bearish candle = base
                        base_idx = k
                        break

                if base_idx is not None:
                    zone_top = max(open_[base_idx], close[base_idx])
                    zone_bottom = min(open_[base_idx], close[base_idx])

                    # Check failure to return
                    failed = True
                    check_end = min(i + min_fail_bars + 2, n)
                    for m in range(i + 2, check_end):
                        if low[m] <= zone_top:  # price returned to zone
                            failed = False
                            break

                    if failed and ftr[base_idx] == 0:
                        ftr[base_idx] = -1  # bearish FTR (resistance)
                        ftr_top[base_idx] = zone_top
                        ftr_bottom[base_idx] = zone_bottom
                        ftr_strength[base_idx] = disp_ratio

    df["ftr"] = ftr
    df["ftr_top"] = ftr_top
    df["ftr_bottom"] = ftr_bottom
    df["ftr_strength"] = ftr_strength
    if "ftr_mitigated" not in df.columns:
        df["ftr_mitigated"] = False

    detected = int(np.sum(ftr != 0))
    if detected > 0:
        logger.debug("FTR zones detected: %d (bullish=%d, bearish=%d)",
                      detected, int(np.sum(ftr == 1)), int(np.sum(ftr == -1)))

    return df


def check_ftr_mitigation(df: pd.DataFrame) -> pd.DataFrame:
    """Track which FTR zones have been mitigated (price swept through).

    A bullish FTR is mitigated when price closes below zone_bottom.
    A bearish FTR is mitigated when price closes above zone_top.

    Uses single-pass active-list approach (O(n)) instead of per-zone full scan.
    """
    if "ftr" not in df.columns:
        return df

    n = len(df)
    close = df["close"].values
    ftr_vals = df["ftr"].values
    ftr_top_vals = df["ftr_top"].values
    ftr_bottom_vals = df["ftr_bottom"].values
    mitigated = df["ftr_mitigated"].values.copy()

    active = []  # (idx, direction, top, bottom)

    for i in range(n):
        # Register new FTR zones
        if ftr_vals[i] != 0 and not mitigated[i]:
            active.append((i, int(ftr_vals[i]),
                           float(ftr_top_vals[i]),
                           float(ftr_bottom_vals[i])))

        # Check mitigation for all active zones at current bar
        remaining = []
        for idx, direction, top, bottom in active:
            if direction == 1 and close[i] < bottom:
                mitigated[idx] = True
            elif direction == -1 and close[i] > top:
                mitigated[idx] = True
            else:
                remaining.append((idx, direction, top, bottom))
        active = remaining

    df["ftr_mitigated"] = mitigated
    return df


def get_active_ftrs(df: pd.DataFrame, lookback: int = 150) -> list[dict]:
    """Return list of unmitigated FTR zones within the last lookback candles.

    Returns list of dicts sorted by proximity to current price (closest first):
        {index, direction, top, bottom, strength, age}
    """
    if "ftr" not in df.columns:
        detect_ftr(df)
    if "ftr_mitigated" not in df.columns:
        check_ftr_mitigation(df)

    close_vals = df["close"].values
    current_price = float(close_vals[-1])
    start_idx = max(0, len(df) - lookback)
    active = []

    ftr_vals = df["ftr"].values
    ftr_mit_vals = df["ftr_mitigated"].values
    ftr_top_vals = df["ftr_top"].values
    ftr_bottom_vals = df["ftr_bottom"].values
    ftr_strength_vals = df["ftr_strength"].values
    n = len(df)

    for i in range(start_idx, n):
        if ftr_vals[i] != 0 and not ftr_mit_vals[i]:
            top = float(ftr_top_vals[i])
            bottom = float(ftr_bottom_vals[i])
            mid = (top + bottom) / 2
            age = n - 1 - i
            str_val = ftr_strength_vals[i]
            strength = float(str_val) if not np.isnan(str_val) else 0.0

            active.append({
                "index": i,
                "direction": int(ftr_vals[i]),
                "top": top,
                "bottom": bottom,
                "strength": strength,
                "age": age,
            })

    # Sort by proximity to current price
    active.sort(key=lambda x: abs((x["top"] + x["bottom"]) / 2 - current_price))

    logger.debug("Active FTR zones: %d within lookback=%d", len(active), lookback)
    return active
