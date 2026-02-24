import pandas as pd
import numpy as np
from core.structure_patterns import detect_qml, get_active_qml

# Create a clear Bullish QML scenario
# downtrend -> h2(120), l1(80), h1(110), l0(70)[HEAD], h0(115)[MSB], dips to 85.
prices = []
for _ in range(20): prices.append(130.0) # flat
for _ in range(5): prices.append(120.0) # h2
for _ in range(5): prices.append(80.0)  # l1
for _ in range(5): prices.append(110.0) # h1
for _ in range(5): prices.append(70.0)  # l0 Head
for _ in range(5): prices.append(115.0) # h0 MSB
for _ in range(5): prices.append(85.0)  # dipping back, trend=-1

df = pd.DataFrame({
    'open': prices,
    'high': prices,
    'low': prices,
    'close': prices,
    'volume': [100]*len(prices)
})

# Add noise so numpy unique max/min works over regions
df['high'] += np.random.rand(len(df)) * 0.1
df['low'] -= np.random.rand(len(df)) * 0.1

df = detect_qml(df, zigzag_len=3)
actives = get_active_qml(df)

bullish_count = df['qml_bullish'].sum()
print(f"Bullish QMLs detected: {bullish_count}")
for a in actives:
    print(f"Active QML at idx {a['index']}: Dir={a['direction']} Level={a['level']} Head={a['head']} MSB={a['msb']}")
