"""
TradeAI — PO3 / AMD Concept (Power of 3)
==========================================
Accumulation → Manipulation → Distribution

Chart reference:
  [Sarı Kutu]  Accumulation  — Dar range, düşük volatilite, likidite birikimi
  [Pembe Arc]  Manipulation  — Fake breakout, BSL/SSL sweep, stop avı
  [Kırmızı]    FVG/OB        — Manipulation bacağında oluşan zone'lar
  [Teal]       Distribution  — Gerçek hareket, ters yöne agresif price delivery

ICT PO3 Mantığı:
  - Smart money accumulation sırasında pozisyon biriktirir
  - Manipulation ile karşı taraftaki stop'ları tetikler (likidite toplar)
  - Distribution ile gerçek yönde hareket başlar
  - Entry: manipulation zone'unun retesti veya distribution başlangıcı

SHORT Setup (chart'taki örnek):
  1. Accumulation: yatay range oluşur
  2. Manipulation: fiyat range HIGH'ı kırar (BSL sweep) → stop avı
  3. Distribution: fiyat sert şekilde aşağı döner → range LOW'a ve ötesine

LONG Setup (ters):
  1. Accumulation: yatay range
  2. Manipulation: fiyat range LOW'u kırar (SSL sweep) → stop avı
  3. Distribution: fiyat sert şekilde yukarı → range HIGH'a ve ötesine
"""

import numpy as np
from dataclasses import dataclass, field
from typing import Optional, List, Tuple, Dict
from enum import Enum


# ============================================================
# ENUMS & DATA STRUCTURES
# ============================================================

class Phase(Enum):
    ACCUMULATION = "accumulation"
    MANIPULATION = "manipulation"
    DISTRIBUTION = "distribution"


class Direction(Enum):
    LONG = "long"
    SHORT = "short"


class EntryModel(Enum):
    """Distribution aşamasında hangi entry tekniği kullanılacak"""
    FVG_RETRACE = "fvg_retrace"         # Manipulation FVG'sine retest
    IFVG = "ifvg"                        # Inverted FVG entry
    OB_RETEST = "ob_retest"             # Manipulation OB retest
    DISPLACEMENT = "displacement"        # Distribution displacement'a direkt giriş
    MSS_FVG = "mss_fvg"                 # MSS sonrası ilk FVG'ye entry


@dataclass
class Candle:
    timestamp: int
    open: float
    high: float
    low: float
    close: float
    volume: float

    @property
    def body_size(self) -> float:
        return abs(self.close - self.open)

    @property
    def range_size(self) -> float:
        return self.high - self.low

    @property
    def is_bullish(self) -> bool:
        return self.close > self.open

    @property
    def body_ratio(self) -> float:
        """Body / total range — displacement candle tespiti için"""
        return self.body_size / self.range_size if self.range_size > 0 else 0

    @property
    def upper_wick(self) -> float:
        return self.high - max(self.open, self.close)

    @property
    def lower_wick(self) -> float:
        return min(self.open, self.close) - self.low


# ---- Phase 1: Accumulation ----

@dataclass
class Accumulation:
    """Sarı kutu — konsolidasyon range'i"""
    high: float
    low: float
    start_idx: int
    end_idx: int
    bar_count: int
    avg_atr: float                    # range içindeki ortalama ATR
    pre_range_atr: float              # range öncesi ATR (compression oranı için)
    eq_highs: List[float] = field(default_factory=list)   # equal highs (likidite)
    eq_lows: List[float] = field(default_factory=list)    # equal lows (likidite)

    @property
    def size(self) -> float:
        return self.high - self.low

    @property
    def midpoint(self) -> float:
        """Equilibrium / CE seviyesi"""
        return (self.high + self.low) / 2

    @property
    def compression_ratio(self) -> float:
        """ATR compression: düşük = daha sıkı range"""
        return self.avg_atr / self.pre_range_atr if self.pre_range_atr > 0 else 1.0

    @property
    def premium_zone(self) -> Tuple[float, float]:
        """Range üst yarısı"""
        return (self.midpoint, self.high)

    @property
    def discount_zone(self) -> Tuple[float, float]:
        """Range alt yarısı"""
        return (self.low, self.midpoint)


# ---- Phase 2: Manipulation ----

@dataclass
class Manipulation:
    """Pembe arc — fake breakout / likidite avı"""
    direction: Direction              # BSL sweep → SHORT setup, SSL sweep → LONG setup
    sweep_level: float                # kırılan seviye (range high veya low)
    sweep_extreme: float              # manipulation'ın ulaştığı en uç nokta
    sweep_bar_idx: int                # sweep bar'ı
    sweep_end_idx: int                # manipulation'ın bittiği bar
    penetration: float                # seviyeyi ne kadar aştı (fiyat birimi)
    penetration_pct: float            # range size'a oranla %
    candle_close_beyond: bool         # seviye ötesinde kapanış var mı
    bars_beyond: int                  # seviye ötesinde kaç bar kaldı
    volume_spike: bool                # sweep sırasında volume spike var mı
    fvgs_in_leg: List['FVG'] = field(default_factory=list)    # manipulation bacağındaki FVG'ler
    ob: Optional['OrderBlock'] = None  # manipulation bacağındaki OB

    @property
    def is_valid_sweep(self) -> bool:
        """PJ Trades kuralı: close beyond + belirgin penetration"""
        return self.candle_close_beyond and self.penetration_pct >= 10


# ---- Phase 3: Distribution ----

@dataclass
class Distribution:
    """Teal zone — gerçek hareket"""
    direction: Direction              # SHORT: aşağı distribution, LONG: yukarı
    start_idx: int                    # distribution başlangıç bar'ı
    displacement_detected: bool       # displacement candle var mı
    displacement_bar_idx: Optional[int] = None
    mss_detected: bool = False        # Market Structure Shift
    mss_bar_idx: Optional[int] = None
    mss_level: Optional[float] = None
    fvgs: List['FVG'] = field(default_factory=list)          # distribution FVG'leri
    ifvgs: List['IFVG'] = field(default_factory=list)        # inverted FVG'ler
    target: Optional[float] = None    # hedef seviye (karşı taraf likidite)


