"""
Order Block detection module.
Wraps smartmoneyconcepts library.
"""

import pandas as pd
import numpy as np
from smartmoneyconcepts import smc

from core.utils import validate_ohlcv, get_logger
from core.market_structure import _get_swing_result

logger = get_logger(__name__)

_OB_CACHE = "_smc_ob"


def _get_ob_result(
    df: pd.DataFrame,
    swing_length: int = 5,
    close_mitigation: bool = False,
) -> pd.DataFrame:
    """Get cached or compute Order Blocks from smc."""
    cache_key = f"{_OB_CACHE}_{swing_length}_{close_mitigation}"
    if cache_key in df.attrs:
        return df.attrs[cache_key]

    ohlc = df[["open", "high", "low", "close", "volume"]].copy()
    swing_hl = _get_swing_result(df, swing_length)
    result = smc.ob(ohlc, swing_hl, close_mitigation=close_mitigation)
    df.attrs[cache_key] = result
    return result


def detect_order_blocks(
    df: pd.DataFrame,
    swing_length: int = 5,
    close_mitigation: bool = False,
) -> pd.DataFrame:
    """Detect Order Blocks.

    Bullish OB: last bearish candle before a strong upward move.
    Bearish OB: last bullish candle before a strong downward move.

    Adds columns:
        ob (int): 1=bullish, -1=bearish, 0=none
        ob_top (float): upper boundary
        ob_bottom (float): lower boundary
        ob_volume (float): volume at the OB
        ob_strength (float): 0-1 strength indicator
    """
    validate_ohlcv(df)

    result = _get_ob_result(df, swing_length, close_mitigation)

    # smc returns RangeIndex — use .values for positional alignment
    ob_col = pd.Series(
        result["OB"].values if "OB" in result.columns else np.full(len(df), np.nan),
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
    vol_col = pd.Series(
        result["OBVolume"].values if "OBVolume" in result.columns else np.full(len(df), np.nan),
        index=df.index,
    )
    pct_col = pd.Series(
        result["Percentage"].values if "Percentage" in result.columns else np.full(len(df), np.nan),
        index=df.index,
    )

    df["ob"] = ob_col.fillna(0).astype(int)
    df["ob_top"] = top_col
    df["ob_bottom"] = bottom_col
    df["ob_volume"] = vol_col
    df["ob_strength"] = pct_col.clip(0, 1)

    logger.debug(
        "Order Blocks detected: %d bullish, %d bearish",
        (df["ob"] == 1).sum(),
        (df["ob"] == -1).sum(),
    )
    return df


def check_ob_mitigation(df: pd.DataFrame) -> pd.DataFrame:
    """Check whether each Order Block has been mitigated.

    Adds columns:
        ob_mitigated (bool): True if price has passed through the OB zone
    """
    if "ob" not in df.columns:
        detect_order_blocks(df)

    mitigated = np.zeros(len(df), dtype=bool)
    active_obs = []  # (index, direction, top, bottom)

    for i in range(len(df)):
        if df["ob"].iloc[i] != 0:
            active_obs.append(
                (i, df["ob"].iloc[i], df["ob_top"].iloc[i], df["ob_bottom"].iloc[i])
            )

        remaining = []
        for idx, direction, top, bottom in active_obs:
            if direction == 1:  # Bullish OB mitigated when price drops below bottom
                if df["low"].iloc[i] < bottom:
                    mitigated[idx] = True
                    continue
            else:  # Bearish OB mitigated when price rises above top
                if df["high"].iloc[i] > top:
                    mitigated[idx] = True
                    continue
            remaining.append((idx, direction, top, bottom))
        active_obs = remaining

    df["ob_mitigated"] = mitigated
    return df


def get_active_obs(df: pd.DataFrame, lookback: int = 150) -> list[dict]:
    """Return list of unmitigated Order Blocks within lookback, sorted by strength."""
    if "ob_mitigated" not in df.columns:
        check_ob_mitigation(df)

    start_idx = max(0, len(df) - lookback)
    active = []

    for i in range(start_idx, len(df)):
        if df["ob"].iloc[i] != 0 and not df["ob_mitigated"].iloc[i]:
            strength = df["ob_strength"].iloc[i]
            active.append(
                {
                    "index": i,
                    "direction": int(df["ob"].iloc[i]),
                    "top": float(df["ob_top"].iloc[i]),
                    "bottom": float(df["ob_bottom"].iloc[i]),
                    "volume": float(df["ob_volume"].iloc[i]) if not np.isnan(df["ob_volume"].iloc[i]) else 0.0,
                    "strength": float(strength) if not np.isnan(strength) else 0.0,
                    "age": len(df) - 1 - i,
                }
            )

    active.sort(key=lambda x: x["strength"], reverse=True)

    logger.debug("Active OBs: %d within lookback=%d", len(active), lookback)
    return active


def detect_breaker_blocks(
    df: pd.DataFrame, swing_length: int = 5
) -> pd.DataFrame:
    """Detect Breaker Blocks — failed Order Blocks that flip direction.

    When an OB is mitigated (price swept through it) and then price reverses,
    the OB zone becomes a breaker block acting as support/resistance in the
    opposite direction.

    Adds columns:
        breaker (int): 1=bullish breaker, -1=bearish breaker, 0=none
        breaker_top (float)
        breaker_bottom (float)
    """
    if "ob" not in df.columns:
        detect_order_blocks(df, swing_length)
    if "ob_mitigated" not in df.columns:
        check_ob_mitigation(df)

    breaker = np.zeros(len(df), dtype=int)
    breaker_top = np.full(len(df), np.nan)
    breaker_bottom = np.full(len(df), np.nan)

    # Track mitigated OBs and check if price reverses back into the zone
    mitigated_obs = []  # (ob_idx, direction, top, bottom, mitigated_at)

    for i in range(len(df)):
        # Detect newly mitigated OBs
        if df["ob"].iloc[i] != 0 and df["ob_mitigated"].iloc[i]:
            mitigated_obs.append(
                (i, df["ob"].iloc[i], df["ob_top"].iloc[i], df["ob_bottom"].iloc[i], i)
            )

        # Check if price returns to mitigated OB zone
        remaining = []
        for ob_idx, direction, top, bottom, mit_at in mitigated_obs:
            if i <= mit_at:
                remaining.append((ob_idx, direction, top, bottom, mit_at))
                continue

            # Bullish OB was mitigated (price went below) → becomes bearish breaker
            # if price returns up into the zone
            if direction == 1 and df["high"].iloc[i] >= bottom and df["close"].iloc[i] <= top:
                breaker[i] = -1  # Bearish breaker
                breaker_top[i] = top
                breaker_bottom[i] = bottom
                continue

            # Bearish OB was mitigated (price went above) → becomes bullish breaker
            if direction == -1 and df["low"].iloc[i] <= top and df["close"].iloc[i] >= bottom:
                breaker[i] = 1  # Bullish breaker
                breaker_top[i] = top
                breaker_bottom[i] = bottom
                continue

            remaining.append((ob_idx, direction, top, bottom, mit_at))
        mitigated_obs = remaining

    df["breaker"] = breaker
    df["breaker_top"] = breaker_top
    df["breaker_bottom"] = breaker_bottom

    logger.debug(
        "Breaker Blocks: %d bullish, %d bearish",
        (df["breaker"] == 1).sum(),
        (df["breaker"] == -1).sum(),
    )
    return df


def get_active_breakers(df: pd.DataFrame, lookback: int = 100) -> list[dict]:
    """Return list of unmitigated breaker blocks within lookback.

    A breaker is considered mitigated if price has traded through it
    after it was detected.
    """
    if "breaker" not in df.columns:
        detect_breaker_blocks(df)

    start_idx = max(0, len(df) - lookback)
    current_price = df["close"].iloc[-1]
    active = []

    for i in range(start_idx, len(df)):
        if df["breaker"].iloc[i] == 0:
            continue

        top = df["breaker_top"].iloc[i]
        bottom = df["breaker_bottom"].iloc[i]
        direction = int(df["breaker"].iloc[i])

        # Check if breaker has been mitigated since detection
        mitigated = False
        for j in range(i + 1, len(df)):
            if direction == 1:  # Bullish breaker — mitigated if price drops below bottom
                if df["low"].iloc[j] < bottom:
                    mitigated = True
                    break
            else:  # Bearish breaker — mitigated if price rises above top
                if df["high"].iloc[j] > top:
                    mitigated = True
                    break

        if not mitigated:
            active.append({
                "index": i,
                "direction": direction,
                "top": float(top),
                "bottom": float(bottom),
                "midpoint": float((top + bottom) / 2),
                "age": len(df) - 1 - i,
            })

    # Sort by proximity to current price
    active.sort(key=lambda x: abs(x["midpoint"] - current_price))
    return active
