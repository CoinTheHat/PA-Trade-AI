"""
Market Structure module — BOS, CHoCH, Swing High/Low, Trend detection.
Wraps smartmoneyconcepts library functions.
"""

import pandas as pd
import numpy as np
from smartmoneyconcepts import smc

from core.utils import validate_ohlcv, get_logger

logger = get_logger(__name__)

# Cache keys for df.attrs
_SWING_CACHE = "_smc_swing"
_BOS_CHOCH_CACHE = "_smc_bos_choch"


def _get_ohlc(df: pd.DataFrame) -> pd.DataFrame:
    """Extract OHLCV columns for smc calls."""
    return df[["open", "high", "low", "close", "volume"]].copy()


def _get_swing_result(df: pd.DataFrame, swing_length: int) -> pd.DataFrame:
    """Get cached or compute swing highs/lows from smc."""
    cache_key = f"{_SWING_CACHE}_{swing_length}"
    if cache_key in df.attrs:
        return df.attrs[cache_key]

    ohlc = _get_ohlc(df)
    result = smc.swing_highs_lows(ohlc, swing_length=swing_length)
    df.attrs[cache_key] = result
    return result


def _get_bos_choch_result(
    df: pd.DataFrame, swing_length: int, close_break: bool = True
) -> pd.DataFrame:
    """Get cached or compute BOS/CHoCH from smc."""
    cache_key = f"{_BOS_CHOCH_CACHE}_{swing_length}_{close_break}"
    if cache_key in df.attrs:
        return df.attrs[cache_key]

    ohlc = _get_ohlc(df)
    swing_hl = _get_swing_result(df, swing_length)
    result = smc.bos_choch(ohlc, swing_hl, close_break=close_break)
    df.attrs[cache_key] = result
    return result


def detect_swing_points(
    df: pd.DataFrame, swing_length: int = 5
) -> pd.DataFrame:
    """Detect swing highs and swing lows.

    Adds columns:
        swing_high (bool): True at swing high points
        swing_low (bool): True at swing low points
        swing_level (float): Price level at swing points, NaN elsewhere

    Also stores raw smc result in df.attrs for downstream modules.
    """
    validate_ohlcv(df)

    result = _get_swing_result(df, swing_length)

    # smc returns: HighLow (1=high, -1=low, NaN), Level (price, NaN)
    # NOTE: smc returns RangeIndex (0,1,2...) even when input has DatetimeIndex
    # so we use .values for positional alignment instead of .reindex()
    high_low = result["HighLow"].values if "HighLow" in result.columns else np.full(len(df), np.nan)
    level = result["Level"].values if "Level" in result.columns else np.full(len(df), np.nan)

    df["swing_high"] = high_low == 1
    df["swing_low"] = high_low == -1
    df["swing_level"] = level

    logger.debug(
        "Swing points detected: %d highs, %d lows (swing_length=%d)",
        df["swing_high"].sum(),
        df["swing_low"].sum(),
        swing_length,
    )
    return df


def detect_bos(
    df: pd.DataFrame,
    swing_length: int = 5,
    close_break: bool = True,
) -> pd.DataFrame:
    """Detect Break of Structure (BOS).

    Bullish BOS: price closes above previous swing high.
    Bearish BOS: price closes below previous swing low.

    Adds columns:
        bos (int): 1=bullish, -1=bearish, 0=none
        bos_level (float): price level of the broken structure
    """
    validate_ohlcv(df)

    result = _get_bos_choch_result(df, swing_length, close_break)

    # smc returns RangeIndex — use .values for positional alignment
    bos_vals = result["BOS"].values if "BOS" in result.columns else np.full(len(df), np.nan)
    level_vals = result["Level"].values if "Level" in result.columns else np.full(len(df), np.nan)

    bos_col = pd.Series(bos_vals, index=df.index)
    level_col = pd.Series(level_vals, index=df.index)

    # BOS values: 1 (bullish), -1 (bearish), NaN (none)
    df["bos"] = bos_col.fillna(0).astype(int)
    df["bos_level"] = level_col.where(bos_col.notna())

    logger.debug(
        "BOS detected: %d bullish, %d bearish",
        (df["bos"] == 1).sum(),
        (df["bos"] == -1).sum(),
    )
    return df


def detect_choch(
    df: pd.DataFrame,
    swing_length: int = 5,
    close_break: bool = True,
) -> pd.DataFrame:
    """Detect Change of Character (CHoCH).

    Bullish CHoCH: first higher high in a downtrend.
    Bearish CHoCH: first lower low in an uptrend.

    Adds columns:
        choch (int): 1=bullish, -1=bearish, 0=none
        choch_level (float): price level of the character change
    """
    validate_ohlcv(df)

    result = _get_bos_choch_result(df, swing_length, close_break)

    # smc returns RangeIndex — use .values for positional alignment
    choch_vals = result["CHOCH"].values if "CHOCH" in result.columns else np.full(len(df), np.nan)
    level_vals = result["Level"].values if "Level" in result.columns else np.full(len(df), np.nan)

    choch_col = pd.Series(choch_vals, index=df.index)
    level_col = pd.Series(level_vals, index=df.index)

    df["choch"] = choch_col.fillna(0).astype(int)
    df["choch_level"] = level_col.where(choch_col.notna())

    logger.debug(
        "CHoCH detected: %d bullish, %d bearish",
        (df["choch"] == 1).sum(),
        (df["choch"] == -1).sum(),
    )
    return df


