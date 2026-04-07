"""
Fair Value Gap (FVG) detection and management module.
Wraps smartmoneyconcepts library.
"""

import pandas as pd
import numpy as np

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


def detect_fvg(
    df: pd.DataFrame,
    atr_threshold: float = 0.5,
    join_consecutive: bool = False,
) -> pd.DataFrame:
    """Detect Fair Value Gaps using LuxAlgo Liquidity Voids logic.

    Filters out market noise by requiring the gap size to be greater than
    a percentage (atr_threshold) of the 144-period ATR.

    Bullish FVG: low[i] - high[i-2] > ATR threshold
    Bearish FVG: low[i-2] - high[i] > ATR threshold

    Args:
        atr_threshold: Multiplier for ATR(144). LuxAlgo default is 0.5.
        join_consecutive: Whether to merge consecutive FVGs.
    """
    validate_ohlcv(df)
    n = len(df)
    if n < 3:
        return df

    # We will initialize new columns
    df["fvg"] = 0
    df["fvg_top"] = np.nan
    df["fvg_bottom"] = np.nan
    df["fvg_midpoint"] = np.nan
    df["fvg_gap_pct"] = np.nan
    
    if "fvg_mitigated" not in df.columns:
        df["fvg_mitigated"] = False

    high = df['high'].values
    low = df['low'].values
    close = df['close'].values
    
    # Calculate True Range and 144-period ATR using pandas for simplicity and exactness
    tr = np.maximum(
        high - low,
        np.maximum(
            np.abs(high - np.roll(close, 1)),
            np.abs(low - np.roll(close, 1))
        )
    )
    tr[0] = high[0] - low[0] # Handle first True Range
    atr = pd.Series(tr).rolling(window=144, min_periods=1).mean().values
    
    # LuxAlgo Gap Threshold
    lq_thr = atr * atr_threshold

    fvg_series = np.zeros(n, dtype=int)
    top_series = np.full(n, np.nan)
    bot_series = np.full(n, np.nan)
    
    for i in range(2, n):
        # Bullish FVG
        bullish_gap = low[i] - high[i-2]
        if bullish_gap > lq_thr[i] and low[i] > high[i-2] and close[i-1] > high[i-2]:
            fvg_series[i-1] = 1 # FVG exists ON the middle candle
            top_series[i-1] = low[i]
            bot_series[i-1] = high[i-2]
            
        # Bearish FVG
        bearish_gap = low[i-2] - high[i]
        if bearish_gap > lq_thr[i] and high[i] < low[i-2] and close[i-1] < low[i-2]:
            fvg_series[i-1] = -1
            top_series[i-1] = low[i-2]
            bot_series[i-1] = high[i]

    df["fvg"] = pd.Series(fvg_series, index=df.index)
    df["fvg_top"] = pd.Series(top_series, index=df.index)
    df["fvg_bottom"] = pd.Series(bot_series, index=df.index)
    df["fvg_midpoint"] = pd.Series((top_series + bot_series) / 2, index=df.index)
    
    gap_size = np.abs(top_series - bot_series)
    df["fvg_gap_pct"] = pd.Series((gap_size / close) * 100, index=df.index)

    # Optional: Apply join_consecutive logic if needed 
    # (Leaving it simple for now, as LuxAlgo simply stacks boxes physically on chart)
    
    logger.debug(
        "LuxAlgo FVGs detected (ATR Filtered): %d bullish, %d bearish",
        (df["fvg"] == 1).sum(),
        (df["fvg"] == -1).sum(),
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
        try:
            detect_fvg(df)
        except Exception:
            logger.debug("detect_fvg failed inside check_fvg_mitigation, skipping")
            df["fvg_mitigated"] = False
            df["fvg_mitigation_pct"] = np.nan
            return df

    # Guard: even after detect_fvg, required columns may be missing
    for col in ("fvg", "fvg_top", "fvg_bottom"):
        if col not in df.columns:
            logger.debug("check_fvg_mitigation: '%s' column missing, skipping", col)
            df["fvg_mitigated"] = False
            df["fvg_mitigation_pct"] = np.nan
            return df

    mitigated = np.zeros(len(df), dtype=bool)
    mitigation_pct = np.full(len(df), np.nan)

    # Track active FVGs and check mitigation
    active_fvgs = []  # (index, direction, top, bottom)

    new_fvgs_this_bar = []  # defer registration to avoid self-mitigation

    fvg_vals = df["fvg"].values
    fvg_top_vals = df["fvg_top"].values
    fvg_bottom_vals = df["fvg_bottom"].values
    close_vals = df["close"].values

    for i in range(len(df)):
        # Add FVGs registered in the PREVIOUS bar (avoid off-by-one self-mitigation)
        active_fvgs.extend(new_fvgs_this_bar)
        new_fvgs_this_bar = []

        # Register new FVG (will be checked starting next bar)
        if fvg_vals[i] != 0:
            new_fvgs_this_bar.append(
                (i, fvg_vals[i], fvg_top_vals[i], fvg_bottom_vals[i])
            )

        # Check mitigation for all active FVGs (close-based per ICT theory)
        remaining = []
        for idx, direction, top, bottom in active_fvgs:
            gap_size = top - bottom
            if gap_size == 0:
                mitigated[idx] = True
                mitigation_pct[idx] = 1.0
                continue

            if direction == 1:  # Bullish FVG - mitigated when price closes below top
                fill = top - close_vals[i]
                pct = min(fill / gap_size, 1.0) if gap_size > 0 else 0.0
            else:  # Bearish FVG - mitigated when price closes above bottom
                fill = close_vals[i] - bottom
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

        # Age out stale FVGs (O(N^2) protection)
        active_fvgs = [f for f in remaining if i - f[0] < 200]

    df["fvg_mitigated"] = mitigated
    df["fvg_mitigation_pct"] = mitigation_pct

    return df


def get_active_fvgs(df: pd.DataFrame, lookback: int = 100) -> list[dict]:
    """Return list of unmitigated FVG zones within the last lookback candles.

    Returns list of dicts sorted by proximity to current price (closest first):
        {index, direction, top, bottom, midpoint, gap_pct, age, mitigation_pct}
    """
    if len(df) == 0:
        return []

    if "fvg_mitigation_pct" not in df.columns:
        check_fvg_mitigation(df)

    close_vals = df["close"].values
    current_price = close_vals[-1]
    start_idx = max(0, len(df) - lookback)
    active = []

    fvg_vals = df["fvg"].values
    fvg_mit_vals = df["fvg_mitigated"].values
    fvg_top_vals = df["fvg_top"].values
    fvg_bottom_vals = df["fvg_bottom"].values
    fvg_gap_pct_vals = df["fvg_gap_pct"].values
    fvg_mit_pct_vals = df["fvg_mitigation_pct"].values
    n = len(df)

    for i in range(start_idx, n):
        if fvg_vals[i] != 0 and not fvg_mit_vals[i]:
            top = fvg_top_vals[i]
            bottom = fvg_bottom_vals[i]
            midpoint = (top + bottom) / 2
            age = n - 1 - i
            mit_pct = fvg_mit_pct_vals[i]
            gap_pct = fvg_gap_pct_vals[i]

            active.append(
                {
                    "index": i,
                    "direction": int(fvg_vals[i]),
                    "top": float(top),
                    "bottom": float(bottom),
                    "midpoint": float(midpoint),
                    "gap_pct": float(gap_pct) if not np.isnan(gap_pct) else 0.0,
                    "age": age,
                    "mitigation_pct": float(mit_pct) if not np.isnan(mit_pct) else 0.0,
                }
            )

    # Sort by proximity to current price
    active.sort(key=lambda x: abs(x["midpoint"] - current_price))

    logger.debug("Active FVGs: %d within lookback=%d", len(active), lookback)
    return active


# ── IFVG (Inversion Fair Value Gap) Detection ──────────────────────


def detect_ifvg(df: pd.DataFrame, min_atr_mult: float = 0.25,
                min_penetration_atr: float = 0.0) -> pd.DataFrame:
    """Detect Inversion Fair Value Gaps.

    An IFVG is a standard FVG that has been **invalidated** by price closing
    through it.  The zone flips polarity:
      - Bullish FVG (support) closed below  →  Bearish IFVG (resistance / short zone)
      - Bearish FVG (resistance) closed above →  Bullish IFVG (support / long zone)

    Requires ``detect_fvg()`` to have run first (uses fvg/fvg_top/fvg_bottom).

    Args:
        min_penetration_atr: Minimum penetration beyond FVG edge in ATR units.
            0.0 = any close beyond edge counts (legacy).
            0.3 = close must exceed edge by 0.3*ATR to confirm real break.

    Adds columns:
        ifvg       (int):   1 = bullish IFVG (long), -1 = bearish IFVG (short), 0 = none
        ifvg_top   (float): top of the inverted zone (same as original FVG)
        ifvg_bottom(float): bottom of the inverted zone
        ifvg_inv_bar (int): bar index where inversion happened
    """
    n = len(df)

    # Ensure FVG columns exist
    for col in ("fvg", "fvg_top", "fvg_bottom"):
        if col not in df.columns:
            df["ifvg"] = 0
            df["ifvg_top"] = np.nan
            df["ifvg_bottom"] = np.nan
            df["ifvg_inv_bar"] = 0
            return df

    fvg_vals = df["fvg"].values
    fvg_top = df["fvg_top"].values
    fvg_bot = df["fvg_bottom"].values
    close = df["close"].values
    high = df["high"].values
    low = df["low"].values

    # ATR for min-size filter
    prev_close = np.roll(close, 1)
    prev_close[0] = close[0]
    tr = np.maximum(high - low,
                    np.maximum(np.abs(high - prev_close),
                               np.abs(low - prev_close)))
    atr = pd.Series(tr).rolling(window=14, min_periods=1).mean().values

    ifvg = np.zeros(n, dtype=int)
    ifvg_top_arr = np.full(n, np.nan)
    ifvg_bot_arr = np.full(n, np.nan)
    ifvg_inv_bar = np.zeros(n, dtype=int)

    # Track active FVGs waiting for inversion
    # (fvg_index, direction, top, bottom)
    active = []
    new_this_bar = []

    for i in range(n):
        # Add FVGs from previous bar (avoid self-inversion)
        active.extend(new_this_bar)
        new_this_bar = []

        # Register new FVG
        if fvg_vals[i] != 0 and not np.isnan(fvg_top[i]):
            gap_size = abs(fvg_top[i] - fvg_bot[i])
            if gap_size >= atr[i] * min_atr_mult:
                new_this_bar.append((i, int(fvg_vals[i]), fvg_top[i], fvg_bot[i]))

        # Check inversion for active FVGs
        remaining = []
        for idx, direction, top, bottom in active:
            if direction == 1:
                # Bullish FVG → becomes Bearish IFVG when close < bottom
                penetration = bottom - close[i]
                if close[i] < bottom and penetration >= min_penetration_atr * atr[i]:
                    # INVERTED! Bullish FVG → Bearish IFVG (short zone)
                    ifvg[idx] = -1  # short zone
                    ifvg_top_arr[idx] = top
                    ifvg_bot_arr[idx] = bottom
                    ifvg_inv_bar[idx] = i
                    continue  # consumed, don't track anymore
            else:
                # Bearish FVG → becomes Bullish IFVG when close > top
                penetration = close[i] - top
                if close[i] > top and penetration >= min_penetration_atr * atr[i]:
                    # INVERTED! Bearish FVG → Bullish IFVG (long zone)
                    ifvg[idx] = 1  # long zone
                    ifvg_top_arr[idx] = top
                    ifvg_bot_arr[idx] = bottom
                    ifvg_inv_bar[idx] = i
                    continue

            # Age out after 200 bars
            if i - idx < 200:
                remaining.append((idx, direction, top, bottom))

        active = remaining

    df["ifvg"] = ifvg
    df["ifvg_top"] = ifvg_top_arr
    df["ifvg_bottom"] = ifvg_bot_arr
    df["ifvg_inv_bar"] = ifvg_inv_bar

    bull_cnt = (ifvg == 1).sum()
    bear_cnt = (ifvg == -1).sum()
    logger.debug("IFVGs detected: %d bullish, %d bearish", bull_cnt, bear_cnt)

    return df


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
                a["confluence_score"] += 1
                b["confluence_score"] += 1

    # Cap confluence scores
    for fvg in all_fvgs:
        fvg["confluence_score"] = min(fvg["confluence_score"], float(len(dataframes)))

    all_fvgs.sort(key=lambda x: x["confluence_score"], reverse=True)

    logger.debug("Multi-TF FVGs: %d total across %d timeframes", len(all_fvgs), len(dataframes))
    return all_fvgs


# ── Cascade Failure Detection ────────────────────────────────────


def check_cascade_failure(
    df_dict: dict[str, pd.DataFrame],
    direction: int,
    tf_order: list[str] | None = None,
) -> dict:
    """Check if FVGs failed in cascade across timeframes.

    Transcript: "1F basarisiz oldu -> 15F basarisiz oldu ->
     low ve sell side yani ic yapidaki itki basarisiz oldu"

    A FVG "fails" when it is fully filled AND price continues
    in the opposite direction (no bounce).

    Args:
        df_dict: {"15m": df, "1h": df, "4h": df}
        direction: 1 (check bullish FVG failures) or -1 (check bearish)
        tf_order: TF order from LTF to HTF. Default: ["15m", "1h", "4h"]

    Returns:
        {
            'has_cascade': bool,
            'failed_tfs': list[str],
            'cascade_direction': int,
            'confidence': float,  # 0-1
        }
    """
    if tf_order is None:
        tf_order = ["15m", "1h", "4h"]

    failed_tfs: list[str] = []

    for tf in tf_order:
        df = df_dict.get(tf)
        if df is None or "fvg" not in df.columns or "fvg_mitigated" not in df.columns:
            continue

        fvg_vals = df["fvg"].values
        fvg_mit = df["fvg_mitigated"].values
        close_vals = df["close"].values
        n = len(df)

        # Check recent FVGs (last 50 bars) in the given direction
        recent_fails = 0
        recent_total = 0
        lookback = min(50, n)

        for i in range(n - lookback, n):
            if int(fvg_vals[i]) != direction:
                continue
            recent_total += 1
            if not fvg_mit[i]:
                continue
            # FVG was mitigated — did price bounce or continue through?
            # Check 5 bars after mitigation for continuation
            check_end = min(n, i + 10)
            if check_end <= i + 1:
                continue
            if direction == 1:  # Bullish FVG filled — did price keep dropping?
                post_close = close_vals[i + 1:check_end]
                if len(post_close) > 0 and float(np.min(post_close)) < float(close_vals[i]) * 0.998:
                    recent_fails += 1
            else:  # Bearish FVG filled — did price keep rising?
                post_close = close_vals[i + 1:check_end]
                if len(post_close) > 0 and float(np.max(post_close)) > float(close_vals[i]) * 1.002:
                    recent_fails += 1

        if recent_total > 0 and recent_fails / recent_total >= 0.5:
            failed_tfs.append(tf)

    has_cascade = len(failed_tfs) >= 2
    confidence = len(failed_tfs) / len(tf_order) if tf_order else 0.0

    if has_cascade:
        logger.debug("Cascade failure detected: direction=%d, failed_tfs=%s, confidence=%.2f",
                     direction, failed_tfs, confidence)

    return {
        "has_cascade": has_cascade,
        "failed_tfs": failed_tfs,
        "cascade_direction": direction,
        "confidence": confidence,
    }
