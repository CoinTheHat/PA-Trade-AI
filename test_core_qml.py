import pandas as pd
import numpy as np
from core.structure_patterns import detect_qml, get_active_qml

np.random.seed(42)


def _make_segment(center, n=8, spread=2.0):
    """Create n candles hovering around center with small variation."""
    prices = center + np.linspace(-spread * 0.3, spread * 0.3, n)
    highs = prices + spread * 0.1
    lows = prices - spread * 0.1
    return prices, highs, lows


def _build_df(segments):
    """Build OHLCV DataFrame from list of (center, n) tuples."""
    opens, highs, lows, closes, vols = [], [], [], [], []
    for center, n in segments:
        p, h, l = _make_segment(center, n)
        opens.extend(p)
        closes.extend(p)
        highs.extend(h)
        lows.extend(l)
        vols.extend([100] * n)
    return pd.DataFrame({
        'open': opens, 'high': highs, 'low': lows,
        'close': closes, 'volume': vols
    })


# ── Bullish QML scenario ──
# Pattern: H -> L(left shoulder) -> H -> LL(head) -> HH(MSB) -> HL(entry) -> rise
# Pivots expected:  l2=90(L), l1=70(LL/head), l0=95(HL/entry)
#                   h1=120(H), h0=135(HH/MSB)
df_bull = _build_df([
    (150, 8),   # initial high (warmup)
    (100, 8),   # initial low (warmup)
    (140, 8),   # old high (h2)
    (90, 8),    # L  - left shoulder (l2)
    (120, 8),   # H  (h1)
    (70, 8),    # LL - head (l1)
    (135, 8),   # HH - MSB (h0)
    (95, 8),    # HL - entry zone (l0)
    (110, 8),   # rising, confirms HL (t=1)
])

df_bull = detect_qml(df_bull, zigzag_len=5)
actives_bull = get_active_qml(df_bull)

print("=== Bullish QML ===")
print(f"Bullish flags: {df_bull['qml_bullish'].sum()}")
print(f"Bearish flags: {df_bull['qml_bearish'].sum()}")
for a in actives_bull:
    d = "LONG" if a['direction'] == 1 else "SHORT"
    print(f"  Active QML idx={a['index']}: {d}  level={a['level']:.1f}  head={a['head']:.1f}  msb={a['msb']:.1f}")

assert df_bull['qml_bullish'].sum() > 0, "Bullish QML not detected!"
bull_longs = [a for a in actives_bull if a['direction'] == 1]
assert bull_longs, "Expected LONG direction"
best_bull = bull_longs[0]
# Entry should be near HL (95), head near LL (70)
assert abs(best_bull['level'] - 95) < 5, f"Entry should be ~95 (HL), got {best_bull['level']:.1f}"
assert abs(best_bull['head'] - 70) < 5, f"Head should be ~70 (LL), got {best_bull['head']:.1f}"

# ── Bearish QML scenario ──
# Pattern: L -> H(left shoulder) -> HL -> HH(head) -> LL(MSB) -> LH(entry) -> drop
# Pivots expected:  h2=110(H), h1=130(HH/head), h0=105(LH/entry, < h2!)
#                   l1=85(HL), l0=75(LL/MSB)
df_bear = _build_df([
    (70, 8),    # initial low (warmup)
    (100, 8),   # initial high (warmup)
    (60, 8),    # old low (l2)
    (110, 8),   # H  - left shoulder (h2)
    (85, 8),    # HL (l1)
    (130, 8),   # HH - head (h1)
    (75, 8),    # LL - MSB (l0)
    (105, 8),   # LH - entry zone (h0) — must be < h2(110) for valid QML
    (90, 8),    # dropping, confirms LH (t=-1)
])

df_bear = detect_qml(df_bear, zigzag_len=5)
actives_bear = get_active_qml(df_bear)

print("\n=== Bearish QML ===")
print(f"Bullish flags: {df_bear['qml_bullish'].sum()}")
print(f"Bearish flags: {df_bear['qml_bearish'].sum()}")
for a in actives_bear:
    d = "LONG" if a['direction'] == 1 else "SHORT"
    print(f"  Active QML idx={a['index']}: {d}  level={a['level']:.1f}  head={a['head']:.1f}  msb={a['msb']:.1f}")

assert df_bear['qml_bearish'].sum() > 0, "Bearish QML not detected!"
bear_shorts = [a for a in actives_bear if a['direction'] == -1]
assert bear_shorts, "Expected SHORT direction"
best_bear = bear_shorts[0]
# Entry should be near LH (105), head near HH (130)
assert abs(best_bear['level'] - 105) < 5, f"Entry should be ~105 (LH), got {best_bear['level']:.1f}"
assert abs(best_bear['head'] - 130) < 5, f"Head should be ~130 (HH), got {best_bear['head']:.1f}"

print("\nAll assertions passed!")