def determine_trend(df: pd.DataFrame, swing_length: int = 5) -> pd.DataFrame:
    """Determine current market trend using BOS and CHoCH.

    Custom state machine:
        BOS bullish → trend = 1 (bullish)
        BOS bearish → trend = -1 (bearish)
        CHoCH → trend = 0 (transition/ranging)

    Before any BOS/CHoCH event, trend = 0.

    Adds columns:
        trend (int): 1=bullish, -1=bearish, 0=ranging
    """
    # Ensure BOS and CHoCH columns exist
    if "bos" not in df.columns:
        detect_bos(df, swing_length)
    if "choch" not in df.columns:
        detect_choch(df, swing_length)

    trend = np.zeros(len(df), dtype=int)
    current_trend = 0

    bos_vals = df["bos"].values
    choch_vals = df["choch"].values

    for i in range(len(df)):
        bos_val = bos_vals[i]
        choch_val = choch_vals[i]

        if bos_val == 1:
            current_trend = 1
        elif bos_val == -1:
            current_trend = -1
        elif choch_val == 1:
            # Bullish CHoCH: transition state — not yet confirmed trend
            current_trend = 0
        elif choch_val == -1:
            # Bearish CHoCH: transition state — not yet confirmed trend
            current_trend = 0

        trend[i] = current_trend

    df["trend"] = trend

    logger.debug(
        "Trend: bullish=%d, bearish=%d, ranging=%d bars",
        (df["trend"] == 1).sum(),
        (df["trend"] == -1).sum(),
        (df["trend"] == 0).sum(),
    )
    return df


def get_last_bos(df: pd.DataFrame) -> dict | None:
    """Return info about the most recent BOS event.

    Returns dict: {direction: 1/-1, level: float, index: int} or None.
    """
    if "bos" not in df.columns:
        return None
    bos_vals = df["bos"].values
    mask = bos_vals != 0
    if not mask.any():
        return None
    pos = int(np.where(mask)[0][-1])
    bos_level_val = float(df["bos_level"].values[pos])
    level = bos_level_val if not np.isnan(bos_level_val) else float(df["close"].values[pos])
    return {
        "direction": int(bos_vals[pos]),
        "level": level,
        "index": pos,
    }


def get_last_choch(df: pd.DataFrame) -> dict | None:
    """Return info about the most recent CHoCH event.

    Returns dict: {direction: 1/-1, level: float, index: int} or None.
    """
    if "choch" not in df.columns:
        return None
    choch_vals = df["choch"].values
    mask = choch_vals != 0
    if not mask.any():
        return None
    pos = int(np.where(mask)[0][-1])
    choch_level_val = float(df["choch_level"].values[pos])
    level = choch_level_val if not np.isnan(choch_level_val) else float(df["close"].values[pos])
    return {
        "direction": int(choch_vals[pos]),
        "level": level,
        "index": pos,
    }


def get_last_structure_event(df: pd.DataFrame) -> dict | None:
    """Return the most recent BOS or CHoCH, whichever came last.

    Returns dict: {type: 'bos'/'choch', direction: 1/-1, level: float, index: int}.
    """
    last_bos = get_last_bos(df)
    last_choch = get_last_choch(df)

    if last_bos is None and last_choch is None:
        return None
    if last_bos is None:
        return {"type": "choch", **last_choch}
    if last_choch is None:
        return {"type": "bos", **last_bos}

    if last_bos["index"] >= last_choch["index"]:
        return {"type": "bos", **last_bos}
    return {"type": "choch", **last_choch}


def get_swing_levels(df: pd.DataFrame, lookback: int = 50, include_body: bool = False) -> dict:
    """Get recent swing high and swing low levels.

    Returns: {swing_highs: [(index, price)], swing_lows: [(index, price)]}
    If include_body=True, also includes:
        swing_highs_weak: [(index, body_close)] — conservative TP targets
        swing_lows_weak: [(index, body_close)]
    """
    if "swing_high" not in df.columns:
        detect_swing_points(df)

    start = max(0, len(df) - lookback)
    highs = []
    lows = []
    highs_weak = []
    lows_weak = []
    sh_vals = df["swing_high"].values
    sl_vals = df["swing_low"].values
    high_vals = df["high"].values
    low_vals = df["low"].values
    close_vals = df["close"].values
    for i in range(start, len(df)):
        if sh_vals[i]:
            highs.append((i, float(high_vals[i])))
            if include_body:
                highs_weak.append((i, float(close_vals[i])))
        if sl_vals[i]:
            lows.append((i, float(low_vals[i])))
            if include_body:
                lows_weak.append((i, float(close_vals[i])))

    result = {"swing_highs": highs, "swing_lows": lows}
    if include_body:
        result["swing_highs_weak"] = highs_weak
        result["swing_lows_weak"] = lows_weak
    return result
