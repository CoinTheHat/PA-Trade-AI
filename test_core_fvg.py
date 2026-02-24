import pandas as pd
import numpy as np
import sys
sys.modules['smartmoneyconcepts'] = type('MockSMC', (), {})() # Mock SMC to avoid local missing module in market_structure
from core.fvg_detector import detect_fvg, get_active_fvgs

np.random.seed(42)
prices = np.cumsum(np.random.randn(500)) + 100
df = pd.DataFrame({
    'open': prices,
    'high': prices + np.abs(np.random.randn(500)),
    'low': prices - np.abs(np.random.randn(500)),
    'close': prices + np.random.randn(500) * 0.5,
    'volume': np.random.randint(100, 1000, 500)
})

# Force some massive gaps
df.loc[200, 'low'] = 150
df.loc[198, 'high'] = 130  # gap of 20
df.loc[199, 'close'] = 140

df = detect_fvg(df, atr_threshold=0.5)
active = get_active_fvgs(df)

print(f"Total Bullish: {(df['fvg'] == 1).sum()}")
print(f"Total Bearish: {(df['fvg'] == -1).sum()}")
print(f"Total Active Unmitigated FVGs: {len(active)}")
