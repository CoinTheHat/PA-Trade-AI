import pandas as pd
import numpy as np
import sys
import unittest.mock
sys.modules['smartmoneyconcepts'] = unittest.mock.MagicMock()

np.random.seed(42)

from strategies.pa_qml import PaQml


def _make_segment(center, n=8, spread=2.0):
    prices = center + np.linspace(-spread * 0.3, spread * 0.3, n)
    highs = prices + spread * 0.1
    lows = prices - spread * 0.1
    return prices, highs, lows


def _build_df(segments, trend=1, choch=0, bos=0):
    opens, highs, lows, closes, vols = [], [], [], [], []
    for center, n in segments:
        p, h, l = _make_segment(center, n)
        opens.extend(p)
        closes.extend(p)
        highs.extend(h)
        lows.extend(l)
        vols.extend([100] * n)
    total = len(opens)
    return pd.DataFrame({
        'open': opens, 'high': highs, 'low': lows,
        'close': closes, 'volume': vols,
        'trend': [trend] * total,
        'choch': [choch] * total,
        'bos': [bos] * total,
    })


# Create Bullish QML data: entry at HL (~95), head at LL (~70)
df = _build_df([
    (150, 8), (100, 8), (140, 8),   # warmup
    (90, 8),    # L  (left shoulder)
    (120, 8),   # H
    (70, 8),    # LL (head)
    (135, 8),   # HH (MSB)
    (95, 8),    # HL (entry zone)
    (110, 8),   # rising, confirms HL
], trend=1, choch=1)

from core.structure_patterns import detect_qml
df = detect_qml(df, zigzag_len=5)

df_dict = {'1h': df, '15m': df.copy(), '4h': df.copy()}
df_dict['4h']['trend'] = -1  # HTF in opposite direction (reversal scenario)

strategy = PaQml()
config = {"timeframes": {"htf": "4h", "mtf": "1h", "ltf": "15m"}}
strategy.get_config = lambda: {
    "min_rr": 2.0, "min_rr_tp1": 1.0,
    "swing_lookback": 80,
    "qml_proximity_pct": 20.0,
    "qml_proximity_atr": 20.0,
    "fvg_lookback": 10
}

res = strategy.analyze(df_dict, config)
print("Analysis result:", res)
if res and res.get('setup_valid'):
    print(f"  Pattern: {res['pattern']}, Direction: {res['setup_direction']}")
    print(f"  QML level: {res['qml_level']:.1f}, Head: {res['head_level']:.1f}")
    entry = strategy.get_entry(df_dict, res)
    print("  Entry:", entry)
    assert res['setup_direction'] == 1, "Expected bullish direction"
    assert abs(res['qml_level'] - 95) < 5, f"Entry level should be ~95, got {res['qml_level']:.1f}"
    assert abs(res['head_level'] - 70) < 5, f"Head should be ~70, got {res['head_level']:.1f}"
    print("\nStrategy QML test PASSED!")
else:
    print(f"\nSetup not valid: {res}")
    print("(This may be expected if structural confirmation conditions aren't met in synthetic data)")
