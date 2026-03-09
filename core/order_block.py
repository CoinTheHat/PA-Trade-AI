"""
Order Block detection module.
ICT methodology — OB = last opposite candle before BOS/CHoCH impulse.
"""

import pandas as pd
import numpy as np

from core.utils import validate_ohlcv, get_logger

logger = get_logger(__name__)


def detect_order_blocks(
    df: pd.DataFrame,
    swing_length: int = 5,
) -> pd.DataFrame:
    """Detect Order Blocks — ICT methodology (BOS/CHoCH based).

    ICT definition: the last opposite-direction candle before an impulse
    move that causes a Break of Structure (BOS) or Change of Character (CHoCH).

    Algorithm:
    1. Get BOS/CHoCH events from smc (cached via market_structure)
    2. For each event at swing bar i (broken at broken_bar):
       - Bullish: find swing LOW between i..broken_bar (impulse origin),
         then last bearish candle at/before origin = Bullish OB
       - Bearish: find swing HIGH between i..broken_bar (impulse origin),
         then last bullish candle at/before origin = Bearish OB
    3. Zone = candle body: top=max(open,close), bottom=min(open,close)
    4. Quality scoring: displacement(35%), FVG(25%), body_ratio(20%), volume(20%)

    Adds columns:
        ob (int): 1=bullish, -1=bearish, 0=none
        ob_top (float): upper boundary (candle body top)
        ob_bottom (float): lower boundary (candle body bottom)
        ob_volume (float): volume at the OB candle
        ob_strength (float): quality score 0.0-1.0
    """
    validate_ohlcv(df)

    n = len(df)

    if n < swing_length * 2 + 5:
        df["ob"] = 0
        df["ob_top"] = np.nan
        df["ob_bottom"] = np.nan
        df["ob_volume"] = np.nan
        df["ob_strength"] = np.nan
        df["ob_broken_bar"] = -1
        if "ob_mitigated" not in df.columns:
            df["ob_mitigated"] = False
        return df

    high = df["high"].values
    low = df["low"].values
    close = df["close"].values
    open_ = df["open"].values
    vol = df.get("volume", pd.Series(np.zeros(n))).values

    ob_series = np.zeros(n, dtype=int)
    top_series = np.full(n, np.nan)
    bot_series = np.full(n, np.nan)
    vol_series = np.full(n, np.nan)
    broken_bar_series = np.full(n, -1, dtype=int)  # store broken_bar for touch counter

    if "ob_mitigated" not in df.columns:
        df["ob_mitigated"] = False

    # ── Get BOS/CHoCH and swing data from market structure (cached) ──
    from core.market_structure import _get_bos_choch_result, _get_swing_result

    bos_choch = _get_bos_choch_result(df, swing_length, close_break=True)
    swing_hl = _get_swing_result(df, swing_length)

    bos_vals = bos_choch["BOS"].values if "BOS" in bos_choch.columns else np.full(n, np.nan)
    choch_vals = bos_choch["CHOCH"].values if "CHOCH" in bos_choch.columns else np.full(n, np.nan)
    broken_idx_vals = bos_choch["BrokenIndex"].values if "BrokenIndex" in bos_choch.columns else np.full(n, np.nan)

    swing_vals = swing_hl["HighLow"].values if "HighLow" in swing_hl.columns else np.full(n, np.nan)

    # ── Process each BOS/CHoCH event ─────────────────────────────────
    for i in range(n):
        bos_dir = None if np.isnan(bos_vals[i]) else int(bos_vals[i])
        choch_dir = None if np.isnan(choch_vals[i]) else int(choch_vals[i])

        if bos_dir is None and choch_dir is None:
            continue

        direction = bos_dir if bos_dir is not None else choch_dir

        if np.isnan(broken_idx_vals[i]):
            continue
        broken_bar = int(broken_idx_vals[i])

        if broken_bar <= i or broken_bar >= n:
            continue

        # ── Find impulse origin ──────────────────────────────────────
        search_start = i + 1
        search_end = broken_bar  # exclusive

        if search_start >= search_end:
            continue

        ob_bar = None

        if direction == 1:
            # Bullish BOS: swing HIGH at i broken upward at broken_bar.
            # Impulse origin = swing LOW between i and broken_bar.
            # OB = last bearish candle (close < open) at/before origin.
            origin_bar = None
            for j in range(search_end - 1, search_start - 1, -1):
                if swing_vals[j] == -1:
                    origin_bar = j
                    break
            if origin_bar is None:
                origin_bar = search_start + int(np.argmin(low[search_start:search_end]))

            scan_limit = max(origin_bar - 8, i)
            for j in range(origin_bar, scan_limit - 1, -1):
                if close[j] < open_[j]:
                    ob_bar = j
                    break

        else:
            # Bearish BOS: swing LOW at i broken downward at broken_bar.
            # Impulse origin = swing HIGH between i and broken_bar.
            # OB = last bullish candle (close > open) at/before origin.
            origin_bar = None
            for j in range(search_end - 1, search_start - 1, -1):
                if swing_vals[j] == 1:
                    origin_bar = j
                    break
            if origin_bar is None:
                origin_bar = search_start + int(np.argmax(high[search_start:search_end]))

            scan_limit = max(origin_bar - 8, i)
            for j in range(origin_bar, scan_limit - 1, -1):
                if close[j] > open_[j]:
                    ob_bar = j
                    break

        if ob_bar is None:
            continue

        # Deduplication: first event wins
        if ob_series[ob_bar] != 0:
            continue

        # Zone = candle body
        ob_series[ob_bar] = direction
        top_series[ob_bar] = max(open_[ob_bar], close[ob_bar])
        bot_series[ob_bar] = min(open_[ob_bar], close[ob_bar])
        vol_series[ob_bar] = vol[ob_bar]
        broken_bar_series[ob_bar] = broken_bar

    # ── ATR for quality scoring ──────────────────────────────────────
    prev_close = np.roll(close, 1)
    prev_close[0] = close[0]
    tr = np.maximum(high - low,
                    np.maximum(np.abs(high - prev_close),
                               np.abs(low - prev_close)))
    atr = np.full(n, np.nan)
    for i in range(n):
        start = max(0, i - 13)
        atr[i] = np.mean(tr[start:i + 1])

    # ── OB Quality Score (0.0 - 1.0) ────────────────────────────────
    # Factors: displacement (35%), FVG (25%), body ratio (20%), volume (20%)
    str_series = np.full(n, np.nan)

    for i in range(n):
        if ob_series[i] == 0:
            continue

        score = 0.0
        ob_dir = ob_series[i]
        ob_atr = atr[i] if not np.isnan(atr[i]) and atr[i] > 0 else 1.0

        # ── 1) Displacement (0-0.35): impulse AFTER OB candle ────────
        max_disp = 0.0
        for j in range(i + 1, min(i + 10, n)):
            if ob_dir == 1:
                move = high[j] - top_series[i]
            else:
                move = bot_series[i] - low[j]
            if move > max_disp:
                max_disp = move

        disp_ratio = min(max_disp / (ob_atr * 1.5), 1.0) if ob_atr > 0 else 0
        score += disp_ratio * 0.35

        # ── 2) FVG formation (0-0.25): gap in next 5 candles ─────────
        fvg_found = False
        for j in range(i + 1, min(i + 6, n - 1)):
            if ob_dir == 1:
                if j + 1 < n and low[j + 1] > high[j - 1]:
                    fvg_found = True
                    break
            else:
                if j + 1 < n and high[j + 1] < low[j - 1]:
                    fvg_found = True
                    break
        score += 0.25 if fvg_found else 0.0

        # ── 3) Body ratio (0-0.20): strong candle body ───────────────
        candle_range = high[i] - low[i]
        candle_body = abs(close[i] - open_[i])
        if candle_range > 0:
            body_ratio = candle_body / candle_range
            score += min(body_ratio / 0.6, 1.0) * 0.20
        else:
            score += 0.10

        # ── 4) Volume spike (0-0.20): how much above average ─────────
        v_start = max(0, i - 20)
        avg_vol = np.mean(vol[v_start:i]) if i > v_start else vol[i]  # exclude OB candle
        if avg_vol > 0 and vol[i] > 0:
            vol_ratio = vol[i] / avg_vol
            score += min(vol_ratio / 2.0, 1.0) * 0.20
        else:
            score += 0.05

        # ── Width penalty: penalize if zone wider than 1.5x ATR ──────
        ob_width = top_series[i] - bot_series[i]
        if ob_width > ob_atr * 1.5:
            penalty = min((ob_width / ob_atr - 1.5) * 0.15, 0.30)
            score = max(0.0, score - penalty)

        str_series[i] = round(score, 3)

    df["ob"] = pd.Series(ob_series, index=df.index)
    df["ob_top"] = pd.Series(top_series, index=df.index)
    df["ob_bottom"] = pd.Series(bot_series, index=df.index)
    df["ob_volume"] = pd.Series(vol_series, index=df.index)
    df["ob_strength"] = pd.Series(str_series, index=df.index)
    df["ob_broken_bar"] = pd.Series(broken_bar_series, index=df.index)

    logger.debug(
        "ICT OBs (BOS/CHoCH): %d bullish, %d bearish",
        (df["ob"] == 1).sum(),
        (df["ob"] == -1).sum(),
    )
    return df


