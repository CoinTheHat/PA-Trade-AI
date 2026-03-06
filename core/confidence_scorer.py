"""
Confidence Score Calculator — base score from strategy + bonus/penalty adjustments.

Base score comes from the strategy itself.
Bonuses/penalties applied for confluence, kill zones, multi-TF alignment, etc.
Final score = base_score + bonuses - penalties, clamped 0-100. Purely rule-based.

NOTE: This scorer is used by the Strategy pipeline (strategies/*.py -> signal_engine.py).
The PA Engine (pa_engine.py) has its own _score_match() scoring system with different
weights and bonuses. Both systems use threshold=70 by default.
"""

from dataclasses import dataclass, field
from enum import Enum

from core.utils import get_logger

logger = get_logger(__name__)


class SignalStrength(Enum):
    STRONG = "strong"  # >= 80
    MODERATE = "moderate"  # >= 60
    WEAK = "weak"  # < 60


@dataclass
class ConfidenceBreakdown:
    base_score: float  # from strategy
    kill_zone_bonus: float  # +8 if in kill zone (forex only)
    htf_confluence_bonus: float  # +4 if HTF FVG/OB confluence
    multi_tf_alignment_bonus: float  # +8 max if 3/3 TF alignment
    multi_tf_conflict_penalty: float  # -4 max if HTF vs LTF conflict
    fvg_ob_overlap_bonus: float  # +6 if FVG+OB overlap
    recent_sweep_bonus: float  # +4 if sweep in last 10 candles
    high_volume_bonus: float  # +3 if high volume candle
    funding_extreme_bonus: float  # +5 if funding z-score > 2σ (crypto only)
    oi_divergence_bonus: float  # +5 if OI-price divergence (crypto only)
    vpoc_confluence_bonus: float  # +4 if FVG + HVN overlap (crypto only)
    total: int  # 0-100
    strength: SignalStrength

    def to_dict(self) -> dict:
        return {
            "base_score": self.base_score,
            "kill_zone_bonus": self.kill_zone_bonus,
            "htf_confluence_bonus": self.htf_confluence_bonus,
            "multi_tf_alignment_bonus": self.multi_tf_alignment_bonus,
            "multi_tf_conflict_penalty": self.multi_tf_conflict_penalty,
            "fvg_ob_overlap_bonus": self.fvg_ob_overlap_bonus,
            "recent_sweep_bonus": self.recent_sweep_bonus,
            "high_volume_bonus": self.high_volume_bonus,
            "funding_extreme_bonus": self.funding_extreme_bonus,
            "oi_divergence_bonus": self.oi_divergence_bonus,
            "vpoc_confluence_bonus": self.vpoc_confluence_bonus,
            "total": self.total,
            "strength": self.strength.value,
        }


def calculate_score(signal_data: dict) -> int:
    """Calculate confidence score (0-100) from signal analysis data."""
    breakdown = get_score_breakdown(signal_data)
    return breakdown.total


