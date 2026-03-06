import pandas as pd
import numpy as np
import sys
import unittest.mock
sys.modules['smartmoneyconcepts'] = unittest.mock.MagicMock()

from strategies.po3_crypto import Po3Crypto

# Construct data for PO3 Consolidation Box 
df = pd.DataFrame({
    'open': [100]*50,
    'high': [102]*50, # Tight consolidation 98-102
    'low': [98]*50,
    'close': [100]*50,
    'volume': [100]*50,
    'trend': [1]*50,
    'choch': [0]*50,
    'bos': [1]*50, 
})
# Make a fake sweep near the end
df.loc[45, 'low'] = 89 # Sweep below box_low (98) into OB (90)
df.loc[45, 'close'] = 99 # Inside box
# Make displacement
df.loc[46:, 'close'] = 105

# HTF data with an OB from 85 to 90
htf_df = df.copy()
htf_df['ob'] = [1]*50
htf_df['ob_top'] = [90]*50
htf_df['ob_bottom'] = [85]*50
htf_df['ob_strength'] = [1.0]*50
htf_df['ob_mitigated'] = [False]*50
htf_df['ob_volume'] = [100]*50

# Also give FVG empty columns to prevent KeyError
for d in [df, htf_df]:
    d['fvg'] = 0
    d['fvg_mitigated'] = False

df_dict = {'4h': htf_df, '1h': df.copy(), '15m': df.copy()}

strategy = Po3Crypto()
config = {"timeframes": {"htf": "4h", "mtf": "1h", "ltf": "15m"}, "market_type": "crypto"}
strategy.get_config = lambda: {
    "min_rr": 1.5, "min_rr_tp1": 1.0,
    "box_min_pct": 0.1, "box_max_pct": 10.0,
    "sweep_min_wick_pct": 10.0,
    "deviation_recovery_bars": 5,
    "manip_lookback": 20, "fvg_lookback": 20
}

res = strategy.analyze(df_dict, config)
print(res)
if res and res.get('setup_valid'):
    entry = strategy.get_entry(df_dict, res)
    print(entry)
