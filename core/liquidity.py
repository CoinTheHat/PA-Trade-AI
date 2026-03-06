"""
Liquidity pool and sweep detection module.
Wraps smartmoneyconcepts library + custom sweep logic.
"""

import pandas as pd
import numpy as np
from smartmoneyconcepts import smc

from core.utils import validate_ohlcv, get_logger
from core.market_structure import _get_swing_result

logger = get_logger(__name__)

_LIQ_CACHE = "_smc_liquidity"


def _get_liquidity_result(
    df: pd.DataFrame, swing_length: int = 5, range_percent: float = 0.005
) -> pd.DataFrame:
    """Get cached or compute liquidity from smc."""
    cache_key = f"{_LIQ_CACHE}_{swing_length}_{range_percent}"
    if cache_key in df.attrs:
        return df.attrs[cache_key]

    ohlc = df[["open", "high", "low", "close", "volume"]].copy()
    swing_hl = _get_swing_result(df, swing_length)
    result = smc.liquidity(ohlc, swing_hl, range_percent=range_percent)
    df.attrs[cache_key] = result
    return result


def detect_liquidity_pools(
    df: pd.DataFrame,
    swing_length: int = 5,
    range_pct: float = 0.5,
) -> pd.DataFrame:
    """Detect liquidity pools — clusters of swing highs or swing lows.

    Args:
        range_pct: Proximity percentage for clustering (0.5 = 0.5%).
            Converted to smc's range_percent (ratio): 0.5% = 0.005.

    Adds columns:
        liquidity_pool (int): 1=buyside (cluster of highs), -1=sellside (cluster of lows), 0=none
        liquidity_level (float): price level of the pool
        liquidity_swept (bool): whether the pool has been swept
    """
    validate_ohlcv(df)

    # Convert percentage to ratio for smc (0.5% → 0.005)
    range_ratio = range_pct / 100.0

    result = _get_liquidity_result(df, swing_length, range_ratio)

    # smc returns RangeIndex — use .values for positional alignment
    liq_col = pd.Series(
        result["Liquidity"].values if "Liquidity" in result.columns else np.full(len(df), np.nan),
        index=df.index,
    )
    level_col = pd.Series(
        result["Level"].values if "Level" in result.columns else np.full(len(df), np.nan),
        index=df.index,
    )
    swept_col = pd.Series(
        result["Swept"].values if "Swept" in result.columns else np.full(len(df), np.nan),
        index=df.index,
    )

    df["liquidity_pool"] = liq_col.fillna(0).astype(int)
    df["liquidity_level"] = level_col
    df["liquidity_swept"] = swept_col.notna()

    logger.debug(
        "Liquidity pools: %d buyside, %d sellside",
        (df["liquidity_pool"] == 1).sum(),
        (df["liquidity_pool"] == -1).sum(),
    )
    return df


