import pandas as pd
import numpy as np
from core.order_block import detect_order_blocks, get_active_obs, check_ob_mitigation

np.random.seed(42)
prices = np.cumsum(np.random.randn(500)) + 100
df = pd.DataFrame({
    'open': prices,
    'high': prices + np.abs(np.random.randn(500)),
    'low': prices - np.abs(np.random.randn(500)),
    'close': prices + np.random.randn(500) * 0.5,
    'volume': np.random.randint(100, 1000, 500)
})

df = detect_order_blocks(df)
df = check_ob_mitigation(df)
active = get_active_obs(df)

print(f"Total Bullish: {(df['ob'] == 1).sum()}")
print(f"Total Bearish: {(df['ob'] == -1).sum()}")
print(f"Total Active Unmitigated OBs: {len(active)}")
