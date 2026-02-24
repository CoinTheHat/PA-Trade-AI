import pandas as pd
import numpy as np
import sys
import unittest.mock
sys.modules['smartmoneyconcepts'] = unittest.mock.MagicMock()

from strategies.pa_qml import PaQml

# Create QML dummy data
prices = []
for _ in range(20): prices.append(130.0) 
for _ in range(5): prices.append(120.0) 
for _ in range(5): prices.append(80.0)  
for _ in range(5): prices.append(110.0) 
for _ in range(5): prices.append(70.0)  
for _ in range(5): prices.append(115.0) 
for _ in range(5): prices.append(85.3)  # Slightly above l1 (80)

df = pd.DataFrame({
    'open': prices,
    'high': prices,
    'low': prices,
    'close': prices,
    'volume': [100]*len(prices),
    'trend': [-1]*len(prices),
    'choch': [-1]*len(prices), # Give it a MTF shift confirmation
    'bos': [0]*len(prices)
})
df['high'] += np.random.rand(len(df)) * 0.1
df['low'] -= np.random.rand(len(df)) * 0.1

from core.structure_patterns import detect_qml
df = detect_qml(df, zigzag_len=3)

df_dict = {'1h': df, '15m': df.copy(), '4h': df.copy()}
df_dict['4h']['trend'] = 1 # HTF in opposite direction (reversal)

strategy = PaQml()
config = {"timeframes": {"htf": "4h", "mtf": "1h", "ltf": "15m"}}
# Since test data is so small and lookbacks are 120, let's inject a mock config
strategy.get_config = lambda: {
    "min_rr": 2.0, "min_rr_tp1": 1.0, 
    "swing_lookback": 50, # shorten for test
    "qml_proximity_pct": 10.0, # widen for test
    "qml_proximity_atr": 10.0,
    "fvg_lookback": 10
}

res = strategy.analyze(df_dict, config)
print(res)
if res and res.get('setup_valid'):
    entry = strategy.get_entry(df_dict, res)
    print(entry)
