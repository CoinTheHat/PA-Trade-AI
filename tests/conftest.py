"""
Test fixtures — deterministic DataFrames and configs for all tests.
"""

import numpy as np
import pandas as pd
import pytest


@pytest.fixture
def uptrend_df() -> pd.DataFrame:
    """DataFrame simulating a clear uptrend with swing points."""
    n = 200
    np.random.seed(42)

    # Base uptrend
    base = np.linspace(100, 150, n)
    noise = np.random.normal(0, 1, n)

    # Create OHLCV
    close = base + noise
    high = close + np.abs(np.random.normal(0, 0.5, n))
    low = close - np.abs(np.random.normal(0, 0.5, n))
    open_ = close + np.random.normal(0, 0.3, n)
    volume = np.random.uniform(100, 1000, n)

    # Add some swing points (dips in uptrend)
    for i in [30, 60, 90, 120, 150, 180]:
        low[i] = close[i] - 3
        low[i + 1] = close[i + 1] - 2
        close[i] = low[i] + 0.5

    # Add some swing highs
    for i in [45, 75, 105, 135, 165]:
        high[i] = close[i] + 3
        close[i] = high[i] - 0.5

    df = pd.DataFrame(
        {
            "open": open_,
            "high": high,
            "low": low,
            "close": close,
            "volume": volume,
        },
        index=pd.date_range("2024-01-01", periods=n, freq="1h", tz="UTC"),
    )

    return df


@pytest.fixture
def downtrend_df() -> pd.DataFrame:
    """DataFrame simulating a clear downtrend."""
    n = 200
    np.random.seed(43)

    base = np.linspace(150, 100, n)
    noise = np.random.normal(0, 1, n)

    close = base + noise
    high = close + np.abs(np.random.normal(0, 0.5, n))
    low = close - np.abs(np.random.normal(0, 0.5, n))
    open_ = close + np.random.normal(0, 0.3, n)
    volume = np.random.uniform(100, 1000, n)

    df = pd.DataFrame(
        {
            "open": open_,
            "high": high,
            "low": low,
            "close": close,
            "volume": volume,
        },
        index=pd.date_range("2024-01-01", periods=n, freq="1h", tz="UTC"),
    )

    return df


@pytest.fixture
def ranging_df() -> pd.DataFrame:
    """DataFrame simulating a ranging/sideways market."""
    n = 200
    np.random.seed(44)

    base = np.full(n, 125.0)
    noise = np.random.normal(0, 2, n)

    close = base + noise
    high = close + np.abs(np.random.normal(0, 0.5, n))
    low = close - np.abs(np.random.normal(0, 0.5, n))
    open_ = close + np.random.normal(0, 0.3, n)
    volume = np.random.uniform(100, 1000, n)

    df = pd.DataFrame(
        {
            "open": open_,
            "high": high,
            "low": low,
            "close": close,
            "volume": volume,
        },
        index=pd.date_range("2024-01-01", periods=n, freq="1h", tz="UTC"),
    )

    return df


@pytest.fixture
def fvg_df() -> pd.DataFrame:
    """DataFrame with a clear Fair Value Gap.

    Bullish FVG: candle[i-1].high < candle[i+1].low (gap up)
    """
    n = 50
    np.random.seed(45)

    close = np.linspace(100, 110, n) + np.random.normal(0, 0.3, n)
    high = close + np.abs(np.random.normal(0, 0.3, n))
    low = close - np.abs(np.random.normal(0, 0.3, n))
    open_ = close + np.random.normal(0, 0.2, n)
    volume = np.random.uniform(100, 1000, n)

    # Create a clear bullish FVG at index 25
    # candle 24: high = 105
    # candle 25: big bullish candle (gap)
    # candle 26: low = 106 (gap between 24.high and 26.low)
    high[24] = 105.0
    close[24] = 104.5
    low[24] = 104.0
    open_[24] = 104.2

    open_[25] = 105.5
    close[25] = 107.5
    high[25] = 108.0
    low[25] = 105.3

    open_[26] = 107.0
    close[26] = 107.5
    high[26] = 108.0
    low[26] = 106.5  # gap: 105.0 to 106.5

    df = pd.DataFrame(
        {
            "open": open_,
            "high": high,
            "low": low,
            "close": close,
            "volume": volume,
        },
        index=pd.date_range("2024-01-01", periods=n, freq="15min", tz="UTC"),
    )

    return df


@pytest.fixture
def sweep_df() -> pd.DataFrame:
    """DataFrame with a liquidity sweep pattern.

    Price dips below a swing low but closes back above it.
    """
    n = 100
    np.random.seed(46)

    base = np.linspace(100, 120, n) + np.random.normal(0, 0.5, n)

    close = base.copy()
    high = close + np.abs(np.random.normal(0, 0.4, n))
    low = close - np.abs(np.random.normal(0, 0.4, n))
    open_ = close + np.random.normal(0, 0.2, n)
    volume = np.random.uniform(100, 1000, n)

    # Create a swing low at index 40
    low[40] = 105.0
    close[40] = 105.5
    high[40] = 106.0
    open_[40] = 105.8

    # Then price recovers
    for i in range(41, 60):
        close[i] = 107 + (i - 41) * 0.2
        low[i] = close[i] - 0.3
        high[i] = close[i] + 0.3

    # Sweep: price dips below 105 but closes above
    low[70] = 104.5  # wick below swing low
    close[70] = 106.0  # closes above
    open_[70] = 106.5
    high[70] = 107.0

    df = pd.DataFrame(
        {
            "open": open_,
            "high": high,
            "low": low,
            "close": close,
            "volume": volume,
        },
        index=pd.date_range("2024-01-01", periods=n, freq="1h", tz="UTC"),
    )

    return df


@pytest.fixture
def sample_config() -> dict:
    """Sample main configuration."""
    return {
        "mode": "signal_only",
        "active_strategy": "liquidity_sweep_bos_fvg",
        "scan_interval": 60,
        "confidence_threshold": 60,
        "current_pair": "BTC/USDT",
        "timeframes": {
            "htf": "4h",
            "mtf": "1h",
            "ltf": "15m",
        },
        "auto_trade": {
            "enabled": False,
            "min_confidence": 85,
            "max_leverage": 3,
            "max_amount_pct": 10,
        },
    }


@pytest.fixture
def sample_risk_config() -> dict:
    """Sample risk configuration."""
    return {
        "risk_per_trade_pct": 1.0,
        "max_open_trades": 5,
        "daily_loss_limit_pct": 3.0,
        "min_risk_reward": 2.0,
        "max_correlated_trades": 2,
        "max_drawdown_pct": 10.0,
        "trailing_stop": {
            "breakeven_at_r": 1.0,
            "trail_after_r": 1.5,
            "trail_offset_pct": 0.5,
        },
    }
