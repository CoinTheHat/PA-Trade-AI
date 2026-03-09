"""
Failure Swing detector module.

ALFA CRYPTO Failure Swing konsepti:
- Fiyat yeni tepe/dip yapamaz (önceki swing'i kıramaz)
- Ardından MSB (Market Structure Break) oluşur
- İki zone oluşur: OB (failure swing noktası) ve MB (failed leg mumları)
- Trend güçlüyse fiyat OB'ye ulaşamaz, MB'den döner

Bullish Failure Swing: LL → LH → HL (failure swing) → MSB yukarı
  OB = HL noktasındaki mumlar (demand) → ana entry
  MB = LL'den LH'ye rally mumları (failed leg) → güçlü trend entry

Bearish Failure Swing: HH → HL → LH (failure swing) → MSB aşağı
  OB = LH noktasındaki mumlar (supply) → ana entry
  MB = HH'den HL'ye drop mumları (failed leg) → güçlü trend entry
"""

import numpy as np
import pandas as pd

from core.utils import validate_ohlcv, get_logger
from strategies.base_strategy import calc_atr

logger = get_logger(__name__)


def detect_failure_swings(
    df: pd.DataFrame,
    lookback: int = 80,
) -> list[dict]:
    """Detect Failure Swing zones with OB + MB dual-zone.

    Scans for swing points where price failed to make a new extreme,
    followed by a structure break (BOS/CHoCH) confirming the reversal.

    Returns list of Failure Swing zone dicts:
        {direction, top, bottom (OB zone), mb_top, mb_bottom (MB zone),
         fs_level, prev_swing, intermediate_swing, msb_level, msb_type,
         age, strength}

    OB = failure swing noktası (primary entry)
    MB = failed leg mumları (alternative entry when trend is strong)
    """
    validate_ohlcv(df)

    if len(df) < 30:
        return []

    from core.market_structure import get_swing_levels

    atr = calc_atr(df, 14)
    if atr <= 0:
        return []

    swings = get_swing_levels(df, lookback=lookback)
    highs = swings.get("swing_highs", [])  # [(idx, price), ...]
    lows = swings.get("swing_lows", [])

    current_price = float(df["close"].iloc[-1])
    n = len(df)

    # Need BOS/CHoCH data
    bos_vals = df["bos"].values if "bos" in df.columns else np.zeros(n)
    choch_vals = df["choch"].values if "choch" in df.columns else np.zeros(n)
    bos_level_vals = df["bos_level"].values if "bos_level" in df.columns else np.full(n, np.nan)
    choch_level_vals = df["choch_level"].values if "choch_level" in df.columns else np.full(n, np.nan)

    zones = []

    high = df["high"].values
    low = df["low"].values

    # ── Bearish Failure Swing: HH → HL → LH (failure swing) → MSB down ──
    # OB = LH noktası (supply), MB = HH→HL drop mumları (failed leg)
    if len(highs) >= 2:
        for i in range(1, len(highs)):
            prev_idx, prev_price = highs[i - 1]  # HH
            curr_idx, curr_price = highs[i]       # LH (failure swing)

            # Lower high: current swing high < previous swing high
            if curr_price >= prev_price:
                continue

            # Find intermediate swing low (HL) between HH and LH
            intermediate = None
            for sl_idx, sl_price in lows:
                if prev_idx < sl_idx < curr_idx:
                    if intermediate is None or sl_price < intermediate[1]:
                        intermediate = (sl_idx, sl_price)

            # Look for bearish BOS/CHoCH AFTER the failure swing
            msb_found = False
            msb_type = ""
            msb_level = 0.0
            msb_idx = 0

            for j in range(curr_idx + 1, min(curr_idx + lookback, n)):
                if int(bos_vals[j]) == -1:
                    msb_found = True
                    msb_type = "bos"
                    msb_level = float(bos_level_vals[j]) if not np.isnan(bos_level_vals[j]) else float(low[j])
                    msb_idx = j
                    break
                if int(choch_vals[j]) == -1:
                    msb_found = True
                    msb_type = "choch"
                    msb_level = float(choch_level_vals[j]) if not np.isnan(choch_level_vals[j]) else float(low[j])
                    msb_idx = j
                    break

            if not msb_found:
                continue

            age = n - 1 - msb_idx

            if age > lookback:
                continue

            # OB zone: candles at failure swing point (LH) = supply
            ob_start = max(0, curr_idx - 1)
            ob_end = min(n - 1, curr_idx + 1)
            ob_top = float(np.max(high[ob_start:ob_end + 1]))
            ob_bottom = float(np.min(low[ob_start:ob_end + 1]))

            # MB zone: candles of the failed leg (near HL, drop candles)
            mb_top = 0.0
            mb_bottom = 0.0
            int_swing_price = 0.0
            if intermediate:
                int_idx = intermediate[0]
                int_swing_price = intermediate[1]
                mb_start = max(0, int_idx - 1)
                mb_end = min(n - 1, int_idx + 1)
                mb_top = float(np.max(high[mb_start:mb_end + 1]))
                mb_bottom = float(np.min(low[mb_start:mb_end + 1]))

            # Min strength: failure swing must be at least 1.0 ATR
            strength = abs(prev_price - curr_price) / atr
            if strength < 1.0:
                continue

            # Price proximity: near OB or MB (tightened from 1.5 ATR to 0.5 ATR)
            near_ob = ob_bottom - atr * 0.3 <= current_price <= ob_top + atr * 0.5
            near_mb = mb_top > 0 and mb_bottom - atr * 0.3 <= current_price <= mb_top + atr * 0.5
            if not near_ob and not near_mb:
                continue

            zones.append({
                "direction": -1,
                "top": ob_top,
                "bottom": ob_bottom,
                "mb_top": mb_top,
                "mb_bottom": mb_bottom,
                "fs_level": curr_price,
                "prev_swing": prev_price,
                "intermediate_swing": int_swing_price,
                "msb_level": msb_level,
                "msb_type": msb_type,
                "age": age,
                "strength": strength,
            })

    # ── Bullish Failure Swing: LL → LH → HL (failure swing) → MSB up ──
    # OB = HL noktası (demand), MB = LL→LH rally mumları (failed leg)
    if len(lows) >= 2:
        for i in range(1, len(lows)):
            prev_idx, prev_price = lows[i - 1]  # LL
            curr_idx, curr_price = lows[i]       # HL (failure swing)

            # Higher low: current swing low > previous swing low
            if curr_price <= prev_price:
                continue

            # Find intermediate swing high (LH) between LL and HL
            intermediate = None
            for sh_idx, sh_price in highs:
                if prev_idx < sh_idx < curr_idx:
                    if intermediate is None or sh_price > intermediate[1]:
                        intermediate = (sh_idx, sh_price)

            # Look for bullish BOS/CHoCH AFTER the failure swing
            msb_found = False
            msb_type = ""
            msb_level = 0.0
            msb_idx = 0

            for j in range(curr_idx + 1, min(curr_idx + lookback, n)):
                if int(bos_vals[j]) == 1:
                    msb_found = True
                    msb_type = "bos"
                    msb_level = float(bos_level_vals[j]) if not np.isnan(bos_level_vals[j]) else float(high[j])
                    msb_idx = j
                    break
                if int(choch_vals[j]) == 1:
                    msb_found = True
                    msb_type = "choch"
                    msb_level = float(choch_level_vals[j]) if not np.isnan(choch_level_vals[j]) else float(high[j])
                    msb_idx = j
                    break

            if not msb_found:
                continue

            age = n - 1 - msb_idx

            if age > lookback:
                continue

            # OB zone: candles at failure swing point (HL) = demand
            ob_start = max(0, curr_idx - 1)
            ob_end = min(n - 1, curr_idx + 1)
            ob_top = float(np.max(high[ob_start:ob_end + 1]))
            ob_bottom = float(np.min(low[ob_start:ob_end + 1]))

            # MB zone: candles of the failed leg (near LH, rally candles)
            mb_top = 0.0
            mb_bottom = 0.0
            int_swing_price = 0.0
            if intermediate:
                int_idx = intermediate[0]
                int_swing_price = intermediate[1]
                mb_start = max(0, int_idx - 1)
                mb_end = min(n - 1, int_idx + 1)
                mb_top = float(np.max(high[mb_start:mb_end + 1]))
                mb_bottom = float(np.min(low[mb_start:mb_end + 1]))

            # Min strength: failure swing must be at least 1.0 ATR
            strength = abs(curr_price - prev_price) / atr
            if strength < 1.0:
                continue

            # Price proximity: near OB or MB (tightened from 1.5 ATR to 0.5 ATR)
            near_ob = ob_bottom - atr * 0.5 <= current_price <= ob_top + atr * 0.3
            near_mb = mb_top > 0 and mb_bottom - atr * 0.5 <= current_price <= mb_top + atr * 0.3
            if not near_ob and not near_mb:
                continue

            zones.append({
                "direction": 1,
                "top": ob_top,
                "bottom": ob_bottom,
                "mb_top": mb_top,
                "mb_bottom": mb_bottom,
                "fs_level": curr_price,
                "prev_swing": prev_price,
                "intermediate_swing": int_swing_price,
                "msb_level": msb_level,
                "msb_type": msb_type,
                "age": age,
                "strength": strength,
            })

    # Sort by recency, deduplicate by proximity
    zones.sort(key=lambda x: x["age"])
    zones = _deduplicate_fs(zones, atr)

    logger.debug("Failure Swing zones detected: %d (lookback=%d)", len(zones), lookback)
    return zones[:3]


def _deduplicate_fs(zones: list[dict], atr: float) -> list[dict]:
    """Remove near-duplicate failure swing zones."""
    if not zones:
        return zones
    result = [zones[0]]
    for z in zones[1:]:
        duplicate = False
        for r in result:
            if z["direction"] != r["direction"]:
                continue
            overlap = min(z["top"], r["top"]) - max(z["bottom"], r["bottom"])
            if overlap > 0 and overlap > atr * 0.3:
                duplicate = True
                break
        if not duplicate:
            result.append(z)
    return result


def get_active_failure_swings(df: pd.DataFrame, lookback: int = 80) -> list[dict]:
    """PA Engine-compatible wrapper."""
    return detect_failure_swings(df, lookback=lookback)