def detect_liquidity_sweep(df: pd.DataFrame) -> pd.DataFrame:
    """Detect liquidity sweeps — price briefly pierces a liquidity level then reverses.

    A sweep occurs when:
    - Price's wick goes beyond a liquidity level
    - Price's body does not close beyond the level
    - This indicates stop-loss hunting by smart money

    Adds columns:
        sweep (int): 1=buyside swept (price went above, reversed), -1=sellside swept, 0=none
        sweep_price (float): the liquidity level that was swept
        sweep_wick_pct (float): how far past the level price went (% of level)
    """
    if "liquidity_pool" not in df.columns:
        detect_liquidity_pools(df)

    sweep = np.zeros(len(df), dtype=int)
    sweep_price = np.full(len(df), np.nan)
    sweep_wick_pct = np.full(len(df), np.nan)

    # Collect active liquidity levels
    active_levels = []  # (index, direction, level)

    for i in range(len(df)):
        # Register new liquidity pools
        if df["liquidity_pool"].iloc[i] != 0:
            active_levels.append(
                (i, df["liquidity_pool"].iloc[i], df["liquidity_level"].iloc[i])
            )

        # Check for sweeps
        remaining = []
        for idx, direction, level in active_levels:
            if i == idx:
                remaining.append((idx, direction, level))
                continue

            # Only record the first sweep per bar — keep the level unconsumed
            if sweep[i] != 0:
                remaining.append((idx, direction, level))
                continue

            if direction == 1:  # Buyside liquidity (resistance)
                # Sweep: wick goes above but close stays below
                if df["high"].iloc[i] > level and df["close"].iloc[i] <= level:
                    sweep[i] = 1
                    sweep_price[i] = level
                    wick_beyond = df["high"].iloc[i] - level
                    sweep_wick_pct[i] = (wick_beyond / level) * 100 if level > 0 else 0.0
                    continue
                # Level broken with body close → no longer valid
                if df["close"].iloc[i] > level:
                    continue

            elif direction == -1:  # Sellside liquidity (support)
                # Sweep: wick goes below but close stays above
                if df["low"].iloc[i] < level and df["close"].iloc[i] >= level:
                    sweep[i] = -1
                    sweep_price[i] = level
                    wick_beyond = level - df["low"].iloc[i]
                    sweep_wick_pct[i] = (wick_beyond / level) * 100 if level > 0 else 0.0
                    continue
                # Level broken with body close
                if df["close"].iloc[i] < level:
                    continue

            remaining.append((idx, direction, level))
        
        # Age out stale liquidity levels (O(N^2) protection)
        active_levels = [lvl for lvl in remaining if i - lvl[0] < 200]

    df["sweep"] = sweep
    df["sweep_price"] = sweep_price
    df["sweep_wick_pct"] = sweep_wick_pct

    logger.debug(
        "Sweeps: %d buyside, %d sellside",
        (df["sweep"] == 1).sum(),
        (df["sweep"] == -1).sum(),
    )
    return df


def detect_equal_highs_lows(
    df: pd.DataFrame,
    swing_length: int = 5,
    tolerance_pct: float = 0.1,
) -> pd.DataFrame:
    """Detect equal highs and equal lows — liquidity targets.

    Equal highs/lows are clusters of 2+ swing points at nearly the same price,
    indicating stop-loss accumulation zones.

    Adds columns:
        equal_highs (bool): True at swing highs forming equal-high clusters
        equal_lows (bool): True at swing lows forming equal-low clusters
        eq_level (float): average price of the cluster
    """
    if "swing_high" not in df.columns or "swing_low" not in df.columns:
        from core.market_structure import detect_swing_points
        detect_swing_points(df, swing_length)

    equal_highs = np.zeros(len(df), dtype=bool)
    equal_lows = np.zeros(len(df), dtype=bool)
    eq_level = np.full(len(df), np.nan)

    # Collect swing highs and swing lows
    sh_indices = df.index[df["swing_high"]].tolist()
    sl_indices = df.index[df["swing_low"]].tolist()

    sh_prices = [(i, df.loc[i, "high"]) for i in sh_indices]
    sl_prices = [(i, df.loc[i, "low"]) for i in sl_indices]

    # Group swing highs by proximity
    _mark_equal_levels(df, sh_prices, equal_highs, eq_level, tolerance_pct, is_high=True)
    _mark_equal_levels(df, sl_prices, equal_lows, eq_level, tolerance_pct, is_high=False)

    df["equal_highs"] = equal_highs
    df["equal_lows"] = equal_lows
    df["eq_level"] = eq_level

    logger.debug(
        "Equal levels: %d equal highs, %d equal lows",
        df["equal_highs"].sum(),
        df["equal_lows"].sum(),
    )
    return df


def _mark_equal_levels(
    df: pd.DataFrame,
    points: list[tuple],
    out_array: np.ndarray,
    level_array: np.ndarray,
    tolerance_pct: float,
    is_high: bool,
) -> None:
    """Group swing points by proximity and mark equal levels."""
    if len(points) < 2:
        return

    for i in range(len(points)):
        idx_i = points[i][0]
        price_i = points[i][1]
        cluster = [i]

        for j in range(len(points)):
            if i == j:
                continue
            price_j = points[j][1]
            pct_diff = abs(price_i - price_j) / price_i * 100 if price_i > 0 else 0
            if pct_diff <= tolerance_pct:
                cluster.append(j)

        if len(cluster) >= 2:
            # Get positional index for array assignment
            pos_idx = df.index.get_loc(idx_i)
            out_array[pos_idx] = True
            avg_price = np.mean([points[k][1] for k in cluster])
            level_array[pos_idx] = avg_price