def check_ob_mitigation(df: pd.DataFrame) -> pd.DataFrame:
    """Check whether each Order Block has been mitigated (close-based, ICT).

    ICT rule: close-based mitigation.
    - Bullish OB mitigated when any bar's CLOSE penetrates below OB bottom
    - Bearish OB mitigated when any bar's CLOSE penetrates above OB top

    Adds columns:
        ob_mitigated (bool): True if price close has passed through the OB zone
    """
    if "ob" not in df.columns:
        detect_order_blocks(df)

    n = len(df)
    mitigated = np.zeros(n, dtype=bool)
    active_obs = []   # (index, direction, top, bottom)
    new_obs_this_bar = []

    ob_vals = df["ob"].values
    ob_top_vals = df["ob_top"].values
    ob_bottom_vals = df["ob_bottom"].values
    close_vals = df["close"].values

    for i in range(n):
        # Add OBs registered in the PREVIOUS bar (avoid self-mitigation)
        active_obs.extend(new_obs_this_bar)
        new_obs_this_bar = []

        if ob_vals[i] != 0:
            new_obs_this_bar.append(
                (i, ob_vals[i], ob_top_vals[i], ob_bottom_vals[i])
            )

        remaining = []
        for idx, direction, top, bottom in active_obs:
            if direction == 1:   # Bullish OB: mitigated when close below bottom
                if close_vals[i] < bottom:
                    mitigated[idx] = True
                    continue
            else:                # Bearish OB: mitigated when close above top
                if close_vals[i] > top:
                    mitigated[idx] = True
                    continue
            remaining.append((idx, direction, top, bottom))
        active_obs = remaining

    df["ob_mitigated"] = mitigated
    return df


