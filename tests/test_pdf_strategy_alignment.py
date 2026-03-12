import numpy as np
import pandas as pd

from core import ftr_detector, market_structure, order_block
from core.pa_engine import ConceptMatch, PAEngine, Zone


def _df_from_ohlc(opens, highs, lows, closes, freq, *, trend=None, include_structure=False):
    df = pd.DataFrame(
        {
            "open": np.asarray(opens, dtype=float),
            "high": np.asarray(highs, dtype=float),
            "low": np.asarray(lows, dtype=float),
            "close": np.asarray(closes, dtype=float),
            "volume": np.full(len(closes), 1000.0),
        },
        index=pd.date_range("2024-01-01", periods=len(closes), freq=freq, tz="UTC"),
    )
    if trend is not None:
        if np.isscalar(trend):
            df["trend"] = trend
        else:
            df["trend"] = np.asarray(trend)
    if include_structure:
        df["bos"] = 0
        df["choch"] = 0
    return df


def test_counter_trend_gets_penalty_not_reject():
    engine = PAEngine(config={"pa_engine_min_score": 70})
    zone = Zone(
        zone_type="ob",
        direction=1,
        top=105.0,
        bottom=95.0,
        strength=1.0,
        age=0,
        timeframe="15m",
        source_data={},
    )
    match = ConceptMatch(
        concept_name="fvg_poi_anchored",
        direction="long",
        primary_zone=zone,
        confirmation_type="engulfing",
        entry_price=97.0,
        stop_loss=94.0,
        take_profit=[105.0, 110.0],
        risk_reward=2.0,
        base_score=80,
        metadata={},
    )
    ctx = {
        "htf_trend": -1,
        "mtf_trend": 0,
        "ltf_trend": 0,
        "btc_trend": 0,
        "pair": "BTC/USDT",
        "premium_discount": 0,
        "is_ranging": True,
    }

    engine._score_match(match, ctx, [], 97.0, 1.0, "crypto", {})

    assert match.total_score > 0
    assert match.metadata["score_breakdown"]["counter_trend_penalty"] == -8


def test_detect_ob_selects_extreme_candle_as_impulse_origin(monkeypatch):
    """OB = candle with the most extreme price (lowest low for bullish) between
    swing bar and break bar — aligned with smart-money-concepts library."""
    opens = np.array([100.0, 101.0, 102.0, 103.0, 104.0, 105.0, 106.0, 107.0, 108.0, 109.0, 110.0, 111.0, 112.0, 113.0, 114.0, 115.0])
    closes = np.array([100.4, 101.4, 102.4, 103.4, 104.4, 104.0, 106.6, 107.6, 107.3, 110.2, 110.7, 111.2, 112.3, 113.4, 114.5, 115.6])
    highs = np.maximum(opens, closes) + 0.5
    lows = np.minimum(opens, closes) - 0.5
    df = _df_from_ohlc(opens, highs, lows, closes, "1h")

    bos = pd.DataFrame(
        {"BOS": np.full(len(df), np.nan), "CHOCH": np.full(len(df), np.nan), "BrokenIndex": np.full(len(df), np.nan)},
        index=df.index,
    )
    bos.iloc[2, bos.columns.get_loc("BOS")] = 1
    bos.iloc[2, bos.columns.get_loc("BrokenIndex")] = 9

    swings = pd.DataFrame({"HighLow": np.full(len(df), np.nan)}, index=df.index)
    swings.iloc[5, 0] = -1

    monkeypatch.setattr(market_structure, "_get_bos_choch_result", lambda *_args, **_kwargs: bos)
    monkeypatch.setattr(market_structure, "_get_swing_result", lambda *_args, **_kwargs: swings)

    result = order_block.detect_order_blocks(df.copy(), swing_length=5)

    # Bar 3 has the lowest low in range [3..9) — search_start = i+1 = 3
    # lows: bar3=102.9, bar4=103.9, bar5=103.5, bar6=105.5, bar7=106.5, bar8=106.8
    # Bar 3 (low=102.9) is the impulse origin → bullish OB
    lowest_bar = 3
    assert int(result["ob"].iloc[lowest_bar]) == 1




def test_get_active_ftrs_tracks_first_touch_after_confirm_bar():
    closes = np.array([100.2, 100.4, 101.6, 102.0, 102.4, 100.5, 101.4, 101.8])
    opens = np.array([100.0, 100.2, 101.2, 101.8, 102.2, 101.3, 101.1, 101.5])
    highs = np.array([100.4, 100.6, 101.8, 102.2, 102.6, 100.9, 101.6, 102.0])
    lows = np.array([99.8, 100.0, 101.0, 101.6, 102.0, 99.8, 100.9, 101.3])
    df = _df_from_ohlc(opens, highs, lows, closes, "1h")

    df["ftr"] = 0
    df["ftr_top"] = np.nan
    df["ftr_bottom"] = np.nan
    df["ftr_strength"] = np.nan
    df["ftr_wick_high"] = np.nan
    df["ftr_wick_low"] = np.nan
    df["ftr_confirm_bar"] = -1
    df["ftr_wait_candles"] = 0
    df["ftr_mitigated"] = False

    df.iloc[1, df.columns.get_loc("ftr")] = 1
    df.iloc[1, df.columns.get_loc("ftr_top")] = 100.8
    df.iloc[1, df.columns.get_loc("ftr_bottom")] = 99.9
    df.iloc[1, df.columns.get_loc("ftr_strength")] = 2.1
    df.iloc[1, df.columns.get_loc("ftr_wick_high")] = 101.0
    df.iloc[1, df.columns.get_loc("ftr_wick_low")] = 99.6
    df.iloc[1, df.columns.get_loc("ftr_confirm_bar")] = 2
    df.iloc[1, df.columns.get_loc("ftr_wait_candles")] = 1

    active = ftr_detector.get_active_ftrs(df, lookback=20)

    assert len(active) == 1
    assert active[0]["touches"] == 1
    assert active[0]["confirm_bar"] == 2
