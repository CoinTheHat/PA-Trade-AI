"""
FTR (Failure to Return) zone detection module.

Detects zones where price created a strong impulse move and then failed to
return to the origin zone. When price eventually comes back to these zones,
they act as strong support/resistance (trend continuation entries).

Enhanced with:
  - Quality filters (FTR candle body size, imbalance candle strength)
  - FTB (First Time Back) tracking
  - Wick extreme for precise SL placement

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
    """Detect Failure to Return zones with quality filters.

    Bullish FTR: Strong bearish impulse → base zone (last bullish candle before impulse)
                 → price fails to return to base for min_fail_bars → zone is FTR support.
    Bearish FTR: Strong bullish impulse → base zone (last bearish candle before impulse)
                 → price fails to return to base for min_fail_bars → zone is FTR resistance.

    Quality filters:
      - FTR candle body must be small (< 0.5x surrounding candle avg body)
      - Surrounding impulse candles must have large bodies (>= 0.8x ATR)

    Adds columns:
        ftr (int): 1=bullish FTR (support), -1=bearish FTR (resistance), 0=none
        ftr_top (float): upper boundary of FTR zone
        ftr_bottom (float): lower boundary of FTR zone
        ftr_strength (float): impulse strength (displacement / ATR)
        ftr_mitigated (bool): whether price has returned and swept through the zone
        ftr_wick_extreme (float): wick extreme of FTR candle (for SL)
    """
    validate_ohlcv(df)

    n = len(df)
    if n < min_impulse_bars + min_fail_bars + 5:
        df["ftr"] = 0
        df["ftr_top"] = np.nan
        df["ftr_bottom"] = np.nan
        df["ftr_strength"] = np.nan
        df["ftr_wick_extreme"] = np.nan
        if "ftr_mitigated" not in df.columns:
            df["ftr_mitigated"] = False
        if "ftr_ftb_touched" not in df.columns:
            df["ftr_ftb_touched"] = False
        if "ftr_ftb_bar" not in df.columns:
            df["ftr_ftb_bar"] = -1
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

    # Body sizes for quality filter
    body = np.abs(close - open_)

    ftr = np.zeros(n, dtype=int)
    ftr_top = np.full(n, np.nan)
    ftr_bottom = np.full(n, np.nan)
    ftr_strength = np.full(n, np.nan)
    ftr_wick_extreme = np.full(n, np.nan)

    # Scan for impulse moves
    for i in range(min_impulse_bars + 1, n - min_fail_bars):
        local_atr = atr[i] if atr[i] > 0 else 1e-10

        # --- Check for BEARISH impulse (strong down move) → creates BULLISH FTR ---
        bearish_count = 0
        impulse_move = 0.0
        impulse_body_sum = 0.0
        for j in range(i - min_impulse_bars + 1, i + 1):
            if close[j] < open_[j]:  # bearish candle
                bearish_count += 1
                impulse_move += abs(open_[j] - close[j])
            impulse_body_sum += body[j]

        if bearish_count >= min_impulse_bars:
            disp_ratio = impulse_move / local_atr
            if disp_ratio >= 1.5:
                base_idx = None
                for k in range(i - min_impulse_bars, -1, -1):
                    if close[k] > open_[k]:  # bullish candle = base
                        base_idx = k
                        break

                if base_idx is not None:
                    zone_top = max(open_[base_idx], close[base_idx])
                    zone_bottom = min(open_[base_idx], close[base_idx])

                    # Quality filter: FTR candle body should be small
                    base_body = body[base_idx]
                    avg_impulse_body = impulse_body_sum / min_impulse_bars if min_impulse_bars > 0 else 1
                    quality_ok = True
                    if avg_impulse_body > 0 and base_body > avg_impulse_body * 0.5:
                        quality_ok = False
                    # Impulse candles should be strong
                    if avg_impulse_body < local_atr * 0.8:
                        quality_ok = False

                    if not quality_ok:
                        continue

                    # Check failure to return
                    failed = True
                    check_end = min(i + min_fail_bars + 1, n)
                    for m in range(i + 1, check_end):
                        if high[m] >= zone_bottom:
                            failed = False
                            break

                    if failed and ftr[base_idx] == 0:
                        ftr[base_idx] = 1  # bullish FTR (support)
                        ftr_top[base_idx] = zone_top
                        ftr_bottom[base_idx] = zone_bottom
                        ftr_strength[base_idx] = disp_ratio
                        # Wick extreme: lowest point of FTR candle (SL below this)
                        ftr_wick_extreme[base_idx] = low[base_idx]

        # --- Check for BULLISH impulse (strong up move) → creates BEARISH FTR ---
        bullish_count = 0
        impulse_move = 0.0
        impulse_body_sum = 0.0
        for j in range(i - min_impulse_bars + 1, i + 1):
            if close[j] > open_[j]:  # bullish candle
                bullish_count += 1
                impulse_move += abs(close[j] - open_[j])
            impulse_body_sum += body[j]

        if bullish_count >= min_impulse_bars:
            disp_ratio = impulse_move / local_atr
            if disp_ratio >= 1.5:
                base_idx = None
                for k in range(i - min_impulse_bars, -1, -1):
                    if close[k] < open_[k]:  # bearish candle = base
                        base_idx = k
                        break

                if base_idx is not None:
                    zone_top = max(open_[base_idx], close[base_idx])
                    zone_bottom = min(open_[base_idx], close[base_idx])

                    # Quality filter
                    base_body = body[base_idx]
                    avg_impulse_body = impulse_body_sum / min_impulse_bars if min_impulse_bars > 0 else 1
                    quality_ok = True
                    if avg_impulse_body > 0 and base_body > avg_impulse_body * 0.5:
                        quality_ok = False
                    if avg_impulse_body < local_atr * 0.8:
                        quality_ok = False

                    if not quality_ok:
                        continue

                    # Check failure to return
                    failed = True
                    check_end = min(i + min_fail_bars + 1, n)
                    for m in range(i + 1, check_end):
                        if low[m] <= zone_top:
                            failed = False
                            break

                    if failed and ftr[base_idx] == 0:
                        ftr[base_idx] = -1  # bearish FTR (resistance)
                        ftr_top[base_idx] = zone_top
                        ftr_bottom[base_idx] = zone_bottom
                        ftr_strength[base_idx] = disp_ratio
                        # Wick extreme: highest point of FTR candle (SL above this)
                        ftr_wick_extreme[base_idx] = high[base_idx]

    df["ftr"] = ftr
    df["ftr_top"] = ftr_top
    df["ftr_bottom"] = ftr_bottom
    df["ftr_strength"] = ftr_strength
    df["ftr_wick_extreme"] = ftr_wick_extreme
    if "ftr_mitigated" not in df.columns:
        df["ftr_mitigated"] = False
    if "ftr_ftb_touched" not in df.columns:
        df["ftr_ftb_touched"] = False
    if "ftr_ftb_bar" not in df.columns:
        df["ftr_ftb_bar"] = -1

    detected = int(np.sum(ftr != 0))
    if detected > 0:
        logger.debug("FTR zones detected: %d (bullish=%d, bearish=%d)",
                      detected, int(np.sum(ftr == 1)), int(np.sum(ftr == -1)))

    return df


def check_ftr_mitigation(df: pd.DataFrame) -> pd.DataFrame:
    """Track FTR mitigation and FTB (First Time Back).

    Mitigation: price swept through the zone completely.
      - Bullish FTR mitigated when price closes below zone_bottom.
      - Bearish FTR mitigated when price closes above zone_top.

    FTB: price touches the zone for the first time after formation.
      - Bullish FTR FTB when price enters zone from above.
      - Bearish FTR FTB when price enters zone from below.

    Uses single-pass active-list approach (O(n)).
    """
    if "ftr" not in df.columns:
        return df

    n = len(df)
    close = df["close"].values
    high = df["high"].values
    low = df["low"].values
    ftr_vals = df["ftr"].values
    ftr_top_vals = df["ftr_top"].values
    ftr_bottom_vals = df["ftr_bottom"].values
    mitigated = df["ftr_mitigated"].values.copy()
    ftb_touched = df["ftr_ftb_touched"].values.copy() if "ftr_ftb_touched" in df.columns else np.zeros(n, dtype=bool)
    ftb_bar = df["ftr_ftb_bar"].values.copy() if "ftr_ftb_bar" in df.columns else np.full(n, -1, dtype=int)

    active = []  # (idx, direction, top, bottom, ftb_done)

    for i in range(n):
        # Register new FTR zones
        if ftr_vals[i] != 0 and not mitigated[i]:
            active.append([i, int(ftr_vals[i]),
                           float(ftr_top_vals[i]),
                           float(ftr_bottom_vals[i]),
                           bool(ftb_touched[i])])

        # Check mitigation and FTB for all active zones
        remaining = []
        for entry in active:
            idx, direction, top, bottom, ftb_done = entry

            if direction == 1:
                # Bullish FTR: mitigated if close below bottom
                if close[i] < bottom:
                    mitigated[idx] = True
                    continue
                # FTB: price touches zone (low enters zone)
                if not ftb_done and i > idx and low[i] <= top:
                    ftb_touched[idx] = True
                    ftb_bar[idx] = i
                    entry[4] = True
            else:
                # Bearish FTR: mitigated if close above top
                if close[i] > top:
                    mitigated[idx] = True
                    continue
                # FTB: price touches zone (high enters zone)
                if not ftb_done and i > idx and high[i] >= bottom:
                    ftb_touched[idx] = True
                    ftb_bar[idx] = i
                    entry[4] = True

            remaining.append(entry)
        active = remaining

    df["ftr_mitigated"] = mitigated
    df["ftr_ftb_touched"] = ftb_touched
    df["ftr_ftb_bar"] = ftb_bar
    return df


def get_active_ftrs(df: pd.DataFrame, lookback: int = 150) -> list[dict]:
    """Return list of unmitigated FTR zones within the last lookback candles.

    Returns list of dicts sorted by proximity to current price (closest first):
        {index, direction, top, bottom, strength, age,
         ftb_touched, ftb_bar, wick_extreme}
    """
    if "ftr" not in df.columns:
        detect_ftr(df)
    if "ftr_mitigated" not in df.columns or "ftr_ftb_touched" not in df.columns:
        check_ftr_mitigation(df)

    current_price = float(df["close"].iloc[-1])
    start_idx = max(0, len(df) - lookback)
    active = []

    for i in range(start_idx, len(df)):
        if df["ftr"].iloc[i] != 0 and not df["ftr_mitigated"].iloc[i]:
            top = float(df["ftr_top"].iloc[i])
            bottom = float(df["ftr_bottom"].iloc[i])
            age = len(df) - 1 - i
            strength = float(df["ftr_strength"].iloc[i]) if not np.isnan(df["ftr_strength"].iloc[i]) else 0.0

            wick_val = df["ftr_wick_extreme"].iloc[i] if "ftr_wick_extreme" in df.columns else np.nan
            wick_extreme = float(wick_val) if not np.isnan(wick_val) else (bottom if df["ftr"].iloc[i] == 1 else top)

            ftb = bool(df["ftr_ftb_touched"].iloc[i]) if "ftr_ftb_touched" in df.columns else False
            ftb_b = int(df["ftr_ftb_bar"].iloc[i]) if "ftr_ftb_bar" in df.columns else -1

            active.append({
                "index": i,
                "direction": int(df["ftr"].iloc[i]),
                "top": top,
                "bottom": bottom,
                "strength": strength,
                "age": age,
                "ftb_touched": ftb,
                "ftb_bar": ftb_b if ftb_b >= 0 else None,
                "wick_extreme": wick_extreme,
            })

    # Sort by proximity to current price
    active.sort(key=lambda x: abs((x["top"] + x["bottom"]) / 2 - current_price))

    logger.debug("Active FTR zones: %d within lookback=%d", len(active), lookback)
    return active