# ---- Zone Structures ----

@dataclass
class FVG:
    high: float
    low: float
    bar_idx: int
    is_bullish: bool
    source_phase: Phase               # hangi aşamada oluştu

    @property
    def ce(self) -> float:
        """Consequent Encroachment — 0.50"""
        return (self.high + self.low) / 2

    @property
    def size(self) -> float:
        return self.high - self.low


@dataclass
class IFVG:
    original_fvg: FVG
    inversion_bar_idx: int
    direction: Direction

    @property
    def high(self) -> float:
        return self.original_fvg.high

    @property
    def low(self) -> float:
        return self.original_fvg.low

    @property
    def ce(self) -> float:
        return self.original_fvg.ce


@dataclass
class OrderBlock:
    high: float
    low: float
    bar_idx: int
    is_bullish: bool
    source_phase: Phase

    @property
    def ce(self) -> float:
        return (self.high + self.low) / 2


# ---- Final Signal ----

@dataclass
class PO3Signal:
    direction: Direction
    entry_price: float
    stop_loss: float
    tp1: float
    tp2: float
    score: int
    entry_model: EntryModel

    # PO3 phases
    accumulation: Optional[Accumulation] = None
    manipulation: Optional[Manipulation] = None
    distribution: Optional[Distribution] = None

    # Meta
    concept: str = "po3_amd"
    token: str = ""
    timeframe: str = ""
    timestamp: int = 0
    rr: float = 0.0
    rating: str = ""                  # A / A+ / A++
    confluence_flags: Dict = field(default_factory=dict)


# ============================================================
# PO3 DETECTOR
# ============================================================

