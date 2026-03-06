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
                # Find reversal point (lowest low between swing high and breach)
                seg_start = last_swing_high_bar + 1
                if seg_start < i:
                    seg_low_vals = low[seg_start:i]
                    reversal_idx = seg_start + int(np.argmin(seg_low_vals))

                    # OB = last RED candle at/near the reversal (before impulsive rally)
                    search_from = min(reversal_idx + 2, i - 1)
                    for idx in range(search_from, max(seg_start - 1, -1), -1):
                        if close[idx] < open_[idx]:  # Bearish candle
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
                # Find reversal point (highest high between swing low and breach)
                seg_start = last_swing_low_bar + 1
                if seg_start < i:
                    seg_high_vals = high[seg_start:i]
                    reversal_idx = seg_start + int(np.argmax(seg_high_vals))

                    # OB = last GREEN candle at/near the reversal (before impulsive drop)
                    search_from = min(reversal_idx + 2, i - 1)
                    for idx in range(search_from, max(seg_start - 1, -1), -1):
                        if close[idx] > open_[idx]:  # Bullish candle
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
    new_obs_this_bar = []

    ob_vals = df["ob"].values
    ob_top_vals = df["ob_top"].values
    ob_bottom_vals = df["ob_bottom"].values
    low_vals = df["low"].values
    high_vals = df["high"].values

    for i in range(len(df)):
        # Add OBs registered in the PREVIOUS bar (avoid off-by-one self-mitigation)
        active_obs.extend(new_obs_this_bar)
        new_obs_this_bar = []

        if ob_vals[i] != 0:
            new_obs_this_bar.append(
                (i, ob_vals[i], ob_top_vals[i], ob_bottom_vals[i])
            )

        remaining = []
        for idx, direction, top, bottom in active_obs:
            if direction == 1:  # Bullish OB mitigated when price drops below bottom
                if low_vals[i] < bottom:
                    mitigated[idx] = True
                    continue
            else:  # Bearish OB mitigated when price rises above top
                if high_vals[i] > top:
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

    ob_vals = df["ob"].values
    ob_mit_vals = df["ob_mitigated"].values
    ob_top_vals = df["ob_top"].values
    ob_bottom_vals = df["ob_bottom"].values
    ob_volume_vals = df["ob_volume"].values
    ob_strength_vals = df["ob_strength"].values
    n = len(df)

    for i in range(start_idx, n):
        if ob_vals[i] != 0 and not ob_mit_vals[i]:
            strength = ob_strength_vals[i]
            vol = ob_volume_vals[i]
            active.append(
                {
                    "index": i,
                    "direction": int(ob_vals[i]),
                    "top": float(ob_top_vals[i]),
                    "bottom": float(ob_bottom_vals[i]),
                    "volume": float(vol) if not np.isnan(vol) else 0.0,
                    "strength": float(strength) if not np.isnan(strength) else 0.0,
                    "age": n - 1 - i,
                }
            )

    active.sort(key=lambda x: x["strength"], reverse=True)

    logger.debug("Active OBs: %d within lookback=%d", len(active), lookback)
    return active


