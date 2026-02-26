"""
Order Block detection module.
Wraps smartmoneyconcepts library.
"""

import pandas as pd
import numpy as np

from core.utils import validate_ohlcv, get_logger
from core.market_structure import _get_swing_result

logger = get_logger(__name__)

_OB_CACHE = "_smc_ob"


def detect_order_blocks(
    df: pd.DataFrame,
    swing_length: int = 5,
    close_mitigation: bool = False,
) -> pd.DataFrame:
    """Detect Order Blocks using VEGAlgo (MSB Confirmed) logic.

    Bullish OB: last bearish candle before a strong upward move that breaks a Swing High.
    Bearish OB: last bullish candle before a strong downward move that breaks a Swing Low.

    Adds columns:
        ob (int): 1=bullish, -1=bearish, 0=none
        ob_top (float): upper boundary
        ob_bottom (float): lower boundary
        ob_volume (float): volume at the OB
        ob_strength (float): 1.0 for MSB confirmed
    """
    validate_ohlcv(df)

    n = len(df)
    if n < swing_length * 2:
        return df

    # We will initialize new columns
    df["ob"] = 0
    df["ob_top"] = np.nan
    df["ob_bottom"] = np.nan
    df["ob_volume"] = np.nan
    df["ob_strength"] = np.nan
    
    if "ob_mitigated" not in df.columns:
        df["ob_mitigated"] = False

    high = df['high'].values
    low = df['low'].values
    close = df['close'].values
    open_ = df['open'].values
    vol = df.get('volume', pd.Series(np.zeros(n))).values
    
    # Pre-calculate Swing Highs and Lows
    is_swing_high = np.zeros(n, dtype=bool)
    is_swing_low = np.zeros(n, dtype=bool)
    
    for i in range(swing_length, n - swing_length):
        if high[i] == np.max(high[i - swing_length : i + swing_length + 1]):
            is_swing_high[i] = True
        if low[i] == np.min(low[i - swing_length : i + swing_length + 1]):
            is_swing_low[i] = True
            
    last_swing_high = np.nan
    last_swing_low = np.nan
    last_swing_high_bar = -1
    last_swing_low_bar = -1
    swing_high_breached = False
    swing_low_breached = False
    
    pending_obs = [] 
    
    ob_series = np.zeros(n, dtype=int)
    top_series = np.full(n, np.nan)
    bot_series = np.full(n, np.nan)
    vol_series = np.full(n, np.nan)
    
    for i in range(swing_length, n):
        pivot_idx = i - swing_length
        if is_swing_high[pivot_idx]:
            last_swing_high = high[pivot_idx]
            last_swing_high_bar = pivot_idx
            swing_high_breached = False
            
        if is_swing_low[pivot_idx]:
            last_swing_low = low[pivot_idx]
            last_swing_low_bar = pivot_idx
            swing_low_breached = False
            
        high_breached = not np.isnan(last_swing_high) and not swing_high_breached and high[i] > last_swing_high
        low_breached = not np.isnan(last_swing_low) and not swing_low_breached and low[i] < last_swing_low
        
        if high_breached:
            swing_high_breached = True
            already_pending = any(p['is_bullish'] and abs(p['level'] - last_swing_high) < 1e-8 for p in pending_obs)
            if not already_pending:
                for j in range(1, 150): # Lookback limit
                    idx = i - j
                    if idx <= last_swing_high_bar or idx < 0:
                        break
                    if close[idx] < open_[idx]: # Bearish candle before breach
                        pending_obs.append({
                            'level': last_swing_high,
                            'ob_bar': idx,
                            'top': high[idx],
                            'bot': low[idx],
                            'vol': vol[idx],
                            'is_bullish': True,
                            'breach_bar': i
                        })
                        break
                        
        if low_breached:
            swing_low_breached = True
            already_pending = any(not p['is_bullish'] and abs(p['level'] - last_swing_low) < 1e-8 for p in pending_obs)
            if not already_pending:
                for j in range(1, 150):
                    idx = i - j
                    if idx <= last_swing_low_bar or idx < 0:
                        break
                    if close[idx] > open_[idx]: # Bullish candle before breach
                        pending_obs.append({
                            'level': last_swing_low,
                            'ob_bar': idx,
                            'top': high[idx],
                            'bot': low[idx],
                            'vol': vol[idx],
                            'is_bullish': False,
                            'breach_bar': i
                        })
                        break
                        
        # Must CONFIRM with Market Structure Break (Close beyond pivot)
        bullish_msb = not np.isnan(last_swing_high) and close[i] > last_swing_high and close[i-1] <= last_swing_high
        bearish_msb = not np.isnan(last_swing_low) and close[i] < last_swing_low and close[i-1] >= last_swing_low
        
        remaining_pending = []
        for p in pending_obs:
            confirmed = False
            if p['is_bullish'] and bullish_msb and abs(p['level'] - last_swing_high) < 1e-8:
                ob_idx = p['ob_bar']
                ob_series[ob_idx] = 1
                top_series[ob_idx] = p['top']
                bot_series[ob_idx] = p['bot']
                vol_series[ob_idx] = p['vol']
                confirmed = True
            elif not p['is_bullish'] and bearish_msb and abs(p['level'] - last_swing_low) < 1e-8:
                ob_idx = p['ob_bar']
                ob_series[ob_idx] = -1
                top_series[ob_idx] = p['top']
                bot_series[ob_idx] = p['bot']
                vol_series[ob_idx] = p['vol']
                confirmed = True
                
            if not confirmed:
                remaining_pending.append(p)
                
        pending_obs = remaining_pending

        # Age out stale pending OBs (avoid memory leak from orphaned entries)
        pending_obs = [p for p in pending_obs if i - p['breach_bar'] < 100]

    df["ob"] = pd.Series(ob_series, index=df.index)
    df["ob_top"] = pd.Series(top_series, index=df.index)
    df["ob_bottom"] = pd.Series(bot_series, index=df.index)
    df["ob_volume"] = pd.Series(vol_series, index=df.index)
    df["ob_strength"] = pd.Series(np.where(ob_series != 0, 1.0, np.nan), index=df.index)

    logger.debug(
        "VEGAlgo Order Blocks detected: %d bullish, %d bearish",
        (df["ob"] == 1).sum(),
        (df["ob"] == -1).sum(),
    )
    return df