class PO3Detector:
    """
    Power of 3 / AMD Detection Pipeline

    Scan flow:
      1. Accumulation detection (ATR compression + range boundaries)
      2. Manipulation detection (sweep beyond range + reversal)
      3. Distribution detection (displacement + MSS + FVG formation)
      4. Entry model selection (en uygun entry tekniğini seç)
      5. Signal construction (entry, SL, TP, scoring)
    """

    def __init__(self, config: Optional[Dict] = None):
        cfg = config or {}

        # ---- Accumulation params ----
        self.acc_min_bars = cfg.get("acc_min_bars", 15)
        self.acc_max_bars = cfg.get("acc_max_bars", 100)
        self.acc_compression_threshold = cfg.get("acc_compression_threshold", 0.65)
        # Range bar ATR < pre-range ATR * threshold = "compressed"
        self.acc_eq_tolerance_pct = cfg.get("acc_eq_tolerance_pct", 0.15)
        # Equal high/low tespiti: %0.15 tolerans

        # ---- Manipulation params ----
        self.manip_min_penetration_pct = cfg.get("manip_min_penetration_pct", 10)
        # Range size'ın min %10'u kadar sweep
        self.manip_max_bars = cfg.get("manip_max_bars", 8)
        # Manipulation max süresi (bar sayısı)
        self.manip_require_close_beyond = cfg.get("manip_require_close_beyond", True)
        self.manip_volume_spike_mult = cfg.get("manip_volume_spike_mult", 1.5)
        # Volume > avg * 1.5 = spike

        # ---- Distribution params ----
        self.dist_displacement_body_ratio = cfg.get("dist_displacement_body_ratio", 0.65)
        # Displacement candle: body > %65 of range
        self.dist_max_bars_to_confirm = cfg.get("dist_max_bars_to_confirm", 5)
        # Manipulation sonrası max 5 bar'da distribution başlamalı
        self.dist_mss_lookback = cfg.get("dist_mss_lookback", 20)

        # ---- FVG params ----
        self.fvg_min_size_atr_pct = cfg.get("fvg_min_size_atr_pct", 0.12)

        # ---- Entry params ----
        self.entry_depth_fvg = cfg.get("entry_depth_fvg", 0.50)      # FVG CE
        self.entry_depth_ifvg = cfg.get("entry_depth_ifvg", 0.50)    # IFVG CE
        self.entry_depth_ob = cfg.get("entry_depth_ob", 0.50)        # OB CE
        self.sl_buffer_atr_mult = cfg.get("sl_buffer_atr_mult", 0.2)

        # ---- Scoring ----
        self.base_score = cfg.get("base_score", 70)
        self.min_score = cfg.get("min_score", 70)
        self.min_rr = cfg.get("min_rr", 2.0)

        # ---- TP ----
        self.tp1_r = cfg.get("tp1_r", 0.8)
        self.tp2_r = cfg.get("tp2_r", 2.5)

    # ----------------------------------------------------------
    # UTILITIES
    # ----------------------------------------------------------

    def calc_atr(self, candles: List[Candle], period: int = 14) -> List[float]:
        atrs = [0.0] * len(candles)
        if len(candles) < period + 1:
            return atrs

        trs = []
        for i in range(1, len(candles)):
            tr = max(
                candles[i].high - candles[i].low,
                abs(candles[i].high - candles[i - 1].close),
                abs(candles[i].low - candles[i - 1].close)
            )
            trs.append(tr)

        if len(trs) < period:
            return atrs
        atr_val = sum(trs[:period]) / period
        atrs[period] = atr_val
        for i in range(period, len(trs)):
            atr_val = (atr_val * (period - 1) + trs[i]) / period
            atrs[i + 1] = atr_val
        return atrs

    def _find_swing_highs(self, candles: List[Candle], start: int, end: int, strength: int = 2) -> List[Tuple[int, float]]:
        """Swing high'ları bul: her iki yandaki N bar'dan yüksek"""
        swings = []
        for i in range(start + strength, min(end, len(candles)) - strength):
            is_swing = True
            for j in range(1, strength + 1):
                if candles[i].high <= candles[i - j].high or candles[i].high <= candles[i + j].high:
                    is_swing = False
                    break
            if is_swing:
                swings.append((i, candles[i].high))
        return swings

    def _find_swing_lows(self, candles: List[Candle], start: int, end: int, strength: int = 2) -> List[Tuple[int, float]]:
        """Swing low'ları bul"""
        swings = []
        for i in range(start + strength, min(end, len(candles)) - strength):
            is_swing = True
            for j in range(1, strength + 1):
                if candles[i].low >= candles[i - j].low or candles[i].low >= candles[i + j].low:
                    is_swing = False
                    break
            if is_swing:
                swings.append((i, candles[i].low))
        return swings

    def _detect_fvgs(
        self,
        candles: List[Candle],
        atrs: List[float],
        start: int,
        end: int,
        phase: Phase
    ) -> List[FVG]:
        """3-candle FVG pattern tespiti"""
        fvgs = []
        for i in range(start + 2, min(end + 1, len(candles))):
            atr = atrs[i] if i < len(atrs) and atrs[i] > 0 else 1.0
            min_size = atr * self.fvg_min_size_atr_pct

            c0 = candles[i - 2]
            c1 = candles[i - 1]
            c2 = candles[i]

            # Bullish FVG: gap between c0.high and c2.low
            gap_low_b = c0.high
            gap_high_b = c2.low
            if gap_high_b > gap_low_b and (gap_high_b - gap_low_b) >= min_size:
                fvgs.append(FVG(
                    high=gap_high_b, low=gap_low_b,
                    bar_idx=i - 1, is_bullish=True,
                    source_phase=phase
                ))

            # Bearish FVG: gap between c0.low and c2.high
            gap_high_s = c0.low
            gap_low_s = c2.high
            if gap_high_s > gap_low_s and (gap_high_s - gap_low_s) >= min_size:
                fvgs.append(FVG(
                    high=gap_high_s, low=gap_low_s,
                    bar_idx=i - 1, is_bullish=False,
                    source_phase=phase
                ))

        return fvgs

    def _detect_ob(
        self,
        candles: List[Candle],
        start: int,
        end: int,
        move_direction: Direction,
        phase: Phase
    ) -> Optional[OrderBlock]:
        """
        Order Block: büyük hareketin başlangıcındaki son ters renkli mum.
        Bullish move → son bearish candle = bullish OB
        Bearish move → son bullish candle = bearish OB
        """
        if start >= end or end >= len(candles):
            return None

        # Hareketin başlangıcından geriye doğru ters renkli mum ara
        for i in range(start, max(start - 10, -1), -1):
            if i < 0 or i >= len(candles):
                continue
            c = candles[i]
            if move_direction == Direction.LONG and not c.is_bullish:
                # Bearish candle before bullish move = bullish OB
                return OrderBlock(
                    high=c.high, low=c.low, bar_idx=i,
                    is_bullish=True, source_phase=phase
                )
            elif move_direction == Direction.SHORT and c.is_bullish:
                # Bullish candle before bearish move = bearish OB
                return OrderBlock(
                    high=c.high, low=c.low, bar_idx=i,
                    is_bullish=False, source_phase=phase
                )
        return None

    # ----------------------------------------------------------
    # PHASE 1: ACCUMULATION
    # ----------------------------------------------------------

    def detect_accumulation(
        self,
        candles: List[Candle],
        atrs: List[float],
        scan_end: int
    ) -> Optional[Accumulation]:
        """
        Konsolidasyon range tespiti.

        Yöntem:
        1. scan_end'den geriye doğru ATR compressed bar'ları bul
        2. Minimum bar sayısını kontrol et
        3. Range high/low belirle
        4. Equal high/low (likidite havuzları) tespit et
        """
        if scan_end < self.acc_min_bars + 20:
            return None

        # Pre-range ATR (range öncesi 20 bar)
        pre_start = max(0, scan_end - self.acc_max_bars - 20)
        pre_end = max(0, scan_end - self.acc_max_bars)
        pre_atrs = [atrs[i] for i in range(pre_start, pre_end) if i < len(atrs) and atrs[i] > 0]
        pre_range_atr = np.mean(pre_atrs) if pre_atrs else 0

        if pre_range_atr <= 0:
            # Fallback
            valid = [atrs[i] for i in range(max(0, scan_end - 60), scan_end) if i < len(atrs) and atrs[i] > 0]
            pre_range_atr = np.mean(valid) if valid else 0
            if pre_range_atr <= 0:
                return None

        # Geriye doğru compressed bar zinciri bul
        compressed_count = 0
        range_start = scan_end
        atr_sum = 0.0

        for i in range(scan_end - 1, max(0, scan_end - self.acc_max_bars) - 1, -1):
            if i >= len(candles):
                continue
            bar_range = candles[i].range_size
            is_compressed = bar_range < pre_range_atr * self.acc_compression_threshold

            if is_compressed:
                compressed_count += 1
                range_start = i
                atr_sum += atrs[i] if i < len(atrs) and atrs[i] > 0 else bar_range
            else:
                # İlk non-compressed bar: zincir kırıldı
                if compressed_count >= self.acc_min_bars:
                    break
                # Henüz yeterli değil, devam (1-2 bar tolerans)
                if compressed_count > 0 and compressed_count < 3:
                    compressed_count = 0
                    range_start = scan_end
                    atr_sum = 0.0

        if compressed_count < self.acc_min_bars:
            return None

        range_end = range_start + compressed_count
        range_candles = candles[range_start:range_end]

        if not range_candles:
            return None

        range_high = max(c.high for c in range_candles)
        range_low = min(c.low for c in range_candles)
        avg_atr = atr_sum / compressed_count if compressed_count > 0 else 0

        # Equal Highs / Equal Lows tespiti (likidite havuzları)
        tolerance = (range_high - range_low) * self.acc_eq_tolerance_pct
        eq_highs = self._find_equal_levels(
            [c.high for c in range_candles], tolerance
        )
        eq_lows = self._find_equal_levels(
            [c.low for c in range_candles], tolerance
        )

        return Accumulation(
            high=range_high,
            low=range_low,
            start_idx=range_start,
            end_idx=range_end,
            bar_count=compressed_count,
            avg_atr=avg_atr,
            pre_range_atr=pre_range_atr,
            eq_highs=eq_highs,
            eq_lows=eq_lows
        )

    def _find_equal_levels(self, values: List[float], tolerance: float) -> List[float]:
        """Birbirine yakın fiyat seviyelerini grupla (equal highs/lows)"""
        if not values or tolerance <= 0:
            return []

        sorted_vals = sorted(values)
        groups = []
        current_group = [sorted_vals[0]]

        for v in sorted_vals[1:]:
            if v - current_group[-1] <= tolerance:
                current_group.append(v)
            else:
                if len(current_group) >= 2:
                    groups.append(np.mean(current_group))
                current_group = [v]
        if len(current_group) >= 2:
            groups.append(np.mean(current_group))

        return groups

    # ----------------------------------------------------------
    # PHASE 2: MANIPULATION
    # ----------------------------------------------------------

    def detect_manipulation(
        self,
        candles: List[Candle],
        atrs: List[float],
        acc: Accumulation
    ) -> Optional[Manipulation]:
        """
        Fake breakout / likidite avı tespiti.

        Logic:
        1. Range sonrasındaki bar'larda range high/low kırılımı ara
        2. Kırılımın "fake" olduğunu doğrula:
           - Max N bar içinde geri dönüş
           - Veya V-shape recovery
        3. Manipulation bacağındaki FVG ve OB'leri kaydet
        """
        search_start = acc.end_idx
        search_end = min(search_start + self.manip_max_bars + 10, len(candles))

        if search_start >= len(candles):
            return None

        min_penetration = acc.size * (self.manip_min_penetration_pct / 100)

        # Volume ortalaması (accumulation döneminde)
        acc_volumes = [candles[i].volume for i in range(acc.start_idx, acc.end_idx)
                       if i < len(candles)]
        avg_volume = np.mean(acc_volumes) if acc_volumes else 0

        best_bsl = None  # BSL sweep → SHORT setup
        best_ssl = None  # SSL sweep → LONG setup

        for i in range(search_start, search_end):
            if i >= len(candles):
                break
            c = candles[i]

            # --- BSL Sweep (range high kırılımı) ---
            if c.high > acc.high + min_penetration:
                close_beyond = c.close > acc.high
                penetration = c.high - acc.high
                pen_pct = (penetration / acc.size) * 100

                # Geri dönüş kontrolü: sweep sonrası fiyat range içine döndü mü?
                returned = False
                return_idx = i
                for j in range(i + 1, min(i + self.manip_max_bars + 1, len(candles))):
                    if candles[j].close < acc.high:
                        returned = True
                        return_idx = j
                        break

                if returned:
                    vol_spike = c.volume > avg_volume * self.manip_volume_spike_mult if avg_volume > 0 else False
                    sweep = Manipulation(
                        direction=Direction.SHORT,
                        sweep_level=acc.high,
                        sweep_extreme=c.high,
                        sweep_bar_idx=i,
                        sweep_end_idx=return_idx,
                        penetration=penetration,
                        penetration_pct=pen_pct,
                        candle_close_beyond=close_beyond,
                        bars_beyond=return_idx - i,
                        volume_spike=vol_spike
                    )
                    if best_bsl is None or pen_pct > best_bsl.penetration_pct:
                        best_bsl = sweep

            # --- SSL Sweep (range low kırılımı) ---
            if c.low < acc.low - min_penetration:
                close_beyond = c.close < acc.low
                penetration = acc.low - c.low
                pen_pct = (penetration / acc.size) * 100

                returned = False
                return_idx = i
                for j in range(i + 1, min(i + self.manip_max_bars + 1, len(candles))):
                    if candles[j].close > acc.low:
                        returned = True
                        return_idx = j
                        break

                if returned:
                    vol_spike = c.volume > avg_volume * self.manip_volume_spike_mult if avg_volume > 0 else False
                    sweep = Manipulation(
                        direction=Direction.LONG,
                        sweep_level=acc.low,
                        sweep_extreme=c.low,
                        sweep_bar_idx=i,
                        sweep_end_idx=return_idx,
                        penetration=penetration,
                        penetration_pct=pen_pct,
                        candle_close_beyond=close_beyond,
                        bars_beyond=return_idx - i,
                        volume_spike=vol_spike
                    )
                    if best_ssl is None or pen_pct > best_ssl.penetration_pct:
                        best_ssl = sweep

        # En güçlü sweep'i seç (en son olan veya en derin penetration)
        sweep = None
        if best_bsl and best_ssl:
            sweep = best_bsl if best_bsl.sweep_bar_idx > best_ssl.sweep_bar_idx else best_ssl
        else:
            sweep = best_bsl or best_ssl

        if sweep is None:
            return None

        # Manipulation bacağındaki FVG'leri bul
        manip_fvgs = self._detect_fvgs(
            candles, atrs,
            start=acc.end_idx,
            end=sweep.sweep_bar_idx + 1,
            phase=Phase.MANIPULATION
        )
        sweep.fvgs_in_leg = manip_fvgs

        # Manipulation bacağındaki OB'yi bul
        if sweep.direction == Direction.SHORT:
            # BSL sweep → yukarı hareket bacağı → son bearish candle = bullish OB
            ob = self._detect_ob(
                candles, acc.end_idx, sweep.sweep_bar_idx,
                Direction.LONG, Phase.MANIPULATION
            )
        else:
            ob = self._detect_ob(
                candles, acc.end_idx, sweep.sweep_bar_idx,
                Direction.SHORT, Phase.MANIPULATION
            )
        sweep.ob = ob

        return sweep

    # ----------------------------------------------------------
    # PHASE 3: DISTRIBUTION
    # ----------------------------------------------------------

    def detect_distribution(
        self,
        candles: List[Candle],
        atrs: List[float],
        acc: Accumulation,
        manip: Manipulation
    ) -> Optional[Distribution]:
        """
        Gerçek hareket tespiti.

        Logic:
        1. Manipulation sonrası displacement candle ara
        2. MSS (Market Structure Shift) kontrol et
        3. Distribution yönündeki FVG'leri bul
        4. Manipulation FVG'lerinin IFVG'ye dönüşüp dönüşmediğini kontrol et
        5. Hedef seviyeyi belirle (karşı taraf likidite)
        """
        dist_start = manip.sweep_end_idx
        dist_end = min(dist_start + self.dist_max_bars_to_confirm + 10, len(candles))

        if dist_start >= len(candles):
            return None

        # Distribution yönü: sweep'in tersi
        dist_direction = manip.direction  # BSL sweep → SHORT dist, SSL sweep → LONG dist

        dist = Distribution(
            direction=dist_direction,
            start_idx=dist_start,
            displacement_detected=False
        )

        # --- Displacement Candle ---
        for i in range(dist_start, min(dist_start + self.dist_max_bars_to_confirm, len(candles))):
            c = candles[i]
            if c.body_ratio >= self.dist_displacement_body_ratio:
                if dist_direction == Direction.SHORT and not c.is_bullish:
                    dist.displacement_detected = True
                    dist.displacement_bar_idx = i
                    break
                elif dist_direction == Direction.LONG and c.is_bullish:
                    dist.displacement_detected = True
                    dist.displacement_bar_idx = i
                    break

        # --- MSS (Market Structure Shift) ---
        # Accumulation içindeki swing high/low'ları bul
        if dist_direction == Direction.SHORT:
            # Short distribution: fiyat accumulation içindeki bir swing LOW'un altında kapanmalı
            swing_lows = self._find_swing_lows(candles, acc.start_idx, acc.end_idx)
            if swing_lows:
                highest_swing_low = max(swing_lows, key=lambda x: x[1])
                for i in range(dist_start, dist_end):
                    if i >= len(candles):
                        break
                    if candles[i].close < highest_swing_low[1]:
                        dist.mss_detected = True
                        dist.mss_bar_idx = i
                        dist.mss_level = highest_swing_low[1]
                        break
        else:
            # Long distribution: fiyat accumulation içindeki bir swing HIGH'ın üstünde kapanmalı
            swing_highs = self._find_swing_highs(candles, acc.start_idx, acc.end_idx)
            if swing_highs:
                lowest_swing_high = min(swing_highs, key=lambda x: x[1])
                for i in range(dist_start, dist_end):
                    if i >= len(candles):
                        break
                    if candles[i].close > lowest_swing_high[1]:
                        dist.mss_detected = True
                        dist.mss_bar_idx = i
                        dist.mss_level = lowest_swing_high[1]
                        break

        # --- Distribution FVG'leri ---
        dist.fvgs = self._detect_fvgs(
            candles, atrs,
            start=dist_start,
            end=min(dist_end, len(candles) - 1),
            phase=Phase.DISTRIBUTION
        )

        # --- IFVG Tespiti ---
        # Manipulation'da oluşan FVG'ler distribution'da invalidate olmuş mu?
        for manip_fvg in manip.fvgs_in_leg:
            for i in range(dist_start, dist_end):
                if i >= len(candles):
                    break
                c = candles[i]
                if manip_fvg.is_bullish and c.close < manip_fvg.low:
                    # Bullish FVG kırıldı → bearish IFVG
                    dist.ifvgs.append(IFVG(
                        original_fvg=manip_fvg,
                        inversion_bar_idx=i,
                        direction=Direction.SHORT
                    ))
                    break
                elif not manip_fvg.is_bullish and c.close > manip_fvg.high:
                    # Bearish FVG kırıldı → bullish IFVG
                    dist.ifvgs.append(IFVG(
                        original_fvg=manip_fvg,
                        inversion_bar_idx=i,
                        direction=Direction.LONG
                    ))
                    break

        # --- Target ---
        if dist_direction == Direction.SHORT:
            # Short target: range low, veya range altındaki SSL, veya equal lows
            targets = [acc.low]
            targets.extend(acc.eq_lows)
            dist.target = min(targets) if targets else acc.low
        else:
            targets = [acc.high]
            targets.extend(acc.eq_highs)
            dist.target = max(targets) if targets else acc.high

        # Distribution geçerli mi? En az biri olmalı: displacement VEYA MSS
        if not dist.displacement_detected and not dist.mss_detected:
            return None

        return dist

    # ----------------------------------------------------------
    # ENTRY MODEL SELECTION
    # ----------------------------------------------------------

    def select_entry_model(
        self,
        candles: List[Candle],
        atrs: List[float],
        acc: Accumulation,
        manip: Manipulation,
        dist: Distribution
    ) -> Optional[Tuple[EntryModel, float, float]]:
        """
        En uygun entry modelini seç. Döndürür: (model, entry_price, raw_sl)

        Öncelik sırası (yüksekten düşüğe):
        1. MSS + Distribution FVG retrace  (en temiz setup)
        2. Manipulation IFVG retest        (polarity flip = güçlü)
        3. Manipulation FVG retrace        (klasik PO3 entry)
        4. Manipulation OB retest          (daha geniş zone)
        5. Distribution displacement entry (agresif, son çare)
        """
        current_idx = len(candles) - 1
        current_price = candles[current_idx].close
        atr = atrs[current_idx] if current_idx < len(atrs) and atrs[current_idx] > 0 else 1.0
        sl_buffer = atr * self.sl_buffer_atr_mult

        # ---- 1. MSS + Distribution FVG ----
        if dist.mss_detected and dist.fvgs:
            # Distribution yönündeki ilk FVG
            target_fvgs = [f for f in dist.fvgs
                           if (dist.direction == Direction.SHORT and not f.is_bullish)
                           or (dist.direction == Direction.LONG and f.is_bullish)]
            if target_fvgs:
                fvg = target_fvgs[0]
                entry = fvg.ce
                sl = manip.sweep_extreme + sl_buffer if dist.direction == Direction.SHORT \
                    else manip.sweep_extreme - sl_buffer
                if self._is_price_near_zone(current_price, fvg.low, fvg.high, fvg.size):
                    return (EntryModel.MSS_FVG, entry, sl)

        # ---- 2. Manipulation IFVG ----
        if dist.ifvgs:
            ifvg = dist.ifvgs[0]
            entry = ifvg.ce
            sl = manip.sweep_extreme + sl_buffer if dist.direction == Direction.SHORT \
                else manip.sweep_extreme - sl_buffer
            if self._is_price_near_zone(current_price, ifvg.low, ifvg.high, ifvg.high - ifvg.low):
                return (EntryModel.IFVG, entry, sl)

        # ---- 3. Manipulation FVG retrace ----
        if manip.fvgs_in_leg:
            # Sweep yönünde oluşan FVG (retrace entry)
            for fvg in manip.fvgs_in_leg:
                entry = fvg.ce
                sl = manip.sweep_extreme + sl_buffer if dist.direction == Direction.SHORT \
                    else manip.sweep_extreme - sl_buffer
                if self._is_price_near_zone(current_price, fvg.low, fvg.high, fvg.size):
                    return (EntryModel.FVG_RETRACE, entry, sl)

        # ---- 4. Manipulation OB retest ----
        if manip.ob:
            ob = manip.ob
            entry = ob.ce
            sl = manip.sweep_extreme + sl_buffer if dist.direction == Direction.SHORT \
                else manip.sweep_extreme - sl_buffer
            if self._is_price_near_zone(current_price, ob.low, ob.high, ob.high - ob.low):
                return (EntryModel.OB_RETEST, entry, sl)

        # ---- 5. Displacement entry (agresif) ----
        if dist.displacement_detected and dist.displacement_bar_idx is not None:
            disp_candle = candles[dist.displacement_bar_idx]
            if dist.direction == Direction.SHORT:
                entry = disp_candle.open  # displacement candle open'ında
                sl = manip.sweep_extreme + sl_buffer
            else:
                entry = disp_candle.open
                sl = manip.sweep_extreme - sl_buffer
            return (EntryModel.DISPLACEMENT, entry, sl)

        return None

    def _is_price_near_zone(
        self,
        price: float,
        zone_low: float,
        zone_high: float,
        zone_size: float
    ) -> bool:
        """Fiyat zone'a yakın mı veya içinde mi?"""
        tolerance = zone_size * 0.5
        return (zone_low - tolerance) <= price <= (zone_high + tolerance)

    # ----------------------------------------------------------
    # SCORING
    # ----------------------------------------------------------

    def calculate_score(
        self,
        acc: Accumulation,
        manip: Manipulation,
        dist: Distribution,
        entry_model: EntryModel,
        rr: float,
        # Confluence inputs
        htf_bias_aligned: bool = False,
        btc_aligned: bool = True,
        session_optimal: bool = False,
    ) -> Tuple[int, str, Dict]:
        """
        PO3 skorlama sistemi.

        Base: 70
        Max theoretical: ~95

        Returns: (score, rating, confluence_flags)
        """
        score = self.base_score
        flags = {}

        # ---- Accumulation Quality ----
        if acc.compression_ratio < 0.4:
            score += 3  # Çok sıkı range = güçlü birikim
            flags["tight_range"] = True
        elif acc.compression_ratio < 0.55:
            score += 1

        if acc.bar_count >= 30:
            score += 2  # Uzun accumulation = daha fazla likidite
            flags["long_accumulation"] = True

        if acc.eq_highs or acc.eq_lows:
            score += 2  # Equal levels = belirgin likidite havuzu
            flags["equal_levels"] = True

        # ---- Manipulation Quality ----
        if manip.candle_close_beyond:
            score += 2  # Close beyond = güçlü sweep
            flags["close_beyond"] = True

        if manip.penetration_pct > 25:
            score += 2  # Derin penetration = agresif manipülasyon
            flags["deep_penetration"] = True
        elif manip.penetration_pct > 15:
            score += 1

        if manip.volume_spike:
            score += 2  # Volume spike = stop hunt konfirmasyonu
            flags["volume_spike"] = True

        if manip.bars_beyond <= 2:
            score += 1  # Hızlı geri dönüş = güçlü rejection
            flags["fast_rejection"] = True

        # ---- Distribution Quality ----
        if dist.displacement_detected:
            score += 3  # Displacement = agresif momentum shift
            flags["displacement"] = True

        if dist.mss_detected:
            score += 2  # MSS = yapısal doğrulama
            flags["mss"] = True

        if dist.displacement_detected and dist.mss_detected:
            score += 1  # İkisi birlikte = bonus
            flags["displacement_mss_combo"] = True

        # ---- Entry Model Quality ----
        model_bonus = {
            EntryModel.MSS_FVG: 3,      # En güçlü
            EntryModel.IFVG: 2,
            EntryModel.FVG_RETRACE: 1,
            EntryModel.OB_RETEST: 0,
            EntryModel.DISPLACEMENT: -1,  # Agresif, daha riskli
        }
        score += model_bonus.get(entry_model, 0)
        flags["entry_model"] = entry_model.value

        # ---- Direction Bias ----
        # Backtest verileri: short > long (genellikle)
        if manip.direction == Direction.SHORT:
            score += 1

        # ---- External Confluences ----
        if htf_bias_aligned:
            score += 3
            flags["htf_aligned"] = True

        if not btc_aligned:
            score -= 3
            flags["btc_conflict"] = True

        if session_optimal:
            score += 1
            flags["session_optimal"] = True

        # ---- Rating ----
        confluence_count = sum(1 for k in ["tight_range", "equal_levels", "close_beyond",
                                            "deep_penetration", "volume_spike", "displacement",
                                            "mss", "htf_aligned"]
                               if flags.get(k, False))

        if confluence_count >= 5:
            rating = "A++"
        elif confluence_count >= 3:
            rating = "A+"
        else:
            rating = "A"

        return (score, rating, flags)

    # ----------------------------------------------------------
    # SIGNAL CONSTRUCTION
    # ----------------------------------------------------------

    def build_signal(
        self,
        acc: Accumulation,
        manip: Manipulation,
        dist: Distribution,
        entry_model: EntryModel,
        entry_price: float,
        raw_sl: float,
        score: int,
        rating: str,
        flags: Dict,
        token: str = "",
        timeframe: str = "15m"
    ) -> Optional[PO3Signal]:
        """Entry, SL, TP hesapla ve final signal oluştur."""

        if dist.direction == Direction.SHORT:
            sl_distance = raw_sl - entry_price
            if sl_distance <= 0:
                return None
            tp1 = entry_price - sl_distance * self.tp1_r
            # TP2: distribution target veya RR-based, yakın olanı
            tp2_rr = entry_price - sl_distance * self.tp2_r
            tp2_target = dist.target if dist.target else tp2_rr
            tp2 = max(tp2_target, tp2_rr)
        else:
            sl_distance = entry_price - raw_sl
            if sl_distance <= 0:
                return None
            tp1 = entry_price + sl_distance * self.tp1_r
            tp2_rr = entry_price + sl_distance * self.tp2_r
            tp2_target = dist.target if dist.target else tp2_rr
            tp2 = min(tp2_target, tp2_rr)

        # RR check
        actual_rr = abs(tp2 - entry_price) / sl_distance if sl_distance > 0 else 0
        if actual_rr < self.min_rr:
            return None

        if score < self.min_score:
            return None

        return PO3Signal(
            direction=dist.direction,
            entry_price=entry_price,
            stop_loss=raw_sl,
            tp1=tp1,
            tp2=tp2,
            score=score,
            entry_model=entry_model,
            accumulation=acc,
            manipulation=manip,
            distribution=dist,
            token=token,
            timeframe=timeframe,
            rr=actual_rr,
            rating=rating,
            confluence_flags=flags
        )

    # ----------------------------------------------------------
    # MAIN PIPELINE
    # ----------------------------------------------------------

    def scan(
        self,
        candles: List[Candle],
        token: str = "",
        timeframe: str = "15m",
        htf_bias_aligned: bool = False,
        btc_aligned: bool = True,
        session_optimal: bool = False
    ) -> Optional[PO3Signal]:
        """
        Full PO3/AMD scan pipeline.
        Her 15m bar'da çağrılır.
        """
        if len(candles) < self.acc_max_bars + 30:
            return None

        current_idx = len(candles) - 1
        atrs = self.calc_atr(candles)

        # PHASE 1: Accumulation
        acc = self.detect_accumulation(candles, atrs, current_idx - 5)
        if acc is None:
            return None

        # PHASE 2: Manipulation
        manip = self.detect_manipulation(candles, atrs, acc)
        if manip is None:
            return None

        # PHASE 3: Distribution
        dist = self.detect_distribution(candles, atrs, acc, manip)
        if dist is None:
            return None

        # Entry Model Selection
        entry_result = self.select_entry_model(candles, atrs, acc, manip, dist)
        if entry_result is None:
            return None

        entry_model, entry_price, raw_sl = entry_result

        # Scoring
        rr_estimate = abs(entry_price - (dist.target or acc.low)) / abs(raw_sl - entry_price) \
            if abs(raw_sl - entry_price) > 0 else 0

        score, rating, flags = self.calculate_score(
            acc, manip, dist, entry_model, rr_estimate,
            htf_bias_aligned=htf_bias_aligned,
            btc_aligned=btc_aligned,
            session_optimal=session_optimal
        )

        # Build Signal
        signal = self.build_signal(
            acc, manip, dist, entry_model,
            entry_price, raw_sl, score, rating, flags,
            token=token, timeframe=timeframe
        )

        return signal