def detect_breaker_blocks(
    df: pd.DataFrame, swing_length: int = 5
) -> pd.DataFrame:
    """Detect Breaker Blocks using MSS-based approach (LuxAlgo style).

    On Market Structure Shift (MSS):
    - Bullish BB (+BB): When price breaks above a swing high after a lower-low
      sequence, find the first GREEN candle in the leg from that swing high
      back to the previous swing low. That candle = bullish breaker (support).
    - Bearish BB (-BB): When price breaks below a swing low after a higher-high
      sequence, find the first RED candle in the leg from that swing low back
      to the previous swing high. That candle = bearish breaker (resistance).

    Adds columns:
        breaker (int): 1=bullish breaker, -1=bearish breaker, 0=none
        breaker_top (float)
        breaker_bottom (float)
    """
    validate_ohlcv(df)

    n = len(df)
    if n < swing_length * 2 + 5:
        df["breaker"] = 0
        df["breaker_top"] = np.nan
        df["breaker_bottom"] = np.nan
        return df

    high = df["high"].values
    low = df["low"].values
    close = df["close"].values
    open_ = df["open"].values

    # ── Build ZigZag swing points ──────────────────────────────────
    is_sh = np.zeros(n, dtype=bool)
    is_sl = np.zeros(n, dtype=bool)
    for i in range(swing_length, n - swing_length):
        if high[i] == np.max(high[i - swing_length: i + swing_length + 1]):
            is_sh[i] = True
        if low[i] == np.min(low[i - swing_length: i + swing_length + 1]):
            is_sl[i] = True

    # Collect alternating ZigZag sequence: (bar_index, direction, price)
    # direction: 1=swing high, -1=swing low
    zz_points = []  # [(idx, dir, price), ...]
    for i in range(n):
        if is_sh[i]:
            if not zz_points or zz_points[-1][1] != 1:
                zz_points.append((i, 1, high[i]))
            elif zz_points[-1][1] == 1 and high[i] > zz_points[-1][2]:
                zz_points[-1] = (i, 1, high[i])
        if is_sl[i]:
            if not zz_points or zz_points[-1][1] != -1:
                zz_points.append((i, -1, low[i]))
            elif zz_points[-1][1] == -1 and low[i] < zz_points[-1][2]:
                zz_points[-1] = (i, -1, low[i])

    breaker = np.zeros(n, dtype=int)
    breaker_top = np.full(n, np.nan)
    breaker_bottom = np.full(n, np.nan)

    # ── Scan for MSS and create breaker blocks ─────────────────────
    mss_dir = 0  # current market structure direction
    # We need at least 5 ZZ points for the pattern (A, B, C, D, E)
    # Build a map: for each bar, which ZZ points are confirmed
    zz_idx = 0  # how many ZZ points confirmed so far
    zz_bar_map = []  # zz_bar_map[bar] = number of confirmed zz points

    for i in range(n):
        # Confirm ZZ points that are swing_length bars old (pivot confirmed)
        while zz_idx < len(zz_points) and zz_points[zz_idx][0] + swing_length <= i:
            zz_idx += 1
        zz_bar_map.append(zz_idx)

    for i in range(swing_length + 1, n):
        confirmed = zz_bar_map[i]
        if confirmed < 3:
            continue

        # Get last few confirmed ZZ points
        # Find the most recent swing high and swing low
        recent_high_idx = None  # index into zz_points
        recent_low_idx = None
        for z in range(confirmed - 1, -1, -1):
            if zz_points[z][1] == 1 and recent_high_idx is None:
                recent_high_idx = z
            if zz_points[z][1] == -1 and recent_low_idx is None:
                recent_low_idx = z
            if recent_high_idx is not None and recent_low_idx is not None:
                break

        if recent_high_idx is None or recent_low_idx is None:
            continue

        rh_bar, _, rh_price = zz_points[recent_high_idx]
        rl_bar, _, rl_price = zz_points[recent_low_idx]

        # ── MSS Bullish: close breaks above recent swing high ──────
        if (close[i] > rh_price and (i == 0 or close[i - 1] <= rh_price)
                and mss_dir < 1):
            # Need pattern: ... C(low) → D(high=rh) → E(low)
            # E must be lower than C (lower low confirms bearish structure)
            # D = recent_high, E = the low AFTER D
            d_idx = recent_high_idx
            # E = the swing low after D
            e_idx = None
            for z in range(d_idx + 1, confirmed):
                if zz_points[z][1] == -1:
                    e_idx = z
                    break
            # C = the swing low before D
            c_idx = None
            for z in range(d_idx - 1, -1, -1):
                if zz_points[z][1] == -1:
                    c_idx = z
                    break

            if e_idx is not None and c_idx is not None:
                e_price = zz_points[e_idx][2]
                c_price = zz_points[c_idx][2]
                c_bar = zz_points[c_idx][0]
                d_bar = zz_points[d_idx][0]

                if e_price < c_price and d_bar > c_bar:
                    # Impulsiveness check: MSB must be a strong single move
                    mss_range = abs(close[i] - close[i - 1]) if i > 0 else 0
                    avg_range = np.mean(np.abs(close[max(0, i-14):i] - open_[max(0, i-14):i]))
                    if avg_range > 0 and mss_range < avg_range * 1.0:
                        mss_dir = 1
                        continue  # weak break, not impulsive enough

                    # Breaker = D→E dusus bacaginda, ilk KIRMIZI mumdan
                    # hemen onceki YESIL mum (dususu baslatan hareketin
                    # ilk kirmizi mumundan onceki ters mum)
                    e_bar = zz_points[e_idx][0]
                    for j in range(d_bar, min(e_bar + 1, n)):
                        if close[j] < open_[j]:  # First red candle
                            # Breaker = green candle just before this
                            for k in range(j - 1, max(d_bar - 2, -1), -1):
                                if 0 <= k < n and close[k] >= open_[k]:
                                    breaker[i] = 1
                                    breaker_top[i] = high[k]
                                    breaker_bottom[i] = low[k]
                                    break
                            break

            mss_dir = 1

        # ── MSS Bearish: close breaks below recent swing low ──────
        elif (close[i] < rl_price and (i == 0 or close[i - 1] >= rl_price)
                and mss_dir > -1):
            # Need pattern: ... C(high) → D(low=rl) → E(high)
            # E must be higher than C (higher high confirms bullish structure)
            d_idx = recent_low_idx
            # E = the swing high after D
            e_idx = None
            for z in range(d_idx + 1, confirmed):
                if zz_points[z][1] == 1:
                    e_idx = z
                    break
            # C = the swing high before D
            c_idx = None
            for z in range(d_idx - 1, -1, -1):
                if zz_points[z][1] == 1:
                    c_idx = z
                    break

            if e_idx is not None and c_idx is not None:
                e_price = zz_points[e_idx][2]
                c_price = zz_points[c_idx][2]
                c_bar = zz_points[c_idx][0]
                d_bar = zz_points[d_idx][0]

                if e_price > c_price and d_bar > c_bar:
                    # Impulsiveness check: MSB must be a strong single move
                    mss_range = abs(close[i] - close[i - 1]) if i > 0 else 0
                    avg_range = np.mean(np.abs(close[max(0, i-14):i] - open_[max(0, i-14):i]))
                    if avg_range > 0 and mss_range < avg_range * 1.0:
                        mss_dir = -1
                        continue  # weak break, not impulsive enough

                    # Breaker = D→E yukselis bacaginda, ilk YESIL mumdan
                    # hemen onceki KIRMIZI mum (yukselisi baslatan hareketin
                    # ilk yesil mumundan onceki ters mum)
                    e_bar = zz_points[e_idx][0]
                    for j in range(d_bar, min(e_bar + 1, n)):
                        if close[j] > open_[j]:  # First green candle
                            # Breaker = red candle just before this
                            for k in range(j - 1, max(d_bar - 2, -1), -1):
                                if 0 <= k < n and close[k] <= open_[k]:
                                    breaker[i] = -1
                                    breaker_top[i] = high[k]
                                    breaker_bottom[i] = low[k]
                                    break
                            break

            mss_dir = -1

    df["breaker"] = breaker
    df["breaker_top"] = breaker_top
    df["breaker_bottom"] = breaker_bottom

    logger.debug(
        "Breaker Blocks (MSS-based): %d bullish, %d bearish",
        (df["breaker"] == 1).sum(),
        (df["breaker"] == -1).sum(),
    )
    return df


