"""
Failure Swing detector module.

ALFA CRYPTO Failure Swing konsepti:
- Fiyat yeni tepe/dip yapamaz (önceki swing'i kıramaz)
- Ardından MSB (Market Structure Break) oluşur
- Failure Swing noktası ile MSB seviyesi arasında Mitigation Block oluşur
- Entry: MSB sonrası pullback'te veya Mitigation Block testinde

Bullish Failure Swing:
1. Downtrend'te fiyat yeni bir lower low yapamaz (higher low oluşur)
2. Sonra yukarı BOS/CHoCH ile trend değişir
3. Higher low bölgesi Mitigation Block olur → long entry

Bearish Failure Swing:
1. Uptrend'te fiyat yeni bir higher high yapamaz (lower high oluşur)
2. Sonra aşağı BOS/CHoCH ile trend değişir
3. Lower high bölgesi Mitigation Block olur → short entry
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
    """Detect Failure Swing zones.

    Scans for swing points where price failed to make a new extreme,
    followed by a structure break (BOS/CHoCH) confirming the reversal.

    Returns list of Failure Swing zone dicts:
        {direction, top, bottom, fs_level, msb_level, msb_type, age, strength}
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

    # ── Bearish Failure Swing: Lower High then bearish MSB ──
    # Need at least 2 swing highs to compare
    if len(highs) >= 2:
        for i in range(1, len(highs)):
            prev_idx, prev_price = highs[i - 1]
            curr_idx, curr_price = highs[i]

            # Lower high: current swing high < previous swing high
            if curr_price >= prev_price:
                continue

            # Look for bearish BOS/CHoCH AFTER the failure swing
            msb_found = False
            msb_type = ""
            msb_level = 0.0
            msb_idx = 0

            for j in range(curr_idx + 1, min(curr_idx + lookback, n)):
                if int(bos_vals[j]) == -1:
                    msb_found = True
                    msb_type = "bos"
                    msb_level = float(bos_level_vals[j]) if not np.isnan(bos_level_vals[j]) else float(df["low"].values[j])
                    msb_idx = j
                    break
                if int(choch_vals[j]) == -1:
                    msb_found = True
                    msb_type = "choch"
                    msb_level = float(choch_level_vals[j]) if not np.isnan(choch_level_vals[j]) else float(df["low"].values[j])
                    msb_idx = j
                    break

            if not msb_found:
                continue

            age = n - 1 - msb_idx

            # Skip old signals
            if age > lookback:
                continue

            # Mitigation Block: zone between failure swing high and MSB level
            zone_top = curr_price
            zone_bottom = msb_level
            if zone_top <= zone_bottom:
                zone_top, zone_bottom = zone_bottom, zone_top

            # Price must be approaching the zone for retest (not already broken below)
            if current_price < zone_bottom - atr * 0.5:
                continue
            # Price shouldn't be far above the zone
            if current_price > zone_top + atr * 1.5:
                continue

            zones.append({
                "direction": -1,  # bearish — sell the retest of failure swing
                "top": zone_top,
                "bottom": zone_bottom,
                "fs_level": curr_price,  # failure swing level (lower high)
                "prev_swing": prev_price,  # the swing it failed to break
                "msb_level": msb_level,
                "msb_type": msb_type,
                "age": age,
                "strength": abs(prev_price - curr_price) / atr,  # how much it failed by
            })

    # ── Bullish Failure Swing: Higher Low then bullish MSB ──
    if len(lows) >= 2:
        for i in range(1, len(lows)):
            prev_idx, prev_price = lows[i - 1]
            curr_idx, curr_price = lows[i]

            # Higher low: current swing low > previous swing low
            if curr_price <= prev_price:
                continue

            # Look for bullish BOS/CHoCH AFTER the failure swing
            msb_found = False
            msb_type = ""
            msb_level = 0.0
            msb_idx = 0

            for j in range(curr_idx + 1, min(curr_idx + lookback, n)):
                if int(bos_vals[j]) == 1:
                    msb_found = True
                    msb_type = "bos"
                    msb_level = float(bos_level_vals[j]) if not np.isnan(bos_level_vals[j]) else float(df["high"].values[j])
                    msb_idx = j
                    break
                if int(choch_vals[j]) == 1:
                    msb_found = True
                    msb_type = "choch"
                    msb_level = float(choch_level_vals[j]) if not np.isnan(choch_level_vals[j]) else float(df["high"].values[j])
                    msb_idx = j
                    break

            if not msb_found:
                continue

            age = n - 1 - msb_idx

            if age > lookback:
                continue

            # Mitigation Block: zone between failure swing low and MSB level
            zone_top = msb_level
            zone_bottom = curr_price
            if zone_top <= zone_bottom:
                zone_top, zone_bottom = zone_bottom, zone_top

            # Price must be approaching the zone for retest (not already broken above)
            if current_price > zone_top + atr * 0.5:
                continue
            # Price shouldn't be far below the zone
            if current_price < zone_bottom - atr * 1.5:
                continue

            zones.append({
                "direction": 1,  # bullish — buy the retest of failure swing
                "top": zone_top,
                "bottom": zone_bottom,
                "fs_level": curr_price,  # failure swing level (higher low)
                "prev_swing": prev_price,  # the swing it failed to break
                "msb_level": msb_level,
                "msb_type": msb_type,
                "age": age,
                "strength": abs(curr_price - prev_price) / atr,
            })

    # Sort by recency, deduplicate by proximity
    zones.sort(key=lambda x: x["age"])
    zones = _deduplicate_fs(zones, atr)

    logger.debug("Failure Swing zones detected: %d (lookback=%d)", len(zones), lookback)
    return zones[:6]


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