def get_active_obs(df: pd.DataFrame, lookback: int = 150,
                    min_quality: float = 0.25,
                    show_last: int = 7) -> list[dict]:
    """Return list of unmitigated Order Blocks within lookback, sorted by strength.

    Show Last N: keeps the last `show_last` unmitigated OBs of EACH direction
    (bull + bear separately). Default show_last=7 means up to 7 bull + 7 bear = 14 total.

    Touch counting starts from broken_bar+1 (after BOS confirmation), NOT from
    ob_bar, to avoid counting impulse bars as touches.

    Args:
        min_quality: minimum ob_strength to include (0.0-1.0). Default 0.25
                     filters out OBs with no displacement / poor body ratio.
        show_last: keep last N unmitigated OBs per direction. Default 7.
                   Set to 0 or None to disable (return all).
    """
    if "ob" not in df.columns:
        return []
    if "ob_mitigated" not in df.columns:
        check_ob_mitigation(df)

    start_idx = max(0, len(df) - lookback)
    active = []

    ob_vals = df["ob"].values
    ob_mit_vals = df["ob_mitigated"].values
    ob_top_vals = df["ob_top"].values
    ob_bottom_vals = df["ob_bottom"].values
    ob_volume_vals = df["ob_volume"].values
    ob_strength_vals = df["ob_strength"].values
    ob_broken_bar_vals = df["ob_broken_bar"].values if "ob_broken_bar" in df.columns else None
    high_vals = df["high"].values
    low_vals = df["low"].values
    n = len(df)

    for i in range(start_idx, n):
        if ob_vals[i] != 0 and not ob_mit_vals[i]:
            strength = ob_strength_vals[i]
            vol = ob_volume_vals[i]
            s = float(strength) if not np.isnan(strength) else 0.0

            # Quality filter — skip garbage OBs
            if s < min_quality:
                continue

            top = float(ob_top_vals[i])
            bottom = float(ob_bottom_vals[i])
            direction = int(ob_vals[i])

            # ── Touch counter: how many times price returned to zone ──
            # Start AFTER broken_bar (BOS confirmation) to skip impulse bars
            touches = 0
            if ob_broken_bar_vals is not None and ob_broken_bar_vals[i] >= 0:
                j = int(ob_broken_bar_vals[i]) + 1
            else:
                j = i + 2  # fallback for legacy data without ob_broken_bar
            while j < n:
                bar_h = high_vals[j]
                bar_l = low_vals[j]
                # Bar overlaps with OB zone
                if bar_l <= top and bar_h >= bottom:
                    touches += 1
                    # Skip consecutive touches (count as one visit)
                    while j + 1 < n and low_vals[j + 1] <= top and high_vals[j + 1] >= bottom:
                        j += 1
                j += 1

            # 3+ touches = exhausted zone, skip
            if touches >= 3:
                continue

            active.append(
                {
                    "index": i,
                    "direction": direction,
                    "top": top,
                    "bottom": bottom,
                    "volume": float(vol) if not np.isnan(vol) else 0.0,
                    "strength": s,
                    "age": n - 1 - i,
                    "touches": touches,
                }
            )

    # ── LuxAlgo "Show Last N": keep last N of each direction ──────
    if show_last and show_last > 0:
        # Split by direction, take last N by index (recency)
        bulls = [ob for ob in active if ob["direction"] == 1]
        bears = [ob for ob in active if ob["direction"] == -1]
        # Already in index order (ascending) from the loop above
        bulls = bulls[-show_last:]   # last 7 bull OBs
        bears = bears[-show_last:]   # last 7 bear OBs
        active = bulls + bears

    active.sort(key=lambda x: x["strength"], reverse=True)

    logger.debug("Active OBs: %d (show_last=%s per dir) within lookback=%d",
                 len(active), show_last, lookback)
    return active


