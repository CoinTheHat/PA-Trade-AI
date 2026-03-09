"""
Session tracking module — Session levels, Kill Zones, Opening prices, Daily bias.
Wraps smartmoneyconcepts library + custom logic.
"""

import pandas as pd
import numpy as np

from core.utils import validate_ohlcv, ensure_datetime_index, get_logger

logger = get_logger(__name__)

# Kill Zone definitions (UTC hours)
KILL_ZONES = {
    "asian": (0, 6),
    "london": (7, 10),
    "new_york": (12, 15),
    "london_close": (15, 17),
}

# Session time ranges (UTC hours)
SESSIONS = {
    "asian": (0, 8),
    "london": (8, 16),
    "new_york": (13, 21),
}


def get_session_levels(
    df: pd.DataFrame, timezone: str = "UTC"
) -> pd.DataFrame:
    """Calculate session open, high, low for each session.

    Sessions: Asian (00:00-08:00), London (08:00-16:00), New York (13:00-21:00)

    Adds columns per session (e.g., asian_open, asian_high, asian_low):
        {session}_open (float)
        {session}_high (float)
        {session}_low (float)
        {session}_active (bool)
    """
    validate_ohlcv(df)
    df = ensure_datetime_index(df)

    for session_name, (start_hour, end_hour) in SESSIONS.items():
        hours = df.index.hour
        if start_hour < end_hour:
            mask = (hours >= start_hour) & (hours < end_hour)
        else:  # Wraps midnight
            mask = (hours >= start_hour) | (hours < end_hour)

        df[f"{session_name}_active"] = mask

        # Calculate rolling session levels
        session_open = np.full(len(df), np.nan)
        session_high = np.full(len(df), np.nan)
        session_low = np.full(len(df), np.nan)

        current_open = np.nan
        current_high = -np.inf
        current_low = np.inf
        in_session = False

        # Use .values arrays to avoid df.attrs deepcopy crash
        open_vals = df["open"].values
        high_vals = df["high"].values
        low_vals = df["low"].values

        for i in range(len(df)):
            if mask[i]:
                if not in_session:
                    # Session start
                    current_open = open_vals[i]
                    current_high = high_vals[i]
                    current_low = low_vals[i]
                    in_session = True
                else:
                    current_high = max(current_high, high_vals[i])
                    current_low = min(current_low, low_vals[i])

                session_open[i] = current_open
                session_high[i] = current_high
                session_low[i] = current_low
            else:
                if in_session:
                    in_session = False
                # Carry forward last session values
                session_open[i] = current_open
                session_high[i] = current_high if current_high != -np.inf else np.nan
                session_low[i] = current_low if current_low != np.inf else np.nan

        df[f"{session_name}_open"] = session_open
        df[f"{session_name}_high"] = session_high
        df[f"{session_name}_low"] = session_low

    logger.debug("Session levels calculated for %d sessions", len(SESSIONS))
    return df


def get_opening_prices(
    df: pd.DataFrame, interval: str = "4h"
) -> pd.DataFrame:
    """Calculate opening prices for given time intervals.

    Args:
        interval: '1h', '4h', '1d', '1w'

    Adds columns:
        prev_{interval}_open (float): opening price of the previous period
        prev_{interval}_high (float): high of the previous period
        prev_{interval}_low (float): low of the previous period
    """
    validate_ohlcv(df)
    df = ensure_datetime_index(df)

    # Resample to get period OHLC (use clean DataFrame to avoid attrs conflict)
    ohlcv = pd.DataFrame(
        {"open": df["open"].values, "high": df["high"].values,
         "low": df["low"].values, "close": df["close"].values},
        index=df.index,
    )
    # Map interval to pandas-compatible resample rule ('1w' → 'W' to avoid FutureWarning)
    _RESAMPLE_MAP = {"1w": "W", "1W": "W", "1d": "D", "1D": "D"}
    resample_rule = _RESAMPLE_MAP.get(interval, interval)
    resampled = ohlcv.resample(resample_rule).agg(
        {"open": "first", "high": "max", "low": "min", "close": "last"}
    )

    # Shift to get previous period values
    prev = resampled.shift(1)

    # Map back to original timeframe
    prev_open = prev["open"].reindex(df.index).ffill()
    prev_high = prev["high"].reindex(df.index).ffill()
    prev_low = prev["low"].reindex(df.index).ffill()

    df[f"prev_{interval}_open"] = prev_open
    df[f"prev_{interval}_high"] = prev_high
    df[f"prev_{interval}_low"] = prev_low

    logger.debug("Opening prices calculated for interval=%s", interval)
    return df


