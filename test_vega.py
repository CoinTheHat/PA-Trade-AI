import pandas as pd
import numpy as np

def detect_vega_order_blocks(df: pd.DataFrame, swing_length: int = 5) -> pd.DataFrame:
    df["ob"] = 0
    df["ob_top"] = np.nan
    df["ob_bottom"] = np.nan
    df["ob_volume"] = np.nan
    df["ob_strength"] = np.nan
    df["ob_mitigated"] = False

    high = df['high'].values
    low = df['low'].values
    close = df['close'].values
    open_ = df['open'].values
    vol = df.get('volume', pd.Series(np.zeros(len(df)))).values

    n = len(df)
    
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
                for j in range(1, 150): # lookback limit
                    idx = i - j
                    if idx <= last_swing_high_bar or idx < 0:
                        break
                    if close[idx] < open_[idx]: # bearish candle before breach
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
                    if close[idx] > open_[idx]: # bullish candle before breach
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
        
    df["ob"] = ob_series
    df["ob_top"] = top_series
    df["ob_bottom"] = bot_series
    df["ob_volume"] = vol_series
    df["ob_strength"] = np.where(ob_series != 0, 1.0, np.nan) 
    
    return df

# Generate dummy data
np.random.seed(42)
prices = np.cumsum(np.random.randn(200)) + 100
df = pd.DataFrame({
    'open': prices,
    'high': prices + np.abs(np.random.randn(200)),
    'low': prices - np.abs(np.random.randn(200)),
    'close': prices + np.random.randn(200) * 0.5,
    'volume': np.random.randint(100, 1000, 200)
})

# Test the function
df = detect_vega_order_blocks(df)
print(f"Bullish OBs: {(df['ob'] == 1).sum()}")
print(f"Bearish OBs: {(df['ob'] == -1).sum()}")