# ============================================================
# PA ENGINE ADAPTER
# ============================================================

class PO3Adapter:
    """
    TradeAI PA Engine entegrasyon adaptörü.

    detect() → PA Engine uyumlu dict döndürür.
    """

    def __init__(self, config: Optional[Dict] = None):
        self.detector = PO3Detector(config)

    def detect(
        self,
        candles_15m: List[Candle],
        candles_1h: List[Candle],
        candles_4h: List[Candle],
        btc_candles_4h: Optional[List[Candle]] = None,
        token: str = "",
    ) -> Optional[Dict]:
        """PA Engine compatible output."""

        # HTF Bias: 4H trend ile uyum
        htf_aligned = self._check_htf_bias(candles_4h)

        # BTC alignment
        btc_aligned = True
        if btc_candles_4h and len(btc_candles_4h) > 10:
            btc_trend = self._trend_direction(btc_candles_4h)
            # Signal direction ile karşılaştırma scan sonrasında yapılacak
            # Şimdilik True

        signal = self.detector.scan(
            candles=candles_15m,
            token=token,
            timeframe="15m",
            htf_bias_aligned=htf_aligned,
            btc_aligned=btc_aligned
        )

        if signal is None:
            return None

        # BTC conflict post-check
        if btc_candles_4h and len(btc_candles_4h) > 10:
            btc_trend = self._trend_direction(btc_candles_4h)
            if signal.direction == Direction.LONG and btc_trend == "bearish":
                signal.score -= 3
                signal.confluence_flags["btc_conflict"] = True
            elif signal.direction == Direction.SHORT and btc_trend == "bullish":
                signal.score -= 3
                signal.confluence_flags["btc_conflict"] = True

        if signal.score < self.detector.min_score:
            return None

        return {
            "concept": "po3_amd",
            "direction": signal.direction.value,
            "entry": signal.entry_price,
            "sl": signal.stop_loss,
            "tp1": signal.tp1,
            "tp2": signal.tp2,
            "score": signal.score,
            "rating": signal.rating,
            "timeframe": signal.timeframe,
            "token": signal.token,
            "confirmation": signal.entry_model.value,
            "meta": {
                # Accumulation
                "acc_bars": signal.accumulation.bar_count if signal.accumulation else 0,
                "acc_compression": round(signal.accumulation.compression_ratio, 3) if signal.accumulation else 0,
                "acc_eq_highs": len(signal.accumulation.eq_highs) if signal.accumulation else 0,
                "acc_eq_lows": len(signal.accumulation.eq_lows) if signal.accumulation else 0,
                # Manipulation
                "manip_penetration_pct": round(signal.manipulation.penetration_pct, 1) if signal.manipulation else 0,
                "manip_close_beyond": signal.manipulation.candle_close_beyond if signal.manipulation else False,
                "manip_volume_spike": signal.manipulation.volume_spike if signal.manipulation else False,
                "manip_bars_beyond": signal.manipulation.bars_beyond if signal.manipulation else 0,
                "manip_fvg_count": len(signal.manipulation.fvgs_in_leg) if signal.manipulation else 0,
                "manip_has_ob": signal.manipulation.ob is not None if signal.manipulation else False,
                # Distribution
                "dist_displacement": signal.distribution.displacement_detected if signal.distribution else False,
                "dist_mss": signal.distribution.mss_detected if signal.distribution else False,
                "dist_fvg_count": len(signal.distribution.fvgs) if signal.distribution else 0,
                "dist_ifvg_count": len(signal.distribution.ifvgs) if signal.distribution else 0,
                "dist_target": signal.distribution.target if signal.distribution else None,
                # Entry
                "entry_model": signal.entry_model.value,
                "rr": round(signal.rr, 2),
                # Flags
                **signal.confluence_flags
            }
        }

    def _check_htf_bias(self, candles_4h: List[Candle]) -> bool:
        """4H trendinin signal yönüyle uyumlu olup olmadığını kontrol et"""
        if not candles_4h or len(candles_4h) < 10:
            return False
        trend = self._trend_direction(candles_4h)
        return trend != "neutral"

    def _trend_direction(self, candles: List[Candle], period: int = 5) -> str:
        if len(candles) < period * 2:
            return "neutral"
        recent = np.mean([c.close for c in candles[-period:]])
        previous = np.mean([c.close for c in candles[-period * 2:-period]])
        pct_change = (recent - previous) / previous if previous > 0 else 0
        if pct_change > 0.005:
            return "bullish"
        elif pct_change < -0.005:
            return "bearish"
        return "neutral"


