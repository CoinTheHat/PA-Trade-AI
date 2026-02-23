"""
Fair Value Gap (FVG) detection and management module.
Wraps smartmoneyconcepts library.
"""

import pandas as pd
import numpy as np
from smartmoneyconcepts import smc

from core.utils import validate_ohlcv, get_logger

logger = get_logger(__name__)

_FVG_CACHE = "_smc_fvg"


class FVGFilter:
    """FVG minimum gap size filter levels."""

    AGGRESSIVE = "aggressive"
    MODERATE = "moderate"
    DEFENSIVE = "defensive"
    VERY_DEFENSIVE = "very_defensive"

    THRESHOLDS = {
        "aggressive": 0.0,
        "moderate": 0.1,
        "defensive": 0.25,
        "very_defensive": 0.5,
    }


def _get_fvg_result(
    df: pd.DataFrame, join_consecutive: bool = False
) -> pd.DataFrame:
    """Get cached or compute FVG from smc."""
    cache_key = f"{_FVG_CACHE}_{join_consecutive}"
    if cache_key in df.attrs:
        return df.attrs[cache_key]

    ohlc = df[["open", "high", "low", "close", "volume"]].copy()
    result = smc.fvg(ohlc, join_consecutive=join_consecutive)
    df.attrs[cache_key] = result
    return result


def detect_fvg(
    df: pd.DataFrame,
    min_gap_pct: float = 0.05,
    join_consecutive: bool = False,
) -> pd.DataFrame:
    """Detect Fair Value Gaps.

    Bullish FVG: previous candle high < next candle low (gap up).
    Bearish FVG: previous candle low > next candle high (gap down).

    Args:
        min_gap_pct: Minimum gap size as percentage of close price.
        join_consecutive: Whether to merge consecutive FVGs.

    Adds columns:
        fvg (int): 1=bullish, -1=bearish, 0=none
        fvg_top (float): upper boundary of gap
        fvg_bottom (float): lower boundary of gap
        fvg_midpoint (float): (top + bottom) / 2
        fvg_gap_pct (float): gap size as percentage of close
    """
    validate_ohlcv(df)

    result = _get_fvg_result(df, join_consecutive)

    # smc returns RangeIndex — use .values for positional alignment
    fvg_col = pd.Series(
        result["FVG"].values if "FVG" in result.columns else np.full(len(df), np.nan),
        index=df.index,
    )
    top_col = pd.Series(
        result["Top"].values if "Top" in result.columns else np.full(len(df), np.nan),
        index=df.index,
    )
    bottom_col = pd.Series(
        result["Bottom"].values if "Bottom" in result.columns else np.full(len(df), np.nan),
        index=df.index,
    )

    # Calculate gap percentage
    gap_size = (top_col - bottom_col).abs()
    gap_pct = (gap_size / df["close"]) * 100

    # Apply min gap filter
    mask = fvg_col.notna() & (gap_pct >= min_gap_pct)

    df["fvg"] = np.where(mask, fvg_col.fillna(0).astype(int), 0)
    df["fvg_top"] = np.where(mask, top_col, np.nan)
    df["fvg_bottom"] = np.where(mask, bottom_col, np.nan)
    df["fvg_midpoint"] = np.where(mask, (top_col + bottom_col) / 2, np.nan)
    df["fvg_gap_pct"] = np.where(mask, gap_pct, np.nan)

    logger.debug(
        "FVG detected: %d bullish, %d bearish (min_gap_pct=%.2f%%)",
        (df["fvg"] == 1).sum(),
        (df["fvg"] == -1).sum(),
        min_gap_pct,
    )
    return df


