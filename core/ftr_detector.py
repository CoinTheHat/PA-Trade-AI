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
        if "ftr_mitigated" not in df.columns:
            df["ftr_mitigated"] = False
        return df

    close = df["close"].values
    open_ = df["open"].values
    high = df["high"].values
    low = df["low"].values

    # ATR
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

    for i in range(2, n - 2):
        if ftr[i] != 0:
            continue
        local_atr = max(atr[i], 1e-10)

        # Try impulse lengths: 3, 2, or 1
        for imp_len in (3, 2, 1):
            imp_start = i - imp_len
            if imp_start < 0:
                continue
            min_disp = 2.0 if imp_len == 1 else 1.5

            # --- BULLISH FTR: bullish impulse → small bearish waiting ---
            bull_ok = True
            bull_total = 0.0
            for j in range(imp_start, i):
                b = close[j] - open_[j]
                if b <= 0:
                    bull_ok = False
                    break
                bull_total += b

            if bull_ok and bull_total >= local_atr * min_disp:
                avg_imp = bull_total / imp_len
                # Waiting candle at [i]: bearish and small body
                if close[i] < open_[i]:
                    wait_body = open_[i] - close[i]
                    if wait_body < avg_imp * 0.5:
                        # Check for optional 2nd waiting candle or continuation
                        cont_idx = i + 1
                        zone_top = open_[i]
                        zone_bot = close[i]

                        if cont_idx < n and close[cont_idx] < open_[cont_idx]:
                            w2 = open_[cont_idx] - close[cont_idx]
                            if w2 < avg_imp * 0.5:
                                # 2nd waiting candle, expand zone
                                zone_top = max(zone_top, open_[cont_idx])
                                zone_bot = min(zone_bot, close[cont_idx])
                                cont_idx = i + 2

                        # Continuation: next candle must be bullish
                        if cont_idx < n and close[cont_idx] > open_[cont_idx]:
                            ftr[i] = 1
                            ftr_top[i] = zone_top
                            ftr_bottom[i] = zone_bot
                            ftr_strength[i] = bull_total / local_atr
                            # Wick = full candle range of waiting candle(s)
                            if cont_idx == i + 2:  # 2 waiting candles
                                ftr_wick_high[i] = max(high[i], high[i + 1])
                                ftr_wick_low[i] = min(low[i], low[i + 1])
                            else:
                                ftr_wick_high[i] = high[i]
                                ftr_wick_low[i] = low[i]
                            break

            # --- BEARISH FTR: bearish impulse → small bullish waiting ---
            bear_ok = True
            bear_total = 0.0
            for j in range(imp_start, i):
                b = open_[j] - close[j]
                if b <= 0:
                    bear_ok = False
                    break
                bear_total += b

            if bear_ok and bear_total >= local_atr * min_disp:
                avg_imp = bear_total / imp_len
                # Waiting candle at [i]: bullish and small body
                if close[i] > open_[i]:
                    wait_body = close[i] - open_[i]
                    if wait_body < avg_imp * 0.5:
                        cont_idx = i + 1
                        zone_top = close[i]
                        zone_bot = open_[i]

                        if cont_idx < n and close[cont_idx] > open_[cont_idx]:
                            w2 = close[cont_idx] - open_[cont_idx]
                            if w2 < avg_imp * 0.5:
                                zone_top = max(zone_top, close[cont_idx])
                                zone_bot = min(zone_bot, open_[cont_idx])
                                cont_idx = i + 2

                        # Continuation: next candle must be bearish
                        if cont_idx < n and close[cont_idx] < open_[cont_idx]:
                            ftr[i] = -1
                            ftr_top[i] = zone_top
                            ftr_bottom[i] = zone_bot
                            ftr_strength[i] = bear_total / local_atr
                            if cont_idx == i + 2:
                                ftr_wick_high[i] = max(high[i], high[i + 1])
                                ftr_wick_low[i] = min(low[i], low[i + 1])
                            else:
                                ftr_wick_high[i] = high[i]
                                ftr_wick_low[i] = low[i]
                            break

    df["ftr"] = ftr
    df["ftr_top"] = ftr_top
    df["ftr_bottom"] = ftr_bottom
    df["ftr_strength"] = ftr_strength
    df["ftr_wick_high"] = ftr_wick_high
    df["ftr_wick_low"] = ftr_wick_low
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
    ftr_wh = df["ftr_wick_high"].values if "ftr_wick_high" in df.columns else np.full(len(df), np.nan)
    ftr_wl = df["ftr_wick_low"].values if "ftr_wick_low" in df.columns else np.full(len(df), np.nan)
    n = len(df)

    for i in range(start_idx, n):
        if ftr_vals[i] != 0 and not ftr_mit_vals[i]:
            top = float(ftr_top_vals[i])
            bottom = float(ftr_bottom_vals[i])
            str_val = ftr_strength_vals[i]
            strength = float(str_val) if not np.isnan(str_val) else 0.0
            wh = float(ftr_wh[i]) if not np.isnan(ftr_wh[i]) else top
            wl = float(ftr_wl[i]) if not np.isnan(ftr_wl[i]) else bottom

            active.append({
                "index": i,
                "direction": int(ftr_vals[i]),
                "top": top,
                "bottom": bottom,
                "strength": strength,
                "wick_high": wh,
                "wick_low": wl,
                "age": n - 1 - i,
            })

    # Sort by proximity to current price
    active.sort(key=lambda x: abs((x["top"] + x["bottom"]) / 2 - current_price))

    logger.debug("Active FTR zones: %d within lookback=%d", len(active), lookback)
    return active