def get_active_breakers(df: pd.DataFrame, lookback: int = 100) -> list[dict]:
    """Return list of unmitigated breaker blocks within lookback.

    A breaker is mitigated when price closes through it:
    - Bullish breaker (+BB): mitigated if close < bottom
    - Bearish breaker (-BB): mitigated if close > top
    """
    if "breaker" not in df.columns:
        detect_breaker_blocks(df)

    start_idx = max(0, len(df) - lookback)
    close = df["close"].values
    current_price = close[-1]
    breaker_vals = df["breaker"].values
    breaker_top_vals = df["breaker_top"].values
    breaker_bottom_vals = df["breaker_bottom"].values
    active = []
    n = len(df)

    for i in range(start_idx, n):
        if breaker_vals[i] == 0:
            continue

        top = breaker_top_vals[i]
        bottom = breaker_bottom_vals[i]
        direction = int(breaker_vals[i])

        # Check if breaker has been mitigated since detection
        mitigated = False
        for j in range(i + 1, n):
            if direction == 1:  # Bullish breaker — mitigated if close below bottom
                if close[j] < bottom:
                    mitigated = True
                    break
            else:  # Bearish breaker — mitigated if close above top
                if close[j] > top:
                    mitigated = True
                    break

        if not mitigated:
            active.append({
                "index": i,
                "direction": direction,
                "top": float(top),
                "bottom": float(bottom),
                "midpoint": float((top + bottom) / 2),
                "age": n - 1 - i,
            })

    # Sort by proximity to current price
    active.sort(key=lambda x: abs(x["midpoint"] - current_price))
    return active