def detect_breaker_blocks(
    df: pd.DataFrame, swing_length: int = 5
) -> pd.DataFrame:
    """Detect Breaker Blocks from CHoCH (Change of Character) events.

    Uses the swing candle at the CHoCH level as the breaker zone.
    Zone = candle body (ICT-aligned):
      - Bullish breaker: [min(open,close), max(open,close)]
      - Bearish breaker: [min(open,close), max(open,close)]

    Displacement-based strength: measures how far price moved away
    from the broken level after the CHoCH. More displacement = stronger.

    Adds columns:
        breaker (int): 1=bullish breaker, -1=bearish breaker, 0=none
        breaker_top (float)
        breaker_bottom (float)
        breaker_strength (float): displacement-based strength 0.0-1.0
    """
    validate_ohlcv(df)

    n = len(df)
    if n < swing_length * 2 + 5:
        df["breaker"] = 0
        df["breaker_top"] = np.nan
        df["breaker_bottom"] = np.nan
        df["breaker_strength"] = np.nan
        return df

    # ── Get CHoCH events from smc (reuses cached results) ──
    from core.market_structure import _get_bos_choch_result
    bos_choch = _get_bos_choch_result(df, swing_length, close_break=True)

    choch_vals = bos_choch["CHOCH"].values if "CHOCH" in bos_choch.columns else np.full(n, np.nan)
    level_vals = bos_choch["Level"].values if "Level" in bos_choch.columns else np.full(n, np.nan)
    broken_idx_vals = bos_choch["BrokenIndex"].values if "BrokenIndex" in bos_choch.columns else np.full(n, np.nan)

    high = df["high"].values
    low = df["low"].values
    close = df["close"].values

    # ── Compute ATR for strength scoring ──
    prev_close = np.roll(close, 1)
    prev_close[0] = close[0]
    tr = np.maximum(high - low,
                    np.maximum(np.abs(high - prev_close),
                               np.abs(low - prev_close)))
    atr = np.full(n, np.nan)
    for i in range(n):
        start = max(0, i - 13)
        atr[i] = np.mean(tr[start:i + 1])

    breaker = np.zeros(n, dtype=int)
    breaker_top = np.full(n, np.nan)
    breaker_bottom = np.full(n, np.nan)
    breaker_strength = np.full(n, np.nan)

    for i in range(n):
        if np.isnan(choch_vals[i]):
            continue

        choch_dir = int(choch_vals[i])
        choch_level = level_vals[i]
        broken_bar = int(broken_idx_vals[i]) if not np.isnan(broken_idx_vals[i]) else None

        if broken_bar is None or broken_bar >= n or broken_bar < 0:
            continue

        # ── The swing candle at bar i IS the breaker zone ──
        # smc places the CHoCH row at the swing point bar
        swing_bar = i
        open_val = df["open"].values[swing_bar]
        close_val = close[swing_bar]

        if choch_dir == 1:
            # Bullish CHoCH: swing HIGH broken upward → demand breaker
            b_top = max(open_val, close_val)
            b_bottom = min(open_val, close_val)
            b_dir = 1
        else:
            # Bearish CHoCH: swing LOW broken downward → supply breaker
            b_top = max(open_val, close_val)
            b_bottom = min(open_val, close_val)
            b_dir = -1

        # ── Displacement strength: measure move away after break ──
        local_atr = atr[broken_bar] if not np.isnan(atr[broken_bar]) else 1.0
        max_displacement = 0.0
        scan_end = min(broken_bar + 21, n)

        for j in range(broken_bar, scan_end):
            if b_dir == 1:
                disp = high[j] - choch_level
            else:
                disp = choch_level - low[j]
            if disp > max_displacement:
                max_displacement = disp

        # Normalize: 5 ATR = 1.0 strength, linear scale
        strength = min(max_displacement / (local_atr * 5.0), 1.0) if local_atr > 0 else 0.0

        # Minimum threshold: < 1 ATR displacement = too weak
        if max_displacement < local_atr * 1.0:
            continue

        # Place at broken_bar (confirmation bar) → no look-ahead bias
        breaker[broken_bar] = b_dir
        breaker_top[broken_bar] = b_top
        breaker_bottom[broken_bar] = b_bottom
        breaker_strength[broken_bar] = round(strength, 3)

    df["breaker"] = pd.Series(breaker, index=df.index)
    df["breaker_top"] = pd.Series(breaker_top, index=df.index)
    df["breaker_bottom"] = pd.Series(breaker_bottom, index=df.index)
    df["breaker_strength"] = pd.Series(breaker_strength, index=df.index)

    logger.debug(
        "Breaker Blocks (CHoCH-based): %d bullish, %d bearish",
        (df["breaker"] == 1).sum(),
        (df["breaker"] == -1).sum(),
    )
    return df


