"""
Volume Profile — computes VPOC, VAH, VAL, and HVN/LVN zones from OHLCV.

Used by the VPOC+FVG Confluence strategy.
"""

import numpy as np
import pandas as pd

from core.utils import get_logger

logger = get_logger(__name__)


def compute_volume_profile(
    df: pd.DataFrame,
    num_bins: int = 50,
    value_area_pct: float = 0.70,
    lookback: int = 200,
) -> dict:
    """Compute volume profile from OHLCV data.

    Distributes each candle's volume across the price bins it spans.

    Args:
        df: DataFrame with open, high, low, close, volume columns.
        num_bins: Number of price bins to divide the range into.
        value_area_pct: Percentage of total volume for Value Area (default 70%).
        lookback: Number of candles to analyze.

    Returns:
        {
            'vpoc': float,            # Volume Point of Control (highest volume price)
            'vah': float,             # Value Area High
            'val': float,             # Value Area Low
            'hvn_zones': list[tuple], # [(bottom, top)] High Volume Nodes
            'lvn_zones': list[tuple], # [(bottom, top)] Low Volume Nodes
            'price_low': float,
            'price_high': float,
        }
    """
    recent = df.iloc[-lookback:] if len(df) > lookback else df

    price_low = float(recent["low"].min())
    price_high = float(recent["high"].max())
    price_range = price_high - price_low

    if price_range <= 0 or len(recent) == 0:
        return _empty_profile(price_low, price_high)

    bin_size = price_range / num_bins
    bin_edges = np.linspace(price_low, price_high, num_bins + 1)
    bin_volumes = np.zeros(num_bins)

    # Distribute each candle's volume across bins it spans
    lows = recent["low"].values
    highs = recent["high"].values
    volumes = recent["volume"].values

    for i in range(len(recent)):
        candle_vol = float(volumes[i])
        if candle_vol <= 0:
            continue

        low_bin = max(0, int((float(lows[i]) - price_low) / bin_size))
        high_bin = min(num_bins - 1, int((float(highs[i]) - price_low) / bin_size))

        span = max(1, high_bin - low_bin + 1)
        vol_per_bin = candle_vol / span

        for b in range(low_bin, high_bin + 1):
            if 0 <= b < num_bins:
                bin_volumes[b] += vol_per_bin

    total_volume = bin_volumes.sum()
    if total_volume == 0:
        return _empty_profile(price_low, price_high)

    # VPOC = bin with highest volume
    vpoc_idx = int(np.argmax(bin_volumes))
    vpoc = float(bin_edges[vpoc_idx] + bin_size / 2)

    # Value Area: expand from VPOC until value_area_pct of total volume
    target_volume = total_volume * value_area_pct
    va_low_idx = vpoc_idx
    va_high_idx = vpoc_idx
    accumulated = bin_volumes[vpoc_idx]

    while accumulated < target_volume:
        expand_low = bin_volumes[va_low_idx - 1] if va_low_idx > 0 else 0
        expand_high = bin_volumes[va_high_idx + 1] if va_high_idx < num_bins - 1 else 0

        if expand_low == 0 and expand_high == 0:
            break

        if expand_low >= expand_high and va_low_idx > 0:
            va_low_idx -= 1
            accumulated += bin_volumes[va_low_idx]
        elif va_high_idx < num_bins - 1:
            va_high_idx += 1
            accumulated += bin_volumes[va_high_idx]
        elif va_low_idx > 0:
            va_low_idx -= 1
            accumulated += bin_volumes[va_low_idx]
        else:
            break

    val = float(bin_edges[va_low_idx])
    vah = float(bin_edges[va_high_idx + 1])

    # HVN/LVN classification
    mean_vol = bin_volumes.mean()
    std_vol = bin_volumes.std() if bin_volumes.std() > 0 else 1.0
    hvn_threshold = mean_vol + std_vol * 0.5
    lvn_threshold = max(mean_vol - std_vol * 0.5, 0)

    hvn_zones = []
    lvn_zones = []

    for b in range(num_bins):
        bot = float(bin_edges[b])
        top = float(bin_edges[b + 1])
        vol = float(bin_volumes[b])

        if vol >= hvn_threshold:
            hvn_zones.append((bot, top))
        elif vol <= lvn_threshold:
            lvn_zones.append((bot, top))

    return {
        "vpoc": vpoc,
        "vah": vah,
        "val": val,
        "hvn_zones": hvn_zones,
        "lvn_zones": lvn_zones,
        "price_low": price_low,
        "price_high": price_high,
    }


def _empty_profile(price_low: float, price_high: float) -> dict:
    mid = (price_low + price_high) / 2
    return {
        "vpoc": mid,
        "vah": price_high,
        "val": price_low,
        "hvn_zones": [],
        "lvn_zones": [],
        "price_low": price_low,
        "price_high": price_high,
    }