def check_ob_mitigation(df: pd.DataFrame) -> pd.DataFrame:
    """Check whether each Order Block has been mitigated.

    Adds columns:
        ob_mitigated (bool): True if price has passed through the OB zone
    """
    if "ob" not in df.columns:
        detect_order_blocks(df)

    mitigated = np.zeros(len(df), dtype=bool)
    active_obs = []  # (index, direction, top, bottom)

    for i in range(len(df)):
        if df["ob"].iloc[i] != 0:
            active_obs.append(
                (i, df["ob"].iloc[i], df["ob_top"].iloc[i], df["ob_bottom"].iloc[i])
            )

        remaining = []
        for idx, direction, top, bottom in active_obs:
            if direction == 1:  # Bullish OB mitigated when price drops below bottom
                if df["low"].iloc[i] < bottom:
                    mitigated[idx] = True
                    continue
            else:  # Bearish OB mitigated when price rises above top
                if df["high"].iloc[i] > top:
                    mitigated[idx] = True
                    continue
            remaining.append((idx, direction, top, bottom))
        active_obs = remaining

    df["ob_mitigated"] = mitigated
    return df


def get_active_obs(df: pd.DataFrame, lookback: int = 150) -> list[dict]:
    """Return list of unmitigated Order Blocks within lookback, sorted by strength."""
    if "ob" not in df.columns:
        return []
    if "ob_mitigated" not in df.columns:
        check_ob_mitigation(df)

    start_idx = max(0, len(df) - lookback)
    active = []

    for i in range(start_idx, len(df)):
        if df["ob"].iloc[i] != 0 and not df["ob_mitigated"].iloc[i]:
            strength = df["ob_strength"].iloc[i]
            active.append(
                {
                    "index": i,
                    "direction": int(df["ob"].iloc[i]),
                    "top": float(df["ob_top"].iloc[i]),
                    "bottom": float(df["ob_bottom"].iloc[i]),
                    "volume": float(df["ob_volume"].iloc[i]) if not np.isnan(df["ob_volume"].iloc[i]) else 0.0,
                    "strength": float(strength) if not np.isnan(strength) else 0.0,
                    "age": len(df) - 1 - i,
                }
            )

    active.sort(key=lambda x: x["strength"], reverse=True)

    logger.debug("Active OBs: %d within lookback=%d", len(active), lookback)
    return active


