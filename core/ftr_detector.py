"""
FTR (Failure to Return) zone detection module -- Alfa Crypto style.

Pattern:
  1. Strong impulse: 2-3 consecutive same-direction candles (or 1 very large candle)
     with total displacement >= 1.5x ATR
  2. After impulse: 1-2 small opposite-direction candle(s) = "bekleme mumu"
     whose body is small relative to impulse candles (<50% of avg impulse body)
  3. Continuation in original direction confirms FTR

FTR zone = body range of the waiting candle(s).

Bullish FTR (support): bullish impulse -> small bearish waiting -> continuation up
Bearish FTR (resistance): bearish impulse -> small bullish waiting -> continuation down

Pipeline: detect_ftr -> check_ftr_mitigation -> get_active_ftrs
"""

import pandas as pd
import numpy as np

from core.utils import validate_ohlcv, get_logger

logger = get_logger(__name__)


def detect_ftr(
    df: pd.DataFrame,
    atr_period: int = 14,
) -> pd.DataFrame:
    """Detect FTR zones.

    Adds columns:
        ftr (int): 1=bullish FTR (support), -1=bearish FTR (resistance), 0=none
        ftr_top (float): upper boundary of FTR zone (waiting candle body)
        ftr_bottom (float): lower boundary of FTR zone
        ftr_strength (float): impulse strength (displacement / ATR)
        ftr_mitigated (bool): whether price has returned and swept through the zone
    """
    validate_ohlcv(df)

    n = len(df)
    if n < 10:
        df["ftr"] = 0
        df["ftr_top"] = np.nan
        df["ftr_bottom"] = np.nan
        df["ftr_strength"] = np.nan
        df["ftr_wick_high"] = np.nan
        df["ftr_wick_low"] = np.nan
        df["ftr_confirm_bar"] = -1
        df["ftr_wait_candles"] = 0
        if "ftr_mitigated" not in df.columns:
            df["ftr_mitigated"] = False
        return df

    close = df["close"].values
    open_ = df["open"].values
    high = df["high"].values
    low = df["low"].values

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
    ftr_wick_high = np.full(n, np.nan)
    ftr_wick_low = np.full(n, np.nan)
    ftr_confirm_bar = np.full(n, -1, dtype=int)
    ftr_wait_candles = np.zeros(n, dtype=int)

    for i in range(2, n - 2):
        if ftr[i] != 0:
            continue
        local_atr = max(atr[i], 1e-10)

        for imp_len in (3, 2, 1):
            imp_start = i - imp_len
            if imp_start < 0:
                continue
            min_disp = 2.0 if imp_len == 1 else 1.5

            bull_ok = True
            bull_total = 0.0
            for j in range(imp_start, i):
                body = close[j] - open_[j]
                if body <= 0:
                    bull_ok = False
                    break
                bull_total += body

            if bull_ok and bull_total >= local_atr * min_disp and close[i] < open_[i]:
                avg_imp = bull_total / imp_len
                wait_body = open_[i] - close[i]
                if wait_body < avg_imp * 0.5:
                    cont_idx = i + 1
                    zone_top = open_[i]
                    zone_bot = close[i]
                    wait_count = 1

                    if cont_idx < n and close[cont_idx] < open_[cont_idx]:
                        w2 = open_[cont_idx] - close[cont_idx]
                        if w2 < avg_imp * 0.5:
                            zone_top = max(zone_top, open_[cont_idx])
                            zone_bot = min(zone_bot, close[cont_idx])
                            cont_idx = i + 2
                            wait_count = 2

                    if cont_idx < n and close[cont_idx] > open_[cont_idx]:
                        cont_body = close[cont_idx] - open_[cont_idx]
                        # Continuation candle must be meaningfully sized —
                        # a tiny doji body is not a real confirmation.
                        if cont_body < avg_imp * 0.3:
                            break
                        strength = bull_total / local_atr
                        strength += min(cont_body / local_atr, 1.0) * 0.25
                        if wait_count == 1:
                            strength += 0.15
                        if ftr[cont_idx] != 0:
                            continue
                        ftr[cont_idx] = 1
                        ftr_top[cont_idx] = zone_top
                        ftr_bottom[cont_idx] = zone_bot
                        ftr_strength[cont_idx] = strength
                        ftr_confirm_bar[cont_idx] = i  # waiting bar reference
                        ftr_wait_candles[cont_idx] = wait_count
                        if wait_count == 2:
                            ftr_wick_high[cont_idx] = max(high[i], high[i + 1])
                            ftr_wick_low[cont_idx] = min(low[i], low[i + 1])
                        else:
                            ftr_wick_high[cont_idx] = high[i]
                            ftr_wick_low[cont_idx] = low[i]
                        break

            bear_ok = True
            bear_total = 0.0
            for j in range(imp_start, i):
                body = open_[j] - close[j]
                if body <= 0:
                    bear_ok = False
                    break
                bear_total += body

            if bear_ok and bear_total >= local_atr * min_disp and close[i] > open_[i]:
                avg_imp = bear_total / imp_len
                wait_body = close[i] - open_[i]
                if wait_body < avg_imp * 0.5:
                    cont_idx = i + 1
                    zone_top = close[i]
                    zone_bot = open_[i]
                    wait_count = 1

                    if cont_idx < n and close[cont_idx] > open_[cont_idx]:
                        w2 = close[cont_idx] - open_[cont_idx]
                        if w2 < avg_imp * 0.5:
                            zone_top = max(zone_top, close[cont_idx])
                            zone_bot = min(zone_bot, open_[cont_idx])
                            cont_idx = i + 2
                            wait_count = 2

                    if cont_idx < n and close[cont_idx] < open_[cont_idx]:
                        cont_body = open_[cont_idx] - close[cont_idx]
                        # Continuation candle must be meaningfully sized —
                        # a tiny doji body is not a real confirmation.
                        if cont_body < avg_imp * 0.3:
                            break
                        strength = bear_total / local_atr
                        strength += min(cont_body / local_atr, 1.0) * 0.25
                        if wait_count == 1:
                            strength += 0.15
                        if ftr[cont_idx] != 0:
                            continue
                        ftr[cont_idx] = -1
                        ftr_top[cont_idx] = zone_top
                        ftr_bottom[cont_idx] = zone_bot
                        ftr_strength[cont_idx] = strength
                        ftr_confirm_bar[cont_idx] = i  # waiting bar reference
                        ftr_wait_candles[cont_idx] = wait_count
                        if wait_count == 2:
                            ftr_wick_high[cont_idx] = max(high[i], high[i + 1])
                            ftr_wick_low[cont_idx] = min(low[i], low[i + 1])
                        else:
                            ftr_wick_high[cont_idx] = high[i]
                            ftr_wick_low[cont_idx] = low[i]
                        break

    df["ftr"] = ftr
    df["ftr_top"] = ftr_top
    df["ftr_bottom"] = ftr_bottom
    df["ftr_strength"] = ftr_strength
    df["ftr_wick_high"] = ftr_wick_high
    df["ftr_wick_low"] = ftr_wick_low
    df["ftr_confirm_bar"] = ftr_confirm_bar
    df["ftr_wait_candles"] = ftr_wait_candles
    if "ftr_mitigated" not in df.columns:
        df["ftr_mitigated"] = False

    detected = int(np.sum(ftr != 0))
    if detected > 0:
        logger.debug(
            "FTR zones detected: %d (bullish=%d, bearish=%d)",
            detected,
            int(np.sum(ftr == 1)),
            int(np.sum(ftr == -1)),
        )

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
        if ftr_vals[i] != 0 and not mitigated[i]:
            active.append((i, int(ftr_vals[i]), float(ftr_top_vals[i]), float(ftr_bottom_vals[i])))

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
        {index, direction, top, bottom, strength, age, touches}
    """
    if "ftr" not in df.columns:
        detect_ftr(df)
    if "ftr_mitigated" not in df.columns:
        check_ftr_mitigation(df)

    close_vals = df["close"].values
    high_vals = df["high"].values
    low_vals = df["low"].values
    current_price = float(close_vals[-1])
    start_idx = max(0, len(df) - lookback)
    active = []

    ftr_vals = df["ftr"].values
    ftr_mit_vals = df["ftr_mitigated"].values
    ftr_top_vals = df["ftr_top"].values
    ftr_bottom_vals = df["ftr_bottom"].values
    ftr_strength_vals = df["ftr_strength"].values
    ftr_wh = df["ftr_wick_high"].values if "ftr_wick_high" in df.columns else np.full(len(df), np.nan)
    ftr_wl = df["ftr_wick_low"].values if "ftr_wick_low" in df.columns else np.full(len(df), np.nan)
    ftr_confirm = df["ftr_confirm_bar"].values if "ftr_confirm_bar" in df.columns else np.full(len(df), -1)
    ftr_wait = df["ftr_wait_candles"].values if "ftr_wait_candles" in df.columns else np.zeros(len(df), dtype=int)
    n = len(df)

    for i in range(start_idx, n):
        if ftr_vals[i] != 0 and not ftr_mit_vals[i]:
            top = float(ftr_top_vals[i])
            bottom = float(ftr_bottom_vals[i])
            str_val = ftr_strength_vals[i]
            strength = float(str_val) if not np.isnan(str_val) else 0.0
            wh = float(ftr_wh[i]) if not np.isnan(ftr_wh[i]) else top
            wl = float(ftr_wl[i]) if not np.isnan(ftr_wl[i]) else bottom
            confirm_bar = int(ftr_confirm[i]) if not np.isnan(ftr_confirm[i]) else -1
            wait_candles = int(ftr_wait[i]) if not np.isnan(ftr_wait[i]) else 0

            touches = 0
            j = i + 1  # FTR labeled at confirmation bar; touches start after it
            while j < n:
                bar_h = high_vals[j]
                bar_l = low_vals[j]
                if bar_l <= top and bar_h >= bottom:
                    touches += 1
                    while j + 1 < n and low_vals[j + 1] <= top and high_vals[j + 1] >= bottom:
                        j += 1
                j += 1

            if touches >= 3:
                continue

            active.append({
                "index": i,
                "direction": int(ftr_vals[i]),
                "top": top,
                "bottom": bottom,
                "strength": strength,
                "wick_high": wh,
                "wick_low": wl,
                "confirm_bar": confirm_bar,
                "wait_candles": wait_candles,
                "touches": touches,
                "age": n - 1 - i,
            })

    active.sort(key=lambda x: abs((x["top"] + x["bottom"]) / 2 - current_price))

    logger.debug("Active FTR zones: %d within lookback=%d", len(active), lookback)
    return active
