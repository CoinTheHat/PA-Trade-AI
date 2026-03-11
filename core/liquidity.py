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

    pool_vals = df["liquidity_pool"].values
    level_vals = df["liquidity_level"].values
    high_vals = df["high"].values
    low_vals = df["low"].values
    close_vals = df["close"].values

    for i in range(len(df)):
        # Register new liquidity pools
        if pool_vals[i] != 0:
            active_levels.append((i, int(pool_vals[i]), float(level_vals[i])))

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
                if high_vals[i] > level and close_vals[i] <= level:
                    sweep[i] = 1
                    sweep_price[i] = level
                    wick_beyond = high_vals[i] - level
                    sweep_wick_pct[i] = (wick_beyond / level) * 100 if level > 0 else 0.0
                    continue
                # Level broken with body close → no longer valid
                if close_vals[i] > level:
                    continue

            elif direction == -1:  # Sellside liquidity (support)
                # Sweep: wick goes below but close stays above
                if low_vals[i] < level and close_vals[i] >= level:
                    sweep[i] = -1
                    sweep_price[i] = level
                    wick_beyond = level - low_vals[i]
                    sweep_wick_pct[i] = (wick_beyond / level) * 100 if level > 0 else 0.0
                    continue
                # Level broken with body close
                if close_vals[i] < level:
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


def score_sweeps(df: pd.DataFrame, lookback: int = 20) -> list[dict]:
    """Score all recent sweeps by quality and return best-first list.

    Each sweep is scored on 4 criteria:
      1. Sweep depth (wick_pct beyond level) — max 25 pts
      2. Liquidity pool tier — max 25 pts
      3. Recency (bars ago) — max 25 pts
      4. Rejection strength (wick/body ratio) — max 25 pts

    Returns list of sweep dicts sorted by quality_score descending.
    """
    if "sweep" not in df.columns:
        return []

    n = len(df)
    start = max(0, n - lookback)
    sweeps = []

    sweep_vals = df["sweep"].values
    sweep_price_vals = df["sweep_price"].values
    sweep_wick_vals = df["sweep_wick_pct"].values
    high_vals = df["high"].values
    low_vals = df["low"].values
    open_vals = df["open"].values
    close_vals = df["close"].values
    pool_vals = df["liquidity_pool"].values if "liquidity_pool" in df.columns else np.zeros(n)

    for i in range(start, n):
        s = int(sweep_vals[i])
        if s == 0:
            continue

        bars_ago = n - 1 - i
        h = float(high_vals[i])
        l = float(low_vals[i])
        o = float(open_vals[i])
        c = float(close_vals[i])
        level = float(sweep_price_vals[i]) if not np.isnan(sweep_price_vals[i]) else 0
        wick_pct = float(sweep_wick_vals[i]) if not np.isnan(sweep_wick_vals[i]) else 0
        candle_range = h - l if h > l else 1e-10

        # 1. Sweep depth score (0-25): how far past the level
        depth_score = min(25, wick_pct * 50)  # 0.5% wick_pct = max score

        # 2. Tier score (0-25): pool tier (equal levels > pools > single swing)
        #    Check if this level has equal highs/lows (strongest liquidity)
        pool_at = int(pool_vals[i]) if i < len(pool_vals) else 0
        if "equal_highs" in df.columns or "equal_lows" in df.columns:
            eq_h = bool(df["equal_highs"].values[i]) if "equal_highs" in df.columns and i < n else False
            eq_l = bool(df["equal_lows"].values[i]) if "equal_lows" in df.columns and i < n else False
            if eq_h or eq_l:
                tier_score = 25  # Tier 1: equal levels
            elif pool_at != 0:
                tier_score = 18  # Tier 2: liquidity pool
            else:
                tier_score = 10  # Tier 3: single swing
        else:
            tier_score = 15 if pool_at != 0 else 10

        # 3. Recency score (0-25): newer = better
        recency_score = max(0, 25 - bars_ago * (25 / lookback))

        # 4. Rejection score (0-25): wick vs body ratio
        if s == 1:  # buyside sweep — upper wick is the rejection
            rejection_wick = h - max(o, c)
        else:  # sellside sweep — lower wick is the rejection
            rejection_wick = min(o, c) - l
        rejection_ratio = rejection_wick / candle_range
        rejection_score = min(25, rejection_ratio * 50)  # 50% wick ratio = max

        quality_score = round(depth_score + tier_score + recency_score + rejection_score, 1)

        sweeps.append({
            "bar_index": i,
            "direction": s,
            "level": level,
            "bars_ago": bars_ago,
            "wick_pct": wick_pct,
            "rejection_ratio": round(rejection_ratio, 3),
            "quality_score": quality_score,
            "depth_score": round(depth_score, 1),
            "tier_score": round(tier_score, 1),
            "recency_score": round(recency_score, 1),
            "rejection_score": round(rejection_score, 1),
            "candle_high": h,
            "candle_low": l,
            "candle_open": o,
            "candle_close": c,
        })

    # Sort by quality score descending
    sweeps.sort(key=lambda x: -x["quality_score"])

    if sweeps:
        logger.debug("Sweep scores: best=%.1f (%d sweeps in %d bars)",
                      sweeps[0]["quality_score"], len(sweeps), lookback)

    return sweeps


def best_sweep(df: pd.DataFrame, direction: int = 0, lookback: int = 20) -> dict | None:
    """Get the single best quality sweep, optionally filtered by direction.

    Args:
        direction: 0=any, 1=buyside, -1=sellside
    """
    scored = score_sweeps(df, lookback)
    if direction != 0:
        scored = [s for s in scored if s["direction"] == direction]
    return scored[0] if scored else None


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

    # Collect swing highs and swing lows (positional indices to avoid duplicate index issues)
    sh_vals = df["swing_high"].values
    sl_vals = df["swing_low"].values
    high_vals = df["high"].values
    low_vals = df["low"].values

    sh_prices = [(i, float(high_vals[i])) for i in range(len(df)) if sh_vals[i]]
    sl_prices = [(i, float(low_vals[i])) for i in range(len(df)) if sl_vals[i]]

    # Group swing highs by proximity
    _mark_equal_levels(sh_prices, equal_highs, eq_level, tolerance_pct)
    _mark_equal_levels(sl_prices, equal_lows, eq_level, tolerance_pct)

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
    points: list[tuple],
    out_array: np.ndarray,
    level_array: np.ndarray,
    tolerance_pct: float,
) -> None:
    """Group swing points by proximity and mark equal levels."""
    if len(points) < 2:
        return

    for i in range(len(points)):
        pos_idx = points[i][0]  # already positional int index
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
            out_array[pos_idx] = True
            avg_price = np.mean([points[k][1] for k in cluster])
            level_array[pos_idx] = avg_price