def detect_breaker_blocks(
    df: pd.DataFrame, swing_length: int = 5
) -> pd.DataFrame:
    """Detect Breaker Blocks — failed Order Blocks that flip direction.

    When an OB is mitigated (price swept through it) and then price reverses,
    the OB zone becomes a breaker block acting as support/resistance in the
    opposite direction.

    Adds columns:
        breaker (int): 1=bullish breaker, -1=bearish breaker, 0=none
        breaker_top (float)
        breaker_bottom (float)
    """
    if "ob" not in df.columns:
        detect_order_blocks(df, swing_length)
    if "ob_mitigated" not in df.columns:
        check_ob_mitigation(df)

    breaker = np.zeros(len(df), dtype=int)
    breaker_top = np.full(len(df), np.nan)
    breaker_bottom = np.full(len(df), np.nan)

    # Track mitigated OBs and check if price reverses back into the zone
    mitigated_obs = []  # (ob_idx, direction, top, bottom, mitigated_at)

    for i in range(len(df)):
        # Detect newly mitigated OBs
        if df["ob"].iloc[i] != 0 and df["ob_mitigated"].iloc[i]:
            mitigated_obs.append(
                (i, df["ob"].iloc[i], df["ob_top"].iloc[i], df["ob_bottom"].iloc[i], i)
            )

        # Check if price returns to mitigated OB zone
        remaining = []
        for ob_idx, direction, top, bottom, mit_at in mitigated_obs:
            if i <= mit_at:
                remaining.append((ob_idx, direction, top, bottom, mit_at))
                continue

            # Bullish OB was mitigated (price went below) → becomes bearish breaker
            # if price returns up into the zone
            if direction == 1 and df["high"].iloc[i] >= bottom and df["close"].iloc[i] <= top:
                breaker[i] = -1  # Bearish breaker
                breaker_top[i] = top
                breaker_bottom[i] = bottom
                continue

            # Bearish OB was mitigated (price went above) → becomes bullish breaker
            if direction == -1 and df["low"].iloc[i] <= top and df["close"].iloc[i] >= bottom:
                breaker[i] = 1  # Bullish breaker
                breaker_top[i] = top
                breaker_bottom[i] = bottom
                continue

            remaining.append((ob_idx, direction, top, bottom, mit_at))
        mitigated_obs = remaining

        # Age out stale mitigated OBs (avoid O(N^2) loop growth)
        mitigated_obs = [m for m in mitigated_obs if i - m[4] < 200]

    df["breaker"] = breaker
    df["breaker_top"] = breaker_top
    df["breaker_bottom"] = breaker_bottom

    logger.debug(
        "Breaker Blocks: %d bullish, %d bearish",
        (df["breaker"] == 1).sum(),
        (df["breaker"] == -1).sum(),
    )
    return df


def get_active_breakers(df: pd.DataFrame, lookback: int = 100) -> list[dict]:
    """Return list of unmitigated breaker blocks within lookback.

    A breaker is considered mitigated if price has traded through it
    after it was detected.
    """
    if "breaker" not in df.columns:
        detect_breaker_blocks(df)

    start_idx = max(0, len(df) - lookback)
    current_price = df["close"].iloc[-1]
    active = []

    for i in range(start_idx, len(df)):
        if df["breaker"].iloc[i] == 0:
            continue

        top = df["breaker_top"].iloc[i]
        bottom = df["breaker_bottom"].iloc[i]
        direction = int(df["breaker"].iloc[i])

        # Check if breaker has been mitigated since detection
        mitigated = False
        for j in range(i + 1, len(df)):
            if direction == 1:  # Bullish breaker — mitigated if price drops below bottom
                if df["low"].iloc[j] < bottom:
                    mitigated = True
                    break
            else:  # Bearish breaker — mitigated if price rises above top
                if df["high"].iloc[j] > top:
                    mitigated = True
                    break

        if not mitigated:
            active.append({
                "index": i,
                "direction": direction,
                "top": float(top),
                "bottom": float(bottom),
                "midpoint": float((top + bottom) / 2),
                "age": len(df) - 1 - i,
            })

    # Sort by proximity to current price
    active.sort(key=lambda x: abs(x["midpoint"] - current_price))
    return active
