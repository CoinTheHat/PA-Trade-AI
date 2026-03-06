import pandas as pd
import numpy as np
import sys
import unittest.mock
sys.modules['smartmoneyconcepts'] = unittest.mock.MagicMock()

from strategies.trend_pullback import TrendPullback

df = pd.DataFrame({
    'open': [100]*50,
    'high': [105]*50,
    'low': [95]*50,
    'close': [102]*50,
    'volume': [100]*50,
    'trend': [1]*50,
    'choch': [0]*50,
    'bos': [1]*50,
    'ob': [1]*50,
    'ob_strength': [1.0]*50,
    'ob_top': [100]*50,
    'ob_bottom': [90]*50,
    'ob_mitigated': [False]*50,
    'ob_volume': [100]*50,
    'fvg': [0]*50,
    'fvg_mitigated': [False]*50,
})

df_dict = {'1h': df, '15m': df.copy(), '4h': df.copy()}

strategy = TrendPullback()
config = {"timeframes": {"htf": "4h", "mtf": "1h", "ltf": "15m"}}
strategy.get_config = lambda: {
    "min_rr": 1.5,
    "proximity_atr_mult": 0.6,
    "max_sl_atr": 1.5,
    "min_rejection_pct": 0.8,
    "exhaustion_atr_mult": 6.0,
    "ob_lookback": 50,
    "fvg_lookback": 50,
}

res = strategy.analyze(df_dict, config)
print(res)
if res and res.get('setup_valid'):
    entry = strategy.get_entry(df_dict, res)
    print(entry)