def check_fvg_mitigation(df: pd.DataFrame) -> pd.DataFrame:
    """Check whether each FVG has been mitigated (price returned to fill the gap).

    Full mitigation: price passes through the entire FVG zone.
    Partial mitigation: percentage of the gap that has been filled.

    Adds columns:
        fvg_mitigated (bool): True if fully mitigated
        fvg_mitigation_pct (float): 0.0 to 1.0
    """
    if "fvg" not in df.columns:
        detect_fvg(df)

    mitigated = np.zeros(len(df), dtype=bool)
    mitigation_pct = np.full(len(df), np.nan)

    # Track active FVGs and check mitigation
    active_fvgs = []  # (index, direction, top, bottom)

    for i in range(len(df)):
        # Register new FVG
        if df["fvg"].iloc[i] != 0:
            active_fvgs.append(
                (i, df["fvg"].iloc[i], df["fvg_top"].iloc[i], df["fvg_bottom"].iloc[i])
            )

        # Check mitigation for all active FVGs
        remaining = []
        for idx, direction, top, bottom in active_fvgs:
            gap_size = top - bottom
            if gap_size == 0:
                mitigated[idx] = True
                mitigation_pct[idx] = 1.0
                continue

            if direction == 1:  # Bullish FVG - mitigated when price drops into it
                fill = top - df["low"].iloc[i]
                pct = min(fill / gap_size, 1.0) if gap_size > 0 else 0.0
            else:  # Bearish FVG - mitigated when price rises into it
                fill = df["high"].iloc[i] - bottom
                pct = min(fill / gap_size, 1.0) if gap_size > 0 else 0.0

            pct = max(pct, 0.0)
            if pct >= 1.0:
                mitigated[idx] = True
                mitigation_pct[idx] = 1.0
            else:
                # Update with max mitigation seen so far
                current = mitigation_pct[idx]
                mitigation_pct[idx] = pct if np.isnan(current) else max(current, pct)
                remaining.append((idx, direction, top, bottom))

        active_fvgs = remaining

    df["fvg_mitigated"] = mitigated
    df["fvg_mitigation_pct"] = mitigation_pct

    return df


def get_active_fvgs(df: pd.DataFrame, lookback: int = 100) -> list[dict]:
    """Return list of unmitigated FVG zones within the last lookback candles.

    Returns list of dicts sorted by proximity to current price (closest first):
        {index, direction, top, bottom, midpoint, gap_pct, age, mitigation_pct}
    """
    if "fvg_mitigated" not in df.columns:
        check_fvg_mitigation(df)

    current_price = df["close"].iloc[-1]
    start_idx = max(0, len(df) - lookback)
    active = []

    for i in range(start_idx, len(df)):
        if df["fvg"].iloc[i] != 0 and not df["fvg_mitigated"].iloc[i]:
            top = df["fvg_top"].iloc[i]
            bottom = df["fvg_bottom"].iloc[i]
            midpoint = (top + bottom) / 2
            age = len(df) - 1 - i
            mit_pct = df["fvg_mitigation_pct"].iloc[i]

            active.append(
                {
                    "index": i,
                    "direction": int(df["fvg"].iloc[i]),
                    "top": float(top),
                    "bottom": float(bottom),
                    "midpoint": float(midpoint),
                    "gap_pct": float(df["fvg_gap_pct"].iloc[i]) if not np.isnan(df["fvg_gap_pct"].iloc[i]) else 0.0,
                    "age": age,
                    "mitigation_pct": float(mit_pct) if not np.isnan(mit_pct) else 0.0,
                }
            )

    # Sort by proximity to current price
    active.sort(key=lambda x: abs(x["midpoint"] - current_price))

    logger.debug("Active FVGs: %d within lookback=%d", len(active), lookback)
    return active


def multi_tf_fvg(dataframes: dict[str, pd.DataFrame]) -> list[dict]:
    """Merge FVGs from multiple timeframes and score confluence.

    Args:
        dataframes: {"4h": df_4h, "1h": df_1h, "15m": df_15m}

    Returns list of FVGs with confluence_score (higher = more TF overlap).
    """
    all_fvgs = []

    for tf, df_tf in dataframes.items():
        fvgs = get_active_fvgs(df_tf, lookback=50)
        for fvg in fvgs:
            fvg["timeframe"] = tf
            fvg["confluence_score"] = 1.0
        all_fvgs.extend(fvgs)

    # Check for overlaps between different timeframes
    for i in range(len(all_fvgs)):
        for j in range(i + 1, len(all_fvgs)):
            if all_fvgs[i]["timeframe"] == all_fvgs[j]["timeframe"]:
                continue

            # Two zones overlap if zone_a.bottom <= zone_b.top AND zone_a.top >= zone_b.bottom
            a, b = all_fvgs[i], all_fvgs[j]
            if a["bottom"] <= b["top"] and a["top"] >= b["bottom"]:
                a["confluence_score"] = max(a["confluence_score"], a["confluence_score"] + 1)
                b["confluence_score"] = max(b["confluence_score"], b["confluence_score"] + 1)

    # Cap confluence scores
    for fvg in all_fvgs:
        fvg["confluence_score"] = min(fvg["confluence_score"], float(len(dataframes)))

    all_fvgs.sort(key=lambda x: x["confluence_score"], reverse=True)

    logger.debug("Multi-TF FVGs: %d total across %d timeframes", len(all_fvgs), len(dataframes))
    return all_fvgs