def detect_kill_zones(
    df: pd.DataFrame, timezone: str = "UTC"
) -> pd.DataFrame:
    """Detect ICT Kill Zones — high-volatility trading windows.

    Kill Zones (UTC):
        Asian: 00:00-06:00 (liquidity formation)
        London: 07:00-10:00 (trend start)
        New York: 12:00-15:00 (highest volatility)
        London Close: 15:00-17:00

    Adds columns:
        kill_zone (str): name of the active kill zone, or "" if none
        in_kill_zone (bool): True if any kill zone is active
    """
    validate_ohlcv(df)
    df = ensure_datetime_index(df)

    kz_names = []
    in_kz = []

    for i in range(len(df)):
        hour = df.index[i].hour
        found = ""
        for kz_name, (start, end) in KILL_ZONES.items():
            if start <= hour < end:
                found = kz_name
                break
        kz_names.append(found)
        in_kz.append(found != "")

    df["kill_zone"] = kz_names
    df["in_kill_zone"] = in_kz

    logger.debug(
        "Kill zones: %d candles in kill zones",
        sum(in_kz),
    )
    return df


def check_opening_defense(
    df: pd.DataFrame,
    level: float,
    tolerance_pct: float = 0.1,
    lookback: int = 20,
) -> bool:
    """Check if a price level (e.g., session open) is being defended.

    A level is defended if:
    - Price has tested the level (came within tolerance_pct)
    - Price has NOT closed beyond the level

    Returns True if the level is being defended.
    """
    if len(df) == 0:
        return False

    tolerance = level * (tolerance_pct / 100)
    recent = df.iloc[-lookback:]

    # Check if price tested the level
    tested = ((recent["low"] - level).abs() <= tolerance) | (
        (recent["high"] - level).abs() <= tolerance
    )

    if not tested.any():
        return False

    # Check if any close went beyond the level (broken)
    last_close = df["close"].iloc[-1]
    # Level is defended if close stays on the same side
    broken = False
    if last_close > level:
        # Price is above — check if any close went below
        broken = (recent["close"] < level - tolerance).any()
    else:
        # Price is below — check if any close went above
        broken = (recent["close"] > level + tolerance).any()

    return not broken


def get_daily_bias(df: pd.DataFrame) -> pd.DataFrame:
    """Determine daily directional bias based on Asian session range.

    Algorithm:
    1. Identify Asian session range (high/low)
    2. If price breaks above Asian high during London/NY → bullish bias
    3. If price breaks below Asian low during London/NY → bearish bias
    4. Until break → neutral

    Adds columns:
        daily_bias (int): 1=bullish, -1=bearish, 0=neutral
        asian_range_high (float)
        asian_range_low (float)
    """
    validate_ohlcv(df)
    df = ensure_datetime_index(df)

    if "asian_high" not in df.columns or "asian_low" not in df.columns:
        get_session_levels(df)

    daily_bias = np.zeros(len(df), dtype=int)
    asian_high_arr = np.full(len(df), np.nan)
    asian_low_arr = np.full(len(df), np.nan)

    current_date = None
    current_asian_high = np.nan
    current_asian_low = np.nan
    current_bias = 0

    for i in range(len(df)):
        date = df.index[i].date()

        if date != current_date:
            # New day — reset bias
            current_date = date
            current_bias = 0
            current_asian_high = np.nan
            current_asian_low = np.nan

        hour = df.index[i].hour

        # During Asian session (00:00-08:00), track range
        if 0 <= hour < 8:
            if np.isnan(current_asian_high):
                current_asian_high = df["high"].iloc[i]
                current_asian_low = df["low"].iloc[i]
            else:
                current_asian_high = max(current_asian_high, df["high"].iloc[i])
                current_asian_low = min(current_asian_low, df["low"].iloc[i])

        # After Asian session, check for range breaks
        if hour >= 8 and not np.isnan(current_asian_high):
            if current_bias == 0:
                if df["close"].iloc[i] > current_asian_high:
                    current_bias = 1  # Bullish
                elif df["close"].iloc[i] < current_asian_low:
                    current_bias = -1  # Bearish

        daily_bias[i] = current_bias
        asian_high_arr[i] = current_asian_high
        asian_low_arr[i] = current_asian_low

    df["daily_bias"] = daily_bias
    df["asian_range_high"] = asian_high_arr
    df["asian_range_low"] = asian_low_arr

    logger.debug(
        "Daily bias: last value=%d",
        daily_bias[-1] if len(daily_bias) > 0 else 0,
    )
    return df