# ============================================================
# CONFIG PRESETS
# ============================================================

CRYPTO_15M_CONFIG = {
    # Accumulation
    "acc_min_bars": 15,
    "acc_max_bars": 100,
    "acc_compression_threshold": 0.65,
    "acc_eq_tolerance_pct": 0.15,
    # Manipulation
    "manip_min_penetration_pct": 10,
    "manip_max_bars": 8,
    "manip_require_close_beyond": True,
    "manip_volume_spike_mult": 1.5,
    # Distribution
    "dist_displacement_body_ratio": 0.65,
    "dist_max_bars_to_confirm": 5,
    # FVG
    "fvg_min_size_atr_pct": 0.12,
    # Entry
    "entry_depth_fvg": 0.50,
    "entry_depth_ifvg": 0.50,
    "entry_depth_ob": 0.50,
    "sl_buffer_atr_mult": 0.2,
    # Scoring
    "base_score": 70,
    "min_score": 70,
    "min_rr": 2.0,
    # TP
    "tp1_r": 0.8,
    "tp2_r": 2.5,
}

CRYPTO_1H_CONFIG = {
    **CRYPTO_15M_CONFIG,
    "acc_min_bars": 12,
    "acc_max_bars": 60,
    "manip_max_bars": 5,
    "dist_max_bars_to_confirm": 3,
}

