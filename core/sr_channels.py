"""
Support Resistance Channels (Ported from LonesomeTheBlue's PineScript)
Returns strong SR zones (channels) based on clustered pivot points.
"""

import numpy as np
import pandas as pd
from typing import List, Dict

from core.utils import get_logger

logger = get_logger(__name__)

def get_sr_channels(
    df: pd.DataFrame,
    prd: int = 10,
    channel_w_pct: float = 5.0,
    loopback: int = 290,
    min_strength: int = 1,
    max_channels: int = 6
) -> List[Dict[str, float]]:
    """
    Detects Support/Resistance Channels by clustering pivot points.
    
    Args:
        df: DataFrame with 'high' and 'low' columns.
        prd: Pivot period (looks left and right by `prd` bars).
        channel_w_pct: Max channel width as % of the 300-bar Highest/Lowest range.
        loopback: Bars to look back for pivots and strength calculation.
        min_strength: Minimum number of pivots required to form a channel.
        max_channels: Maximum number of channels to return.
        
    Returns:
        List of dicts: [{"top": float, "bottom": float, "strength": int}, ...]
        Sorted by strength descending.
    """
    if len(df) < prd * 2:
        return []

    required_cols = ["high", "low", "close"]
    for col in required_cols:
        if col not in df.columns:
            return []

    highs = df['high'].values
    lows = df['low'].values
    n = len(df)
    
    # 1. Calculate maximum S/R channel width
    # Pine: prdhighest = ta.highest(300), prdlowest = ta.lowest(300)
    lookback_range = min(300, n)
    prdhighest = np.max(highs[-lookback_range:])
    prdlowest = np.min(lows[-lookback_range:])
    cwidth = (prdhighest - prdlowest) * (channel_w_pct / 100.0)
    
    # 2. Get/keep Pivot levels
    # PineScript array.unshift behavior: newest pivots are at index 0
    pivotvals = []
    pivotlocs = []
    
    # We only need to find pivots up to `loopback` bars ago
    start_search = max(prd, n - loopback - prd)
    
    for i in range(start_search, n - prd):
        h_slice = highs[i - prd : i + prd + 1]
        l_slice = lows[i - prd : i + prd + 1]
        
        is_ph = (highs[i] == np.max(h_slice))
        is_pl = (lows[i] == np.min(l_slice))
        
        if is_ph:
            pivotvals.insert(0, highs[i])
            pivotlocs.insert(0, i)
        if is_pl:
            pivotvals.insert(0, lows[i])
            pivotlocs.insert(0, i)
            
    # Filter strictly by loopback
    current_idx = n - 1
    valid = [i for i, loc in enumerate(pivotlocs) if (current_idx - loc) <= loopback]
    pivotvals = [pivotvals[i] for i in valid]
    pivotlocs = [pivotlocs[i] for i in valid]
    
    if not pivotvals:
        return []
        
    # 3. Find/create SR channel for each pivot point
    supres = [] # List of {"hi": float, "lo": float, "strength": float}
    
    for x in range(len(pivotvals)):
        lo = pivotvals[x]
        hi = lo
        numpp = 0
        
        for y in range(len(pivotvals)):
            cpp = pivotvals[y]
            # wdth check logic from Pine
            wdth = (hi - cpp) if cpp <= hi else (cpp - lo)
            if wdth <= cwidth:
                if cpp <= hi:
                    lo = min(lo, cpp)
                else:
                    hi = max(hi, cpp)
                numpp += 20  # each pivot point added as 20
        
        supres.append({
            "hi": hi,
            "lo": lo,
            "strength": float(numpp)
        })
        
    # 4. Add HL touches to strength
    # Pine: for y = 0 to loopback -> checks high[y] and low[y]
    start_hl = max(0, current_idx - loopback)
    
    # Vectorized touch check for speed
    h_window = highs[start_hl : current_idx + 1]
    l_window = lows[start_hl : current_idx + 1]
    
    for x in range(len(pivotvals)):
        h = supres[x]["hi"]
        l = supres[x]["lo"]
        
        # High touches or Low touches
        touches = ((h_window <= h) & (h_window >= l)) | ((l_window <= h) & (l_window >= l))
        s = np.sum(touches)
        supres[x]["strength"] += float(s)
        
    # 5. Get strongest SRs (up to max_channels)
    final_channels = []
    
    for _ in range(max_channels):
        stv = -1.0
        stl = -1
        
        for y in range(len(pivotvals)):
            # Pine: array.get(supres, y * 3) > stv and array.get(supres, y * 3) >= minstrength * 20
            if supres[y]["strength"] > stv and supres[y]["strength"] >= min_strength * 20:
                stv = supres[y]["strength"]
                stl = y
                
        if stl >= 0:
            hh = supres[stl]["hi"]
            ll = supres[stl]["lo"]
            
            final_channels.append({
                "top": hh,
                "bottom": ll,
                "center": (hh + ll) / 2.0,
                "strength": stv
            })
            
            # Make included pivot points' strength zero (Pine sets to -1)
            for y in range(len(pivotvals)):
                y_hi = supres[y]["hi"]
                y_lo = supres[y]["lo"]
                if (y_hi <= hh and y_hi >= ll) or (y_lo <= hh and y_lo >= ll):
                    supres[y]["strength"] = -1.0
        else:
            break
            
    # Combine redundant/overlapping channels just in case (Pine uses strict index masking above)
    # The output from the PineScript logic is already mutually exclusive by design of the masking.
    
    # Sort by strength
    final_channels.sort(key=lambda x: x["strength"], reverse=True)
    
    return final_channels