def get_active_breakers(df: pd.DataFrame, lookback: int = 100) -> list[dict]:
    """Return list of unmitigated breaker blocks within lookback.

    Mitigation: close-based (ICT-aligned):
      - Bullish breaker: mitigated when close < bottom
      - Bearish breaker: mitigated when close > top

    Touch counting: 3+ touches = exhausted zone.
    """
    if "breaker" not in df.columns:
        detect_breaker_blocks(df)

    n = len(df)
    start_idx = max(0, n - lookback)
    breaker_vals = df["breaker"].values
    breaker_top_vals = df["breaker_top"].values
    breaker_bottom_vals = df["breaker_bottom"].values
    breaker_str_vals = df["breaker_strength"].values if "breaker_strength" in df.columns else np.ones(n)
    close_vals = df["close"].values
    high_vals = df["high"].values
    low_vals = df["low"].values
    active = []

    for i in range(start_idx, n):
        if breaker_vals[i] == 0:
            continue

        top = float(breaker_top_vals[i])
        bottom = float(breaker_bottom_vals[i])
        direction = int(breaker_vals[i])
        strength = float(breaker_str_vals[i]) if not np.isnan(breaker_str_vals[i]) else 0.5

        # ── Close-based mitigation + touch counting (while loop) ──
        mitigated = False
        touches = 0
        j = i + 2  # skip bar right after detection
        while j < n:
            bar_close = close_vals[j]
            bar_h = high_vals[j]
            bar_l = low_vals[j]

            if direction == 1:  # Bullish breaker: mitigated when close below bottom
                if bar_close < bottom:
                    mitigated = True
                    break
            else:  # Bearish breaker: mitigated when close above top
                if bar_close > top:
                    mitigated = True
                    break

            # Touch counting: bar overlaps with zone
            if bar_l <= top and bar_h >= bottom:
                touches += 1
                # Skip consecutive touches (group as one visit)
                while j + 1 < n and low_vals[j + 1] <= top and high_vals[j + 1] >= bottom:
                    j += 1
            j += 1

        if mitigated:
            continue
        if touches >= 3:
            continue

        active.append({
            "index": i,
            "direction": direction,
            "top": top,
            "bottom": bottom,
            "midpoint": float((top + bottom) / 2),
            "strength": strength,
            "age": n - 1 - i,
            "touches": touches,
        })

    # Sort by strength descending (strongest breakers first)
    active.sort(key=lambda x: x["strength"], reverse=True)

    logger.debug("Active Breakers: %d within lookback=%d", len(active), lookback)
    return active