FOREX_15M_CONFIG = {
    **CRYPTO_15M_CONFIG,
    "acc_compression_threshold": 0.60,
    "manip_min_penetration_pct": 8,
    "manip_volume_spike_mult": 1.3,
    "dist_displacement_body_ratio": 0.60,
}


# ============================================================
# USAGE
# ============================================================

if __name__ == "__main__":
    print("=" * 60)
    print("TradeAI — PO3/AMD Concept Module")
    print("=" * 60)
    print()
    print("Pipeline:")
    print("  Phase 1: Accumulation (ATR compression, equal levels)")
    print("  Phase 2: Manipulation (BSL/SSL sweep, FVG/OB in leg)")
    print("  Phase 3: Distribution (displacement, MSS, IFVG)")
    print("  Entry  : MSS_FVG > IFVG > FVG_retrace > OB > displacement")
    print()
    print("Configs available:")
    print("  CRYPTO_15M_CONFIG  — default, crypto 15m charts")
    print("  CRYPTO_1H_CONFIG   — crypto 1h charts")
    print("  FOREX_15M_CONFIG   — forex 15m charts")
    print()
    print("Integration:")
    print("  1. from concepts.po3_amd import PO3Adapter, CRYPTO_15M_CONFIG")
    print("  2. adapter = PO3Adapter(CRYPTO_15M_CONFIG)")
    print("  3. signal = adapter.detect(c15m, c1h, c4h, btc4h, token)")
    print("  4. if signal: signals.append(signal)")