def get_score_breakdown(signal_data: dict) -> ConfidenceBreakdown:
    """Calculate detailed confidence breakdown.

    signal_data expected keys:
        base_score (int): base confidence from strategy (e.g. 75 for sweep_mss_fvg)
        in_kill_zone (bool)
        kill_zone_name (str)
        htf_ob_confluence (bool): HTF OB aligns with entry
        htf_fvg_confluence (bool): HTF FVG aligns with entry
        htf_trend (int): 1/-1/0
        mtf_trend (int): 1/-1/0
        ltf_trend (int): 1/-1/0
        signal_direction (int): 1/-1
        skip_bonuses (list[str]): bonuses to skip (already in strategy's base score)
        fvg_ob_overlap (bool): FVG and OB overlap at entry zone
        recent_sweep (bool): sweep in last 10 candles
        high_volume (bool): volume > 1.5x average
        # Legacy keys still supported for backward compatibility
        trend (int), active_fvgs, active_obs, sweep_occurred, etc.
    """
    # Base score from strategy
    base = float(signal_data.get("base_score", 50))

    # Bonuses that the strategy already bakes into its base score
    skip = set(signal_data.get("skip_bonuses", []))

    # --- Kill Zone bonus (+8) — Forex only ---
    kz_bonus = 0.0
    in_kz = signal_data.get("in_kill_zone", False)
    kz_name = signal_data.get("kill_zone_name", "")
    market_type = signal_data.get("market_type", "crypto")
    if in_kz and market_type == "forex":
        if kz_name in ("london", "new_york"):
            kz_bonus = 8.0
        elif kz_name in ("london_close", "asian"):
            kz_bonus = 4.0
        else:
            kz_bonus = 2.0

    # --- HTF Confluence bonus (+4) ---
    htf_conf_bonus = 0.0
    if signal_data.get("htf_ob_confluence", False) or signal_data.get("htf_fvg_confluence", False):
        htf_conf_bonus = 4.0

    # --- Multi-TF Alignment (gradient scoring, max +8 / min -4) ---
    # Each TF scored independently: aligned=full, ranging=30%, conflict=-50%
    # Weights: HTF=4, MTF=3, LTF=1 (total max = 8)
    htf_trend = signal_data.get("htf_trend", signal_data.get("trend", 0))
    mtf_trend = signal_data.get("mtf_trend", 0)
    ltf_trend = signal_data.get("ltf_trend", 0)
    direction = signal_data.get("signal_direction", 0)

    def _tf_score(trend: int, weight: float) -> float:
        if trend == direction:
            return weight          # Aligned: full weight
        elif trend == 0:
            return weight * 0.3    # Ranging: partial (doesn't block)
        else:
            return -weight * 0.5   # Conflict: penalty (doesn't kill)

    mtf_align_bonus = 0.0
    mtf_conflict_penalty = 0.0
    tf_total = _tf_score(htf_trend, 4.0) + _tf_score(mtf_trend, 3.0) + _tf_score(ltf_trend, 1.0)
    if tf_total >= 0:
        mtf_align_bonus = tf_total
    else:
        mtf_conflict_penalty = tf_total

    # --- FVG + OB overlap (+6) ---
    fvg_ob_bonus = 0.0
    if signal_data.get("fvg_ob_overlap", False) and "fvg_ob_overlap" not in skip:
        fvg_ob_bonus = 6.0

    # --- Recent sweep bonus (+4) ---
    sweep_bonus = 0.0
    if signal_data.get("recent_sweep", signal_data.get("sweep_occurred", False)) and "recent_sweep" not in skip:
        sweep_bonus = 4.0

    # --- High volume bonus (+3) ---
    vol_bonus = 0.0
    if signal_data.get("high_volume", False):
        vol_bonus = 3.0

    # --- Crypto-specific bonuses ---
    funding_bonus = 0.0
    if signal_data.get("funding_extreme", False) and market_type == "crypto" and "funding_extreme" not in skip:
        funding_bonus = 5.0

    oi_div_bonus = 0.0
    if signal_data.get("oi_divergence", False) and market_type == "crypto" and "oi_divergence" not in skip:
        oi_div_bonus = 5.0

    vpoc_bonus = 0.0
    if signal_data.get("vpoc_confluence", False) and market_type == "crypto" and "vpoc_confluence" not in skip:
        vpoc_bonus = 4.0

    total = int(
        base
        + kz_bonus
        + htf_conf_bonus
        + mtf_align_bonus
        + mtf_conflict_penalty
        + fvg_ob_bonus
        + sweep_bonus
        + vol_bonus
        + funding_bonus
        + oi_div_bonus
        + vpoc_bonus
    )
    total = max(0, min(100, total))

    strength = classify_signal(total)

    breakdown = ConfidenceBreakdown(
        base_score=base,
        kill_zone_bonus=kz_bonus,
        htf_confluence_bonus=htf_conf_bonus,
        multi_tf_alignment_bonus=mtf_align_bonus,
        multi_tf_conflict_penalty=mtf_conflict_penalty,
        fvg_ob_overlap_bonus=fvg_ob_bonus,
        recent_sweep_bonus=sweep_bonus,
        high_volume_bonus=vol_bonus,
        funding_extreme_bonus=funding_bonus,
        oi_divergence_bonus=oi_div_bonus,
        vpoc_confluence_bonus=vpoc_bonus,
        total=total,
        strength=strength,
    )

    logger.debug(
        "Confidence score: %d (%s) — base=%.0f kz=%.0f htf_conf=%.0f mtf_align=%.0f "
        "mtf_conflict=%.0f fvg_ob=%.0f sweep=%.0f vol=%.0f "
        "funding=%.0f oi_div=%.0f vpoc=%.0f",
        total, strength.value, base, kz_bonus, htf_conf_bonus, mtf_align_bonus,
        mtf_conflict_penalty, fvg_ob_bonus, sweep_bonus, vol_bonus,
        funding_bonus, oi_div_bonus, vpoc_bonus,
    )

    return breakdown


def classify_signal(score: int) -> SignalStrength:
    """Classify signal strength from score.

    >= 80: STRONG
    >= 60: MODERATE
    <  60: WEAK
    """
    if score >= 80:
        return SignalStrength.STRONG
    elif score >= 60:
        return SignalStrength.MODERATE
    return SignalStrength.WEAK
