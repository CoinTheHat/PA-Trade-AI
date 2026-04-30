"""
Signal Validator — pre-emission checks for trade feasibility.

Features:
  1. TP1 Collapse: remove TP1 if too close to entry
  2. Commission + Slippage filter
  3. Rejection code diagnostics
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from core.utils import get_logger

logger = get_logger(__name__)


# ── Rejection Codes ──────────────────────────────────────────────────

class RejectionCode:
    """Machine-readable rejection codes for diagnostic system."""
    # Entry & Zone
    NO_ZONE_TOUCH = "R001"           # Price not touching zone
    ZONE_TOO_WIDE = "R002"           # Zone width > 2x ATR
    ZONE_MITIGATED = "R003"          # Zone already mitigated
    ZONE_QUALITY_LOW = "R004"        # Zone strength/quality too low
    NO_IMPULSE_RETEST = "R005"       # No impulse-and-retest pattern

    # Confirmation
    NO_LTF_CONFIRM = "R006"          # No LTF confirmation candle/BOS
    NO_MSB = "R007"                  # No Market Structure Break

    # Risk Management
    RISK_TOO_SMALL = "R008"          # Risk < 0.3 ATR
    RISK_TOO_LARGE = "R009"          # Risk > 3% of entry
    SL_MIN_DISTANCE = "R010"         # SL < 0.5% from entry
    RR_TOO_LOW = "R011"              # R:R below minimum
    TP_CAP_KILLED_RR = "R012"        # TP cap reduced RR below threshold

    # DOL & Targets
    NO_DOL_TARGETS = "R013"          # No structural TP targets found
    INSUFFICIENT_TARGETS = "R014"    # Less than 2 TP targets
    TP1_TOO_CLOSE = "R015"           # TP1 collapsed (< 0.5% from entry)

    # Commission & Feasibility
    COMMISSION_EXCEEDS_SL = "R016"   # Commission > 25% of SL distance
    NET_RR_BELOW_MIN = "R017"        # Net RR (after fees) < 1.0
    SLIPPAGE_UNFEASIBLE = "R018"     # Slippage makes trade unprofitable

    # Scoring & Trend
    SCORE_BELOW_MIN = "R019"         # Total score < 70
    COUNTER_TREND = "R020"           # Against HTF trend (hard reject)
    BTC_ANTI_CORR = "R021"           # BTC counter-trend for altcoins
    RANGE_BOUND_REJECT = "R022"      # Non-range concept in range

    # Sweep
    NO_SWEEP = "R023"                # No recent liquidity sweep
    SWEEP_QUALITY_LOW = "R024"       # Sweep quality score too low

    # Structural
    DUPLICATE_SIGNAL = "R025"        # Same setup already signaled
    COOLDOWN_ACTIVE = "R026"         # Pair cooldown not expired

    DESCRIPTIONS = {
        "R001": "Price not touching zone",
        "R002": "Zone too wide (>2x ATR)",
        "R003": "Zone already mitigated",
        "R004": "Zone quality/strength too low",
        "R005": "No impulse-and-retest pattern",
        "R006": "No LTF confirmation",
        "R007": "No Market Structure Break",
        "R008": "Risk too small (<0.3 ATR)",
        "R009": "Risk too large (>3% of entry)",
        "R010": "SL distance below minimum (0.5%)",
        "R011": "Risk/Reward below minimum",
        "R012": "TP cap reduced RR below threshold",
        "R013": "No structural TP targets found",
        "R014": "Less than 2 TP targets",
        "R015": "TP1 too close — collapsed",
        "R016": "Commission exceeds 25% of SL",
        "R017": "Net RR (after fees) below 1.0",
        "R018": "Slippage makes trade unfeasible",
        "R019": "Score below minimum threshold",
        "R020": "Counter-trend (hard reject)",
        "R021": "BTC anti-correlation (altcoin)",
        "R022": "Non-range concept in range market",
        "R023": "No recent liquidity sweep",
        "R024": "Sweep quality score too low",
        "R025": "Duplicate signal (already sent)",
        "R026": "Pair cooldown still active",
    }


@dataclass
class ValidationResult:
    """Result of signal validation."""
    passed: bool
    rejections: list[str] = field(default_factory=list)  # list of rejection codes
    modified: bool = False          # True if TPs were modified (collapse, etc.)
    entry_price: float = 0.0
    stop_loss: float = 0.0
    take_profit: list[float] = field(default_factory=list)
    risk_reward: float = 0.0
    net_rr: float = 0.0            # RR after commission+slippage
    details: dict = field(default_factory=dict)

    def add_rejection(self, code: str) -> None:
        self.rejections.append(code)

    @property
    def rejection_summary(self) -> str:
        """Human-readable rejection summary."""
        if not self.rejections:
            return "PASS"
        descs = [f"{c}: {RejectionCode.DESCRIPTIONS.get(c, '?')}" for c in self.rejections]
        return " | ".join(descs)


# ── TP1 Collapse ─────────────────────────────────────────────────────


def collapse_tp1(
    direction: str,
    entry: float,
    tps: list[float],
    min_tp1_dist_pct: float = 0.008,    # 0.8% minimum TP1 distance
    collapse_threshold_pct: float = 0.005,  # 0.5% — auto-collapse if closer
    min_tp1_rr: float = 0.8,            # minimum 0.8R for TP1
    risk: float = 0.0,
    concept_name: str = "",
) -> tuple[list[float], bool]:
    """Collapse TP1 if too close to entry.

    Rules:
    - If TP1 distance < 0.5% of entry → remove TP1, TP2 becomes sole target
    - TP1 minimum distance: 0.8% of entry
    - TP1 minimum: 0.8R

    Returns: (modified_tps, was_collapsed)
    """
    # Concept-aware collapse thresholds — tight-geometry concepts
    # use much smaller thresholds since their FVG CE entries are naturally close
    _CONCEPT_COLLAPSE = {
        "liq_sweep_cisd": 0.0015,   # 0.15% — FVG CE entry, tight geometry
    }
    if concept_name in _CONCEPT_COLLAPSE:
        collapse_threshold_pct = _CONCEPT_COLLAPSE[concept_name]
        min_tp1_dist_pct = min(min_tp1_dist_pct, collapse_threshold_pct * 2)

    if not tps or len(tps) < 2:
        return tps, False

    tp1 = tps[0]
    tp1_dist = abs(tp1 - entry)
    tp1_dist_pct = tp1_dist / entry if entry > 0 else 0

    # Auto-collapse: TP1 too close (< 0.5%) → set TP1 to 0.8R instead of removing
    if tp1_dist_pct < collapse_threshold_pct:
        if risk > 0:
            tp1_at_min_rr = (entry + risk * min_tp1_rr) if direction == "long" else (entry - risk * min_tp1_rr)
            logger.debug("TP1 too close (%.4f%%), moved to %.2fR: %.6f", tp1_dist_pct * 100, min_tp1_rr, tp1_at_min_rr)
            # Preserve all TPs (TP_mid + TP_final in 3-TP, TP2 in 2-TP)
            return [tp1_at_min_rr] + list(tps[1:]), True
        logger.debug("TP1 collapsed: dist=%.4f%% < %.1f%% threshold", tp1_dist_pct * 100, collapse_threshold_pct * 100)
        # Drop TP1 only — keep TP_mid/TP_final
        return list(tps[1:]), True

    # Check minimum distance (0.8%)
    if tp1_dist_pct < min_tp1_dist_pct:
        # Move TP1 to minimum distance, but cap at 1.5R max
        dist_to_use = entry * min_tp1_dist_pct
        if risk > 0 and (dist_to_use / risk) > 1.5:
            dist_to_use = risk * 1.5

        if direction == "long":
            new_tp1 = entry + dist_to_use
        else:
            new_tp1 = entry - dist_to_use
        # Guard: ensure TP1 doesn't cross TP2 (inversion)
        if len(tps) > 1:
            tp2 = tps[1]
            if direction == "long" and new_tp1 >= tp2:
                return tps, False  # can't fix without exceeding TP2
            if direction == "short" and new_tp1 <= tp2:
                return tps, False  # can't fix without crossing below TP2
        logger.debug("TP1 moved: %.2f → %.2f", tp1, new_tp1)
        return [new_tp1] + tps[1:], True

    # Check minimum R (1.0R)
    if risk > 0 and tp1_dist / risk < min_tp1_rr:
        # Move TP1 to minimum R, but cap at 1.5R max
        r_to_use = min(min_tp1_rr, 1.5)
        if direction == "long":
            new_tp1 = entry + risk * r_to_use
        else:
            new_tp1 = entry - risk * r_to_use
        # Make sure new TP1 doesn't exceed TP2
        if len(tps) > 1:
            tp2 = tps[1]
            if direction == "long" and new_tp1 >= tp2:
                return tps, False  # can't fix without exceeding TP2
            if direction == "short" and new_tp1 <= tp2:
                return tps, False
        logger.debug("TP1 moved to min 0.8R: %.2f → %.2f", tp1, new_tp1)
        return [new_tp1] + tps[1:], True

    return tps, False


# ── Commission + Slippage Check ──────────────────────────────────────


def check_commission_slippage(
    entry: float,
    sl: float,
    tps: list[float],
    direction: str,
    commission_rate: float = 0.001,  # 0.1% total (maker+taker combined for crypto)
    slippage_pct: float = 0.0005,    # 0.05% estimated slippage
    max_commission_vs_sl: float = 0.25,  # commission must be < 25% of SL distance
    min_net_rr: float = 1.0,         # minimum net RR after fees
) -> tuple[bool, dict]:
    """Check if trade is feasible after commission and slippage costs.

    Returns: (feasible, details_dict)
    """
    risk = abs(entry - sl)
    if risk <= 0:
        return False, {"reason": "zero_risk"}

    # Commission costs (round-trip: entry + exit)
    commission_cost = entry * commission_rate * 2  # buy + sell

    # Slippage cost (estimated)
    slippage_cost = entry * slippage_pct

    total_cost = commission_cost + slippage_cost

    # Calculate net RR first (needed by both R016 and R017 checks)
    if direction == "long":
        effective_entry = entry + slippage_cost
    else:
        effective_entry = entry - slippage_cost

    effective_risk = abs(effective_entry - sl)
    if effective_risk <= 0:
        return False, {"reason": "slippage_eliminates_risk"}

    # Weighted net RR (after fees):
    # 3-TP: 1/3 at TP1 + 1/3 at TP_mid + 1/3 at TP_final
    # 2-TP: 33% at TP1 + 67% at TP2 (legacy)
    if tps:
        tp1_dist = abs(tps[0] - effective_entry) - commission_cost
        if len(tps) >= 3:
            # 3-TP: weight all 3 equally
            tp_mid_dist = abs(tps[1] - effective_entry) - commission_cost
            tp_final_dist = abs(tps[2] - effective_entry) - commission_cost
            net_rr = (max(tp1_dist, 0) + max(tp_mid_dist, 0) + max(tp_final_dist, 0)) / 3 / effective_risk
        elif len(tps) >= 2:
            # 2-TP legacy
            tp2_dist = abs(tps[1] - effective_entry) - commission_cost
            net_rr = (0.33 * max(tp1_dist, 0) + 0.67 * max(tp2_dist, 0)) / effective_risk
        else:
            net_rr = tp1_dist / effective_risk if effective_risk > 0 else 0
    else:
        net_rr = 0

    rejections = []
    commission_vs_sl = total_cost / risk if risk > 0 else float("inf")

    # Check 1: Commission < 25% of SL distance (R016)
    if commission_vs_sl > max_commission_vs_sl:
        rejections.append("commission_exceeds_sl")

    # Check 2: Net RR after costs >= min_net_rr (R017)
    if net_rr < min_net_rr:
        rejections.append("net_rr_too_low")

    details = {
        "commission_cost": round(commission_cost, 4),
        "slippage_cost": round(slippage_cost, 4),
        "total_cost": round(total_cost, 4),
        "risk": round(risk, 4),
        "cost_vs_sl_pct": round(commission_vs_sl * 100, 2),
        "net_rr": round(net_rr, 2),
        "effective_entry": round(effective_entry, 4),
    }

    if rejections:
        details["reason"] = rejections[0]  # primary reason
        if "net_rr_too_low" in rejections:
            details["gross_rr"] = round(abs(tps[0] - entry) / risk if tps and risk > 0 else 0, 2)
        return False, details

    details["feasible"] = True
    return True, details


# ── Minimum SL Distance Check ───────────────────────────────────────


def check_min_sl_distance(
    entry: float,
    sl: float,
    min_sl_pct: float = 0.005,  # 0.5% minimum
) -> bool:
    """Check that SL is at least min_sl_pct away from entry."""
    if entry <= 0:
        return False
    dist_pct = abs(entry - sl) / entry
    return dist_pct >= min_sl_pct


# ── Full Validation Pipeline ─────────────────────────────────────────


def validate_signal(
    direction: str,
    entry: float,
    sl: float,
    tps: list[float],
    rr: float,
    atr: float = 0.0,
    commission_rate: float = 0.001,
    slippage_pct: float = 0.0005,
    concept_name: str = "",
) -> ValidationResult:
    """Run all validation checks on a signal before emission.

    Returns ValidationResult with pass/fail, rejection codes, and modified TPs.
    """
    result = ValidationResult(
        passed=True,
        entry_price=entry,
        stop_loss=sl,
        take_profit=list(tps),
        risk_reward=rr,
    )

    risk = abs(entry - sl)

    # 1. Min SL distance (0.5%)
    if not check_min_sl_distance(entry, sl):
        result.add_rejection(RejectionCode.SL_MIN_DISTANCE)
        result.passed = False

    # 2. TP1 Collapse
    new_tps, collapsed = collapse_tp1(direction, entry, list(tps), risk=risk, concept_name=concept_name)
    if collapsed:
        result.take_profit = new_tps
        result.modified = True
        result.details["tp1_collapsed"] = collapsed
        # Recalculate RR with new TPs — use LAST TP (TP_final in 3-TP, TP2 in 2-TP)
        # 2026-04-30: Was new_tps[1] which incorrectly picked TP_mid (1.5R) in 3-TP arrays,
        # causing valid setups (e.g. AVAX breaker rr=2.50) to be rejected with rr=1.50.
        if new_tps and risk > 0:
            final_tp = new_tps[-1]
            result.risk_reward = round(abs(final_tp - entry) / risk, 2)

    # 3. Commission + Slippage
    feasible, fee_details = check_commission_slippage(
        entry, sl, result.take_profit, direction,
        commission_rate=commission_rate,
        slippage_pct=slippage_pct,
    )
    result.details["fee_check"] = fee_details
    result.net_rr = fee_details.get("net_rr", rr)

    if not feasible:
        reason = fee_details.get("reason", "")
        if reason == "commission_exceeds_sl":
            result.add_rejection(RejectionCode.COMMISSION_EXCEEDS_SL)
        elif reason == "net_rr_too_low":
            result.add_rejection(RejectionCode.NET_RR_BELOW_MIN)
        else:
            result.add_rejection(RejectionCode.SLIPPAGE_UNFEASIBLE)
        result.passed = False

    return result
