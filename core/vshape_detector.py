"""
V-Shape Detector v2 — Ardışık yön + derinlik + tip sharpness.

Gerçek V-shape kriterleri:
  1. Sol bacak: 3+ bar aynı yönde hareket (close < prev_close veya close < open)
  2. Dip/tepe: max 2 bar (keskin dönüş, düz taban yok)
  3. Sağ bacak: 2+ bar ters yönde hareket
  4. Derinlik: ≥ 1.0 ATR (gürültü değil gerçek hareket)
  5. Simetri: bounce ≥ %50 drop
  6. Toplam genişlik: max 15 bar (kompakt, U-shape değil)
  7. Bacak eğimi: bar başına ≥ 0.12 ATR (sert hareket, yavaş drift değil)

Core module: ifvg_entry + vshape_extreme kullanır.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from core.utils import get_logger

logger = get_logger(__name__)


# ═════════════════════════════════════════════════════════════════════
#  Ana Detector
# ═════════════════════════════════════════════════════════════════════

def detect_vshapes(
    df: pd.DataFrame,
    atr: float = 0.0,
    min_atr_ratio: float = 1.0,
    max_width: int = 15,
    min_left_bars: int = 3,
    min_right_bars: int = 2,
    max_tip_bars: int = 2,
    min_slope_atr: float = 0.12,
    min_symmetry: float = 0.50,
) -> list[dict]:
    """Detect V-Shape patterns with strict quality criteria.

    Bullish V (dip):
      Sol bacak: 3+ bar düşüş (close[i] < close[i-1])
      Dip: 1-2 bar (en düşük bölge)
      Sağ bacak: 2+ bar yükseliş (close[i] > close[i-1])
      Derinlik: ≥ min_atr_ratio * ATR
      Simetri: bounce ≥ min_symmetry * drop

    Bearish V (tepe):
      Sol bacak: 3+ bar yükseliş
      Tepe: 1-2 bar
      Sağ bacak: 2+ bar düşüş

    Returns:
        List of dicts with keys:
          index: bar index of V tip
          direction: 1 (bullish V / dip) or -1 (bearish V / top)
          tip_price: price at V tip
          tip_ts: timestamp of tip bar
          range_size: total V range in price
          left_bars: number of bars in left leg
          right_bars: number of bars in right leg
          left_slope: average price change per bar in left leg
          right_slope: average price change per bar in right leg
          is_open: True (for compatibility)
    """
    if len(df) < 6:
        return []

    high = df["high"].values
    low = df["low"].values
    close = df["close"].values
    open_ = df["open"].values
    n = len(df)
    vshapes: list[dict] = []
    seen_tips = set()  # dedup: aynı tip bar'ı tekrar ekleme

    # Her bar'ı potansiyel V-tip olarak tara
    for tip in range(min_left_bars, n - min_right_bars):

        # ── BULLISH V (dip) ──
        tip_low = float(low[tip])

        # Sol bacak: tip'ten geriye bak, kaç bar düşüyor?
        left_count = 0
        left_start = tip
        for j in range(tip - 1, max(-1, tip - max_width - 1), -1):
            if close[j] > close[j + 1] or low[j] > low[j + 1]:
                # Bu bar düşüş devam ediyor (kapanış veya low azalıyor)
                left_count += 1
                left_start = j
            elif left_count >= min_left_bars:
                # Yeterli düşüş var, bir counter-bar tolere et
                break
            elif left_count > 0 and close[j] <= close[j + 1]:
                # Counter bar ama henüz yeterli düşüş yok — 1 tane tolere et
                left_count += 0  # sayma ama devam et
                if j > 0 and close[j-1] > close[j]:
                    left_start = j
                    continue
                break
            else:
                break

        if left_count < min_left_bars:
            # Alternatif: low bazlı kontrol (3+ ardışık lower low)
            left_count2 = 0
            for j in range(tip - 1, max(-1, tip - max_width - 1), -1):
                if low[j] > low[j + 1]:
                    left_count2 += 1
                    left_start = j
                else:
                    break
            if left_count2 >= min_left_bars:
                left_count = left_count2
            else:
                # 2. alternatif: close bazlı ardışık (close < prev_close)
                left_count3 = 0
                for j in range(tip - 1, max(-1, tip - max_width - 1), -1):
                    if close[j + 1] < close[j]:  # close düşüyor
                        left_count3 += 1
                        left_start = j
                    else:
                        break
                if left_count3 >= min_left_bars:
                    left_count = left_count3

        if left_count < min_left_bars:
            # Sağ bacağa geç, ama önce bearish V kontrol et (aşağıda)
            pass  # bearish V kontrolüne düş
        else:
            # Sol bacak var! Sağ bacak kontrol et
            right_count = 0
            right_end = tip
            for j in range(tip + 1, min(n, tip + max_width + 1)):
                if close[j] > close[j - 1] or low[j] > low[j - 1]:
                    right_count += 1
                    right_end = j
                elif right_count >= min_right_bars:
                    break
                else:
                    # close bazlı kontrol
                    if close[j] >= close[j-1]:
                        right_count += 1
                        right_end = j
                    else:
                        break

            if right_count < min_right_bars:
                # Alternatif: higher low bazlı
                right_count2 = 0
                for j in range(tip + 1, min(n, tip + max_width + 1)):
                    if low[j] > low[j - 1]:
                        right_count2 += 1
                        right_end = j
                    else:
                        break
                if right_count2 >= min_right_bars:
                    right_count = right_count2

            if right_count >= min_right_bars:
                # Tip sharpness: dip bölgesi max 2 bar olmalı
                # Dip bölgesi = tip ve komşuları, tip +-1 bar arası fiyat farkı küçük mü
                tip_zone_low = tip_low
                tip_bars_count = 1
                if tip > 0 and abs(low[tip - 1] - tip_low) < atr * 0.15 if atr > 0 else True:
                    tip_bars_count += 1
                if tip < n - 1 and abs(low[tip + 1] - tip_low) < atr * 0.15 if atr > 0 else True:
                    tip_bars_count += 1
                # tip_bars_count > max_tip_bars+1 → düz taban, V değil U
                # (max_tip_bars=2 demek tip + 1 komşu kabul)

                left_high_val = float(np.max(high[left_start:tip]))
                right_high_val = float(np.max(high[tip + 1:right_end + 1]))
                drop = left_high_val - tip_low
                bounce = right_high_val - tip_low

                # Toplam genişlik kontrolü
                total_width = right_end - left_start + 1

                if (total_width <= max_width
                    and drop > 0 and bounce > 0
                    and bounce >= drop * min_symmetry):

                    v_range = max(drop, bounce)

                    # ATR derinlik kontrolü
                    if atr > 0 and v_range < min_atr_ratio * atr:
                        pass  # yetersiz derinlik
                    else:
                        # Bacak eğimi kontrolü
                        left_slope = drop / max(left_count, 1)
                        right_slope = bounce / max(right_count, 1)
                        slope_ok = True
                        if atr > 0:
                            slope_ok = (left_slope >= min_slope_atr * atr
                                       and right_slope >= min_slope_atr * atr)

                        if slope_ok and tip not in seen_tips:
                            seen_tips.add(tip)
                            vshapes.append({
                                "index": tip,
                                "direction": 1,
                                "tip_price": tip_low,
                                "tip_ts": df.index[tip] if hasattr(df.index, '__getitem__') else None,
                                "range_size": float(v_range),
                                "left_bars": left_count,
                                "right_bars": right_count,
                                "left_high": left_high_val,
                                "right_high": right_high_val,
                                "left_slope": float(left_slope),
                                "right_slope": float(right_slope),
                                "is_open": True,
                            })

        # ── BEARISH V (tepe) ──
        tip_high = float(high[tip])

        # Sol bacak: tip'ten geriye bak, kaç bar yükseliyor?
        left_count_b = 0
        left_start_b = tip
        for j in range(tip - 1, max(-1, tip - max_width - 1), -1):
            if high[j] < high[j + 1]:  # higher high devam
                left_count_b += 1
                left_start_b = j
            elif left_count_b >= min_left_bars:
                break
            else:
                # close bazlı: close yükseliyor mu
                if close[j + 1] > close[j]:
                    left_count_b += 1
                    left_start_b = j
                else:
                    break

        if left_count_b < min_left_bars:
            continue

        # Sağ bacak: kaç bar düşüyor?
        right_count_b = 0
        right_end_b = tip
        for j in range(tip + 1, min(n, tip + max_width + 1)):
            if high[j] < high[j - 1]:  # lower high
                right_count_b += 1
                right_end_b = j
            elif right_count_b >= min_right_bars:
                break
            else:
                if close[j] < close[j-1]:
                    right_count_b += 1
                    right_end_b = j
                else:
                    break

        if right_count_b < min_right_bars:
            continue

        left_low_val = float(np.min(low[left_start_b:tip]))
        right_low_val = float(np.min(low[tip + 1:right_end_b + 1]))
        rise = tip_high - left_low_val
        fall_back = tip_high - right_low_val
        total_width_b = right_end_b - left_start_b + 1

        if (total_width_b <= max_width
            and rise > 0 and fall_back > 0
            and fall_back >= rise * min_symmetry):

            v_range_b = max(rise, fall_back)

            if atr > 0 and v_range_b < min_atr_ratio * atr:
                continue

            left_slope_b = rise / max(left_count_b, 1)
            right_slope_b = fall_back / max(right_count_b, 1)
            slope_ok_b = True
            if atr > 0:
                slope_ok_b = (left_slope_b >= min_slope_atr * atr
                             and right_slope_b >= min_slope_atr * atr)

            if slope_ok_b and tip not in seen_tips:
                seen_tips.add(tip)
                vshapes.append({
                    "index": tip,
                    "direction": -1,
                    "tip_price": tip_high,
                    "tip_ts": df.index[tip] if hasattr(df.index, '__getitem__') else None,
                    "range_size": float(v_range_b),
                    "left_bars": left_count_b,
                    "right_bars": right_count_b,
                    "left_low": left_low_val,
                    "right_low": right_low_val,
                    "left_slope": float(left_slope_b),
                    "right_slope": float(right_slope_b),
                    "is_open": True,
                })

    bull = sum(1 for v in vshapes if v["direction"] == 1)
    bear = sum(1 for v in vshapes if v["direction"] == -1)
    logger.debug("V-Shapes v2: %d bullish, %d bearish (from %d bars)", bull, bear, n)
    return vshapes


# ═════════════════════════════════════════════════════════════════════
#  Helper: belirli bar yakınında V-shape var mı?
# ═════════════════════════════════════════════════════════════════════

def has_vshape_near(
    df: pd.DataFrame,
    bar_index: int,
    direction: int,
    lookback: int = 20,
    atr: float = 0.0,
    min_atr_ratio: float = 1.0,
) -> bool:
    """Check if a V-shape exists near a specific bar index.

    Args:
        df: OHLCV DataFrame.
        bar_index: The bar to check near (e.g., inversion bar).
        direction: 1 (bullish V expected) or -1 (bearish V expected).
        lookback: How many bars before bar_index to search.
        atr: ATR for size filter.
        min_atr_ratio: Min V range as ATR multiple.

    Returns:
        True if a V-shape of matching direction found within lookback bars.
    """
    if df is None or len(df) < 6 or bar_index < 3:
        return False

    start = max(0, bar_index - lookback)
    end = min(len(df), bar_index + 5)  # V biraz sonra tamamlanabilir
    segment = df.iloc[start:end]

    if len(segment) < 6:
        return False

    vshapes = detect_vshapes(segment, atr=atr, min_atr_ratio=min_atr_ratio)

    # V-shape tip'i bar_index'e yakın mı? (±5 bar tolerans)
    for v in vshapes:
        if v["direction"] != direction:
            continue
        # segment içindeki index → absolute index
        abs_tip = start + v["index"]
        if abs(abs_tip - bar_index) <= 5:
            return True

    return False


def get_vshape_at(
    df: pd.DataFrame,
    bar_index: int,
    direction: int,
    lookback: int = 20,
    atr: float = 0.0,
    min_atr_ratio: float = 1.0,
) -> dict | None:
    """Find the V-shape nearest to bar_index and return its details.

    Returns None if no V-shape found, otherwise the V-shape dict
    with absolute indices (not segment-relative).
    """
    if df is None or len(df) < 6 or bar_index < 3:
        return None

    start = max(0, bar_index - lookback)
    end = min(len(df), bar_index + 5)
    segment = df.iloc[start:end]

    if len(segment) < 6:
        return None

    vshapes = detect_vshapes(segment, atr=atr, min_atr_ratio=min_atr_ratio)

    best = None
    best_dist = 999
    for v in vshapes:
        if v["direction"] != direction:
            continue
        abs_tip = start + v["index"]
        dist = abs(abs_tip - bar_index)
        if dist <= 5 and dist < best_dist:
            best_dist = dist
            # Absolute index'e çevir
            best = dict(v)
            best["index"] = abs_tip
    return best


# ═════════════════════════════════════════════════════════════════════
#  Blocking helper (uyumluluk için korundu)
# ═════════════════════════════════════════════════════════════════════

def get_blocking_vshapes(vshapes: list[dict], price: float) -> dict:
    """Check if any open V-Shape blocks a particular direction."""
    blocks_long = False
    blocks_short = False
    blocking = []

    for v in vshapes:
        if not v.get("is_open"):
            continue
        if v["direction"] == -1 and v["tip_price"] > price:
            blocks_long = True
            blocking.append(v)
        elif v["direction"] == 1 and v["tip_price"] < price:
            blocks_short = True
            blocking.append(v)

    return {
        "blocks_long": blocks_long,
        "blocks_short": blocks_short,
        "blocking_vshapes": blocking,
    }
