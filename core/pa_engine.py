"""
Pure Price Action Engine — deterministic rule-based signal generation.

Replaces AI (LLM) decision-making with hard-coded PA rules derived from
ICT/SMC concepts (ALFA CRYPTO PDF reference). AI is only used for Turkish
commentary text AFTER the signal is generated.

Active entry strategies (Algola-style):
  1. FVG + POI Anchored  (FVG+POI overlap, entry at overlap edge)
  2. OB Retest            (Order Block proximal edge, classic ICT)
  3. FVG Retrace          (FVG CE midpoint entry, requires BOS/CHoCH)
  4. Displacement OB      (displacement candle open retest)
  5. POI Edge             (POI proximal edge, conservative)

NOTE: PA Engine scoring (_score_match) is independent of confidence_scorer.py.
confidence_scorer.py handles the Strategy pipeline (strategies/*.py).
Both systems use a default threshold of 70.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

import numpy as np
import pandas as pd

from core.utils import get_logger
from core.entry_optimizer import optimize_entry
from core.signal_validator import validate_signal, RejectionCode, collapse_tp1
from core.liquidity import best_sweep
from strategies.base_strategy import calc_atr, BaseStrategy
from strategies.algola_entries import (
    match_fvg_poi_anchored,
    match_fvg_retrace,
    match_displacement_ob,
    match_ob_retest,
    match_liq_sweep_cisd,
    match_breaker_block,
    match_sweep_mss,
    match_ifvg_entry,
    match_po3_amd,
    match_vshape_entry,
    match_vshape_extreme,
)

logger = get_logger(__name__)

# ── TF ordering helper ──────────────────────────────────────────────

_TF_MINUTES = {
    "1m": 1, "3m": 3, "5m": 5, "15m": 15, "30m": 30,
    "1h": 60, "2h": 120, "4h": 240, "6h": 360, "8h": 480,
    "12h": 720, "1d": 1440, "3d": 4320, "1w": 10080,
}


def _tf_order(key: str) -> int:
    return _TF_MINUTES.get(key, 9999)


def _resolve_tfs(df_dict: dict) -> tuple[str, str, str]:
    """Return (htf, mtf, ltf) keys sorted by period descending."""
    keys = sorted(df_dict.keys(), key=_tf_order, reverse=True)
    if len(keys) >= 3:
        return keys[0], keys[1], keys[2]
    if len(keys) == 2:
        return keys[0], keys[1], keys[1]
    return keys[0], keys[0], keys[0]


# ── Data classes ─────────────────────────────────────────────────────


@dataclass
class Zone:
    zone_type: str        # "ob", "breaker", "fvg", "ftr", "qml", "sr", "eq_level", "ote", "range", "tt3", "failure_swing"
    direction: int        # 1=demand/support, -1=supply/resistance
    top: float
    bottom: float
    strength: float       # detector-specific
    age: int              # bars since detection
    timeframe: str
    source_data: dict = field(default_factory=dict)
    zone_score: float = 0.0  # computed zone-level quality (0-10)

    @property
    def midpoint(self) -> float:
        return (self.top + self.bottom) / 2


@dataclass
class ConceptMatch:
    concept_name: str
    direction: str        # "long" / "short"
    primary_zone: Zone
    confluence_zones: list[Zone] = field(default_factory=list)
    confirmation_type: str = "zone_touch"
    entry_price: float = 0.0
    stop_loss: float = 0.0
    take_profit: list[float] = field(default_factory=list)
    risk_reward: float = 0.0
    base_score: int = 0
    confluence_bonus: int = 0
    total_score: int = 0
    trigger_reason: str = ""
    metadata: dict = field(default_factory=dict)


@dataclass
class LimitZone:
    """A zone where a limit order could be placed (price hasn't arrived yet)."""
    zone_type: str        # "ob", "fvg", "ftr", "breaker", "qml", "ote"
    direction: str        # "long" / "short"
    entry_price: float    # zone edge for limit entry
    stop_loss: float
    take_profit: list[float]
    risk_reward: float
    timeframe: str
    score: int            # 0-100 quality score
    distance_pct: float   # % distance from current price
    label: str            # display label


@dataclass
class FilteredMatch:
    """A setup that was found but didn't pass quality filters."""
    pair: str
    concept: str
    direction: str
    score: int
    risk_reward: float
    entry_price: float
    stop_loss: float
    take_profit: list[float]  # [TP1, TP2] for outcome tracking
    reason: str  # why it was filtered
    confirmation: str = ""
    timeframe: str = "15m"
    metadata: dict = field(default_factory=dict)  # score_breakdown for analysis


@dataclass
class PAEngineResult:
    matches: list[ConceptMatch] = field(default_factory=list)
    best_match: Optional[ConceptMatch] = None
    market_context: dict = field(default_factory=dict)
    limit_zones: list[LimitZone] = field(default_factory=list)
    filtered_matches: list[FilteredMatch] = field(default_factory=list)


# ── Concept base scores ─────────────────────────────────────────────

CONCEPT_SCORES = {
    "fvg_poi_anchored":   80,   # FVG+POI overlap — dual institutional footprint (DISABLED)
    "displacement_ob":    72,   # Plan A: was 79 → 72 (bonuses must be earned, not given)
    "ob_retest":          74,   # Order Block proximal edge retest — classic ICT (DISABLED)
    "fvg_retrace":        68,   # Plan A: was 76 → 68 (base low, bonuses push up)
    "poi_edge":           73,   # POI proximal edge — conservative, highest fill (DISABLED)
    "liq_sweep_cisd":     82,   # Liq Sweep → CISD → Inversed FVG entry (DISABLED)
    "breaker_block":      70,   # Breaker Block — mitigated OB retest (NEW)
    "sweep_mss":          72,   # Sweep + MSS + FVG — core ICT model (NEW)
    "ifvg_entry":         75,   # Inversion FVG — base 75
    "po3_amd":            72,   # Power of 3 / AMD — Accumulation-Manipulation-Distribution (NEW)
    "vshape_entry":       72,   # V-Shape + HTF zone confluence entry (disabled)
    "vshape_extreme":     74,   # FVG fail → V-shape → V-shape FVG entry (NEW)
}

# Concepts that already include certain features — skip double-counting bonuses
_SKIP_BONUS = {
    "fvg_poi_anchored": {"zone_confluence"},   # FVG+POI overlap IS the concept
    "displacement_ob": {"zone_confluence", "displacement"},  # Displacement+FVG IS the concept
    "liq_sweep_cisd": {"zone_confluence"},    # FVG is part of the chain
    "breaker_block": {"zone_confluence"},      # Breaker zone IS the concept
    "sweep_mss": {"zone_confluence", "recent_sweep"},  # Sweep is part of the chain
    "ifvg_entry": {"zone_confluence"},  # IFVG zone IS the concept
    "po3_amd": {"zone_confluence", "displacement", "recent_sweep"},  # PO3 has its own scoring
    "vshape_entry": {"zone_confluence"},  # HTF zone confluence IS the concept
    "vshape_extreme": {"zone_confluence"},  # V-shape FVG IS the concept
}

_MAX_BONUS = 25  # Maximum total bonus on top of base score (was 20, raised for engulfing+ZQ bonuses)

# ── Concept-specific factor weights (553-trade backtest calibration) ──
# Positive = bonus, Negative = penalty, "REJECT" = hard reject (score=0)
# Calibrated from 4×AI consensus on 120d backtest (BTC/ETH/SOL/INJ)
_CONCEPT_WEIGHTS = {
    "displacement_ob": {
        # Plan A (2026-03-20): data-driven from 83 live+NM trades
        # htf_trend: -3 (INVERSE correlation, live data confirms: aligned=46% WR vs neutral=68% WR)
        # 2026-03-26: htf_trend 0 (live: aligned 46% WR, neutral 68% — bonus removed, penalty removed)
        # counter_trend: REJECT → -5 penalty (live NM: 7 TP2 missed, backtest: 85.6% WR)
        "htf_trend": 0, "mtf_trend": -1, "ltf_trend": 0,
        "recent_sweep": 3, "premium_discount": -2,
        "counter_trend": "REJECT",  # 2026-04-01: live data 0 TP2 in CT, all concepts REJECT
        "btc_conflict": 0, "mtf_against": -2,
        "no_sweep": 3, "ranging": -3, "wrong_pd": -3,
    },
    "fvg_retrace": {
        # 240d backtest: 93.7% WR, +622R. btc_conflict 93.5% WR, counter_trend 93.5% WR
        # 2026-04-01: live CT active pairs -1.79%, 0 TP2, 2 SL → REJECT
        "htf_trend": 2, "mtf_trend": 3, "ltf_trend": 3,
        "recent_sweep": 3, "premium_discount": 3,
        "counter_trend": "REJECT",
        "btc_conflict": 0, "mtf_against": 0,
        "ranging": 0,
    },
    "ob_retest": {
        "htf_trend": 3, "mtf_trend": 2, "ltf_trend": 3,
        "recent_sweep": 3, "premium_discount": 1,
        "counter_trend": "REJECT",
        "btc_conflict": -3, "mtf_against": -2,
    },
    "liq_sweep_cisd": {
        "htf_trend": 3, "mtf_trend": 2, "ltf_trend": 2,
        "recent_sweep": 3, "premium_discount": 1,
        "counter_trend": "REJECT",
        "btc_conflict": -3, "mtf_against": -2,
    },
    "breaker_block": {
        "htf_trend": 3, "mtf_trend": 2, "ltf_trend": 2,
        "recent_sweep": 3, "premium_discount": 2,
        "counter_trend": "REJECT",
        "btc_conflict": "REJECT", "mtf_against": -2,
    },
    "sweep_mss": {
        "htf_trend": 2, "mtf_trend": 2, "ltf_trend": 2,
        "recent_sweep": 0,
        "premium_discount": 3,
        "counter_trend": "REJECT",
        "btc_conflict": 0, "mtf_against": -2,
    },
    "ifvg_entry": {
        "htf_trend": 2, "mtf_trend": 2, "ltf_trend": 3,
        "recent_sweep": 3,
        "premium_discount": 3,
        "counter_trend": "REJECT",
        "btc_conflict": "REJECT",
        "mtf_against": -4,
    },
    "po3_amd": {
        "htf_trend": 2, "mtf_trend": 0, "ltf_trend": 0,
        "recent_sweep": 0,
        "premium_discount": 0,
        "counter_trend": "REJECT",
        "btc_conflict": -3, "mtf_against": -2,
    },
    "vshape_entry": {
        "htf_trend": 3, "mtf_trend": 2, "ltf_trend": 1,
        "recent_sweep": 2,
        "premium_discount": 1,
        "counter_trend": "REJECT",
        "btc_conflict": -3, "mtf_against": -2,
        "ranging": -2, "wrong_pd": -1, "no_sweep": 0,
    },
    "vshape_extreme": {
        "htf_trend": 2, "mtf_trend": 2, "ltf_trend": 3,
        "recent_sweep": 3,
        "premium_discount": 3,
        "counter_trend": -3,      # DEBUG: penalty, not reject — reversal konsepti
        "btc_conflict": -3, "mtf_against": -4,
        "ranging": -3, "wrong_pd": -1, "no_sweep": 0,
    },
}
_DEFAULT_WEIGHTS = {
    "htf_trend": 3, "mtf_trend": 2, "ltf_trend": 2,
    "recent_sweep": 3, "premium_discount": 1,
    "counter_trend": -3,
    "btc_conflict": -3, "mtf_against": -2,
    "ranging": -2, "wrong_pd": -1, "no_sweep": -2,
}


# ═════════════════════════════════════════════════════════════════════
#  PA Engine
# ═════════════════════════════════════════════════════════════════════


class PAEngine:
    """Pure Price Action rule engine — replaces AI decision making."""

    def __init__(self, config: dict, risk_config: dict | None = None, **kwargs):
        self.config = config
        self.risk_config = risk_config or {}
        self.min_rr = self.risk_config.get(
            "min_rr", self.risk_config.get("min_risk_reward", 2.0)
        )
        self.min_score = config.get("pa_engine_min_score", 70)
        # Bitget mainnet maker fee = %0.02 per side. Was 0.001 (5x too high)
        # which made R017 reject borderline-but-profitable setups (e.g. ETH fvg_retrace
        # 2026-04-29: score=80 RR=2.50 rejected with "Net RR < 1.0").
        self._commission_rate = self.risk_config.get("commission_rate", 0.0002)
        self._slippage_pct = self.risk_config.get("slippage_pct", 0.0005)

    # ── Public API ───────────────────────────────────────────────────

    def scan(
        self,
        df_dict: dict[str, pd.DataFrame],
        pair: str,
        market_type: str = "crypto",
        btc_df: pd.DataFrame | None = None,
        force: bool = False,
    ) -> PAEngineResult:
        """Main entry: scan all TFs for tradeable PA setups."""
        htf, mtf, ltf = _resolve_tfs(df_dict)
        ltf_df = df_dict.get(ltf)
        if ltf_df is None or len(ltf_df) < 30:
            return PAEngineResult()

        context = self._build_market_context(df_dict, htf, mtf, ltf, btc_df)
        context["pair"] = pair
        zones = self._collect_zones(df_dict, htf, mtf, ltf)
        current_price = float(ltf_df["close"].iloc[-1])
        atr = calc_atr(ltf_df, 14)

        # ZONE_DBG: per-TF/per-type zone counts (DEBUG — açmak için logger seviyesini düşür)
        if logger.isEnabledFor(10):  # logging.DEBUG
            _zc: dict[tuple[str, str], int] = {}
            for _z in zones:
                _zc[(_z.timeframe, _z.zone_type)] = _zc.get((_z.timeframe, _z.zone_type), 0) + 1
            if _zc:
                _summary = ",".join(f"{tf}/{zt}={n}" for (tf, zt), n in sorted(_zc.items()))
                logger.debug("ZONE_DBG: %s total=%d | %s", pair, len(zones), _summary)
            else:
                logger.debug("ZONE_DBG: %s total=0 (no zones collected, htf=%s mtf=%s ltf=%s)", pair, htf, mtf, ltf)

        matches: list[ConceptMatch] = []
        # Concept ID → matcher; filtered by active_concepts config if set
        # Algola entry strategies (replace legacy matchers)
        _self = self  # capture for lambdas
        _all_matchers = {
            "fvg_poi_anchored": lambda z, d, c, p, a: match_fvg_poi_anchored(z, d, c, p, a, _self),
            "ob_retest": lambda z, d, c, p, a: match_ob_retest(z, d, c, p, a, _self),
            "fvg_retrace": lambda z, d, c, p, a: match_fvg_retrace(z, d, c, p, a, _self),
            "displacement_ob": lambda z, d, c, p, a: match_displacement_ob(z, d, c, p, a, _self),
            "liq_sweep_cisd": lambda z, d, c, p, a: match_liq_sweep_cisd(z, d, c, p, a, _self),
            "breaker_block": lambda z, d, c, p, a: match_breaker_block(z, d, c, p, a, _self),
            "sweep_mss": lambda z, d, c, p, a: match_sweep_mss(z, d, c, p, a, _self),
            "ifvg_entry": lambda z, d, c, p, a: match_ifvg_entry(z, d, c, p, a, _self),
            "vshape_entry": lambda z, d, c, p, a: match_vshape_entry(z, d, c, p, a, _self),
            "vshape_extreme": lambda z, d, c, p, a: match_vshape_extreme(z, d, c, p, a, _self),
            # "po3_amd": disabled — 240d backtest: -225R, %47 WR
        }
        # Aliases: config-level concept IDs → PA engine IDs
        _aliases = {
            "sweep_fvg": "fvg_retrace",
            "po3_crypto": "displacement_ob",
            # Legacy → Algola mapping
            "liq_sweep_reversal": "fvg_retrace",
            "po3_amd": "displacement_ob",
        }
        active_concepts = self.config.get("active_concepts")
        if active_concepts:
            expanded = set(active_concepts)
            for cid in list(expanded):
                if cid in _aliases:
                    expanded.add(_aliases[cid])
            matchers = [fn for cid, fn in _all_matchers.items() if cid in expanded]
            if not matchers:
                logger.warning("No PA concepts match active_concepts — using all")
                matchers = list(_all_matchers.values())
        else:
            matchers = list(_all_matchers.values())
        per_concept_counts = {}
        for fn in matchers:
            try:
                results = fn(zones, df_dict, context, current_price, atr)
                matches.extend(results)
                if results:
                    for r in results:
                        per_concept_counts[r.concept_name] = per_concept_counts.get(r.concept_name, 0) + 1
            except Exception as e:
                fn_name = getattr(fn, "__name__", str(fn))
                logger.warning("Concept matcher %s failed for %s: %s", fn_name, pair, e, exc_info=True)

        if not matches:
            logger.debug("PA_DBG %s: 0 raw matches from %d matchers (zones=%d, price=%.2f, htf=%s mtf=%s ltf=%s)",
                         pair, len(matchers), len(zones), current_price, htf, mtf, ltf)

        # Score all matches
        for m in matches:
            self._score_match(m, context, zones, current_price, atr, market_type, df_dict)

        # DEBUG: show raw matches before filtering (with rejection reasons)
        if matches:
            details = []
            for m in matches:
                bd = m.metadata.get("score_breakdown", {})
                rejected = bd.get("rejected", "")
                confirm = m.confirmation_type
                info = f"{m.concept_name}(s={m.total_score},rr={m.risk_reward:.2f},{confirm}"
                if rejected:
                    info += f",REJ={rejected}"
                info += ")"
                details.append(info)
                # Full breakdown for debugging
                bd_items = {k: v for k, v in bd.items() if k != "rejected" and v != 0}
                logger.info("PA_DBG: %s %s breakdown: %s", pair, m.concept_name, bd_items)
            logger.info("PA_DBG: raw=%d | %s", len(matches), details)

        # Per-concept min RR overrides (match algola_entries.py internal thresholds)
        _concept_min_rr: dict[str, float] = {
            "displacement_ob": 1.8,
            "fvg_retrace": 1.8,
        }

        # ── Track filtered (near-miss) setups ──
        _filtered: list[FilteredMatch] = []

        def _add_filtered(m, reason: str) -> None:
            bd = m.metadata.get("score_breakdown", {})
            rej = bd.get("rejected", "")
            # Cap TPs like live system (TP1 max 0.8R, TP2 max 2.5R)
            risk = abs(m.entry_price - m.stop_loss)
            tp_list = list(m.take_profit) if m.take_profit else []
            d_int = 1 if m.direction == "long" else -1
            # Guarantee 2 TPs before capping
            if risk > 0 and len(tp_list) < 2:
                tp1_f = round(m.entry_price + 0.8 * risk * d_int, 8)
                tp2_f = round(m.entry_price + 2.5 * risk * d_int, 8)
                if len(tp_list) == 1:
                    existing = tp_list[0]
                    if abs(existing - m.entry_price) > abs(tp1_f - m.entry_price):
                        tp_list = [tp1_f, existing]
                    else:
                        tp_list = [tp1_f, tp2_f]
                else:
                    tp_list = [tp1_f, tp2_f]
            if risk > 0 and len(tp_list) >= 1:
                tp1_r = abs(tp_list[0] - m.entry_price) / risk
                if tp1_r > 0.8:
                    tp_list[0] = round(m.entry_price + 0.8 * risk * d_int, 8)
            if risk > 0 and len(tp_list) >= 2:
                tp2_r = abs(tp_list[1] - m.entry_price) / risk
                if tp2_r > 2.5:
                    tp_list[1] = round(m.entry_price + 2.5 * risk * d_int, 8)
            # Capped RR — skip if RR<2.0 after cap (RR always TP_final-based = tp_list[1] in 2-TP)
            capped_rr = abs(tp_list[1] - m.entry_price) / risk if risk > 0 and len(tp_list) >= 2 else m.risk_reward
            if capped_rr < 2.0:
                return
            # ── 3-TP near-miss: insert TP_mid (1.5R) between TP1 and TP_final ──
            # This makes filtered_signals tp_count=3 same as valid signals,
            # enabling accurate 3-TP outcome tracking for near-miss simulation.
            tp_mid_cap_r = self.config.get("tp_mid_cap_r", 1.5)
            if risk > 0 and len(tp_list) >= 2 and capped_rr >= tp_mid_cap_r + 0.05:
                tp_mid_price = round(m.entry_price + tp_mid_cap_r * risk * d_int, 8)
                # Insert at index 1 → [tp1, tp_mid, tp_final]
                tp_list = [tp_list[0], tp_mid_price, tp_list[1]]
            # Use would_be_score if hard-rejected (real score, not 0)
            real_score = bd.get("would_be_score", m.total_score) or m.total_score
            _filtered.append(FilteredMatch(
                pair=pair,
                concept=m.concept_name,
                direction=m.direction,
                score=real_score,
                risk_reward=round(capped_rr, 2),
                entry_price=m.entry_price,
                stop_loss=m.stop_loss,
                take_profit=tp_list,
                reason=f"{reason}" + (f" | hard_reject={rej}" if rej else ""),
                confirmation=m.confirmation_type or "",
                timeframe=ltf,
                metadata=bd,
            ))

        # Filter (relaxed in force mode for /analyze)
        _concept_min_score = {"poi_edge": 78}
        if force:
            valid = [m for m in matches if m.risk_reward >= 1.0 and m.total_score > 0]
        else:
            valid = []
            for m in matches:
                min_rr = _concept_min_rr.get(m.concept_name, self.min_rr)
                min_sc = _concept_min_score.get(m.concept_name, self.min_score)
                if m.risk_reward >= min_rr and m.total_score >= min_sc:
                    valid.append(m)
                else:
                    reasons = []
                    if m.total_score < min_sc:
                        reasons.append(f"score {m.total_score}<{min_sc}")
                    if m.risk_reward < min_rr:
                        reasons.append(f"RR {m.risk_reward:.2f}<{min_rr}")
                    _add_filtered(m, " & ".join(reasons))

        if matches and not valid:
            logger.info("PA_DBG: ALL FILTERED — min_rr=%s, min_score=%s", self.min_rr, self.min_score)

        valid.sort(key=lambda m: -m.total_score)

        # ── TP Cap: clamp take-profits to realistic R multiples ──
        pre_cap_rrs = {id(m): m.risk_reward for m in valid}
        for m in valid:
            self._cap_take_profits(m, ltf=ltf)
        # Re-filter: TP2 cap (4.0R) may have reduced RR
        # RR is now TP2-based, so TP1 cap doesn't affect it
        _post_cap_rr = 1.0 if force else self.min_rr
        pre_tp_cap = valid[:]
        valid = [
            m for m in valid
            if m.risk_reward >= _post_cap_rr
        ]
        for m in pre_tp_cap:
            if m not in valid:
                _add_filtered(m, f"tp_cap RR {m.risk_reward:.2f}<{_post_cap_rr}")

        if valid:
            logger.info("PA_DBG: valid=%d → %s score=%d rr=%.2f", len(valid), valid[0].concept_name, valid[0].total_score, valid[0].risk_reward)

        # ── Signal Validation: TP1 Collapse + Commission/Slippage check ──
        # R016 (commission vs SL) is too blunt for crypto tight-SL setups (0.5-1.0% SL)
        # R017 (weighted net_rr with 0.33*TP1 + 0.67*TP2) is the real profitability guard
        # R010 (SL_MIN_DISTANCE) is kept active — must enforce 0.5% min SL
        validated = []
        for m in valid:
            vr = validate_signal(
                direction=m.direction,
                entry=m.entry_price,
                sl=m.stop_loss,
                tps=m.take_profit,
                rr=m.risk_reward,
                atr=atr,
                commission_rate=self._commission_rate,
                slippage_pct=self._slippage_pct,
                concept_name=m.concept_name,
            )
            # Skip R016 for all concepts; skip R010 for liq_sweep_cisd
            # (5-stage chain uses sweep-level SL which can be < 0.5% on BTC 15m)
            _skip_codes = {RejectionCode.COMMISSION_EXCEEDS_SL}
            if m.concept_name == "liq_sweep_cisd":
                _skip_codes.add(RejectionCode.SL_MIN_DISTANCE)
            if not vr.passed:
                vr.rejections = [
                    r for r in vr.rejections
                    if r not in _skip_codes
                ]
                if not vr.rejections:
                    vr.passed = True
            if vr.modified:
                m.take_profit = vr.take_profit
                m.risk_reward = vr.risk_reward
                m.metadata["tp1_collapsed"] = vr.details.get("tp1_collapsed", False)
            if vr.passed:
                # Post-validation RR check: collapse may have reduced RR
                if m.risk_reward < self.min_rr and not force:
                    logger.info("VALIDATE_REJ: %s %s %s — post_collapse RR %.2f<%s",
                                pair, m.concept_name, m.direction, m.risk_reward, self.min_rr)
                    _add_filtered(m, f"post_collapse RR {m.risk_reward:.2f}<{self.min_rr}")
                    continue
                m.metadata["net_rr"] = vr.net_rr
                m.metadata["fee_details"] = vr.details.get("fee_check", {})
                validated.append(m)
            else:
                m.metadata["rejection_codes"] = vr.rejections
                logger.info("VALIDATE_REJ: %s %s %s — %s",
                            pair, m.concept_name, m.direction, vr.rejection_summary)
                _add_filtered(m, f"validation: {vr.rejection_summary}")
        # Re-filter by min RR after validation changes (per-concept overrides apply)
        pre_final = validated[:]
        valid = [
            m for m in validated
            if m.risk_reward >= _concept_min_rr.get(m.concept_name, _post_cap_rr)
        ]
        for m in pre_final:
            if m not in valid:
                logger.info("VALIDATE_REJ: %s %s %s — post_validation RR %.2f<min",
                            pair, m.concept_name, m.direction, m.risk_reward)
                _add_filtered(m, f"post_validation RR {m.risk_reward:.2f}<min")

        # Collect pending limit zones in force (analyze) mode
        limit_zones: list[LimitZone] = []
        if force:
            matched_zones = {id(m.primary_zone) for m in valid}
            limit_zones = self._collect_limit_zones(
                zones, matched_zones, context, current_price, atr, df_dict,
            )

        return PAEngineResult(
            matches=valid,
            best_match=valid[0] if valid else None,
            market_context=context,
            limit_zones=limit_zones,
            filtered_matches=_filtered,
        )

    # ── TP Cap ──────────────────────────────────────────────────────

    def _cap_take_profits(self, m: ConceptMatch, ltf: str = "15m") -> None:
        """Cap TP1/TP_mid/TP_final at configurable R multiples (3-TP system).

        TP1:      nearest DOL, capped at tp1_cap_r (default 0.8R) — 1/3 size partial
        TP_mid:   FIXED at tp_mid_cap_r (default 1.5R) — 1/3 size partial
        TP_final: first DOL/S/R beyond TP1, capped at tp2_cap_r (default 2.5R) — last 1/3

        Returns m.take_profit = [tp1, tp_mid, tp_final] (3 elements)
        Risk_reward calculated from TP_final distance.
        """
        if not m.take_profit or m.stop_loss == 0 or m.entry_price == 0:
            return
        risk = abs(m.entry_price - m.stop_loss)
        if risk <= 0:
            return

        is_long = m.direction == "long"

        # Configurable TP caps (CLI override for A/B testing)
        tp1_max_r = self.config.get("tp1_cap_r", 0.8)

        # TP1: nearest DOL, capped at MAX tp1_max_r (partial close + BE protection)
        if m.take_profit:
            raw_tp1 = m.take_profit[0]
        else:
            raw_tp1 = m.entry_price + (risk * tp1_max_r if is_long else -risk * tp1_max_r)

        if is_long:
            max_tp1 = m.entry_price + risk * tp1_max_r
            tp1 = round(min(raw_tp1, max_tp1), 8)
        else:
            min_tp1 = m.entry_price - risk * tp1_max_r
            tp1 = round(max(raw_tp1, min_tp1), 8)

        # TP2: first DOL target beyond TP1, capped at 4.0R
        # Skip [0] (TP1 candidate) — after capping, it can falsely qualify as TP2
        tp2 = None
        for tp in m.take_profit[1:]:
            if is_long and tp > tp1 + risk * 0.1:
                tp2 = tp
                break
            elif not is_long and tp < tp1 - risk * 0.1:
                tp2 = tp
                break

        tp2_cap_r = self.config.get("tp2_cap_r", 4.0)

        if tp2 is None:
            # No DOL beyond TP1 → next S/R at min(2.5R, tp2_cap_r)
            fallback_r = min(2.5, tp2_cap_r)
            if is_long:
                tp2 = round(m.entry_price + risk * fallback_r, 8)
            else:
                tp2 = round(m.entry_price - risk * fallback_r, 8)

        # Cap TP2 at tp2_cap_r
        tp2_rr = abs(tp2 - m.entry_price) / risk
        if tp2_rr > tp2_cap_r:
            if is_long:
                tp2 = round(m.entry_price + risk * tp2_cap_r, 8)
            else:
                tp2 = round(m.entry_price - risk * tp2_cap_r, 8)

        # Log if cap was applied
        raw_tp1_r = abs(raw_tp1 - m.entry_price) / risk if risk > 0 else 0
        if raw_tp1_r > tp1_max_r + 0.01:
            logger.info(
                "TP_CAP: %s TP1 %.2fR capped to %.1fR (ltf=%s)",
                m.concept_name, raw_tp1_r, tp1_max_r, ltf,
            )

        # ── TP_mid (3-TP system, 2026-04-29) ──
        # FIXED 1.5R intermediate level between TP1 and TP_final.
        # Captures profit before MM fade at TP_final (resistance/support tagging behavior).
        tp_mid_r = self.config.get("tp_mid_cap_r", 1.5)
        if is_long:
            tp_mid = round(m.entry_price + risk * tp_mid_r, 8)
        else:
            tp_mid = round(m.entry_price - risk * tp_mid_r, 8)

        # Edge case: if tp2 (TP_final) < tp_mid, skip TP_mid (fall back to 2-TP).
        # Should never happen given min_rr=2.0 filter, but safety check.
        tp_final_r = abs(tp2 - m.entry_price) / risk
        if tp_final_r < tp_mid_r + 0.05:
            # TP_final too close to or below TP_mid — use 2-TP layout
            m.take_profit = [tp1, tp2]
            logger.warning(
                "TP_3TP_SKIP: %s TP_final %.2fR <= TP_mid %.2fR — using 2-TP fallback",
                m.concept_name, tp_final_r, tp_mid_r,
            )
        else:
            m.take_profit = [tp1, tp_mid, tp2]

        # Safety: guarantee at least 2 TPs (3 normally, 2 in edge case)
        if len(m.take_profit) < 2:
            tp1_safe = round(m.entry_price + risk * 0.8 * (1 if is_long else -1), 8)
            tp_mid_safe = round(m.entry_price + risk * 1.5 * (1 if is_long else -1), 8)
            tp_final_safe = round(m.entry_price + risk * 2.5 * (1 if is_long else -1), 8)
            m.take_profit = [tp1_safe, tp_mid_safe, tp_final_safe]
            logger.warning("TP_SAFETY: %s forced 3 TPs (was %d)", m.concept_name, len(m.take_profit))

        # RR = TP_final distance (setup quality measure), TP1/TP_mid are partial closes
        tp_final_rr_val = abs(tp2 - m.entry_price) / risk
        m.risk_reward = round(tp_final_rr_val, 2)

    # ── Limit Zone Collection (for /analyze) ─────────────────────────

    def _collect_limit_zones(
        self,
        zones: list[Zone],
        matched_zone_ids: set,
        context: dict,
        current_price: float,
        atr: float,
        df_dict: dict,
    ) -> list[LimitZone]:
        """Find zones where limit orders could be placed.

        Only returns zones that:
        - Price hasn't reached yet (not already matched)
        - Are within 5% of current price
        - Are in the trend direction or neutral
        """
        from strategies.base_strategy import BaseStrategy

        htf_trend = context.get("htf_trend", 0)
        results: list[LimitZone] = []

        # TF weight for scoring
        _TF_WEIGHT = {"1w": 5, "1d": 4, "4h": 3, "1h": 2, "15m": 1, "5m": 0}
        # Only zone types used by active Algola strategies
        _ALLOWED_ZONES = {"ob", "fvg", "ftr", "breaker", "ifvg"}
        # Zone type base quality
        _ZONE_QUALITY = {
            "ob": 8, "fvg": 6, "ftr": 7, "breaker": 7, "ifvg": 7,
        }

        ltf_key = context.get("ltf", "15m")
        mtf_key = context.get("mtf", "1h")
        ltf_df = df_dict.get(ltf_key)
        mtf_df = df_dict.get(mtf_key)

        for z in zones:
            if id(z) in matched_zone_ids:
                continue
            if z.zone_type not in _ALLOWED_ZONES:
                continue

            # Determine trade direction from zone
            if z.direction == 1:
                direction = "long"
                entry = z.top  # buy at zone top
                sl = z.bottom - atr * 0.3
                if entry >= current_price:
                    continue  # demand zone above price = no long
                dist_pct = (current_price - entry) / current_price * 100
            else:
                direction = "short"
                entry = z.bottom  # sell at zone bottom
                sl = z.top + atr * 0.3
                if entry <= current_price:
                    continue  # supply zone below price = no short
                dist_pct = (entry - current_price) / current_price * 100

            # Within 5% of current price
            if dist_pct > 5.0 or dist_pct < 0.1:
                continue

            # NOTE: Counter-trend zones are no longer hard-filtered here.
            # Scoring in _score_match applies graduated penalties instead,
            # so reversal OBs (CHoCH-based) can pass with enough confluence.

            # Reject if structural SL too close (< 0.5%) — don't force minimum
            min_sl_dist = entry * 0.005
            if direction == "long" and (entry - sl) < min_sl_dist:
                continue
            elif direction == "short" and (sl - entry) < min_sl_dist:
                continue

            risk = abs(entry - sl)
            if risk <= 0 or risk / entry > 0.05:
                continue

            # TP from DOL
            dir_int = 1 if direction == "long" else -1
            try:
                tps = BaseStrategy.find_dol_targets(
                    dir_int, entry, risk, ltf_df, mtf_df, atr,
                )
            except Exception:
                tps = [entry + risk * 2 * dir_int, entry + risk * 3 * dir_int]

            if not tps:
                continue

            rr = abs(tps[min(1, len(tps) - 1)] - entry) / risk if risk > 0 else 0
            if rr < 1.5:
                continue

            # Score: zone quality + TF weight + confluence + SL quality
            base_q = _ZONE_QUALITY.get(z.zone_type, 5)
            tf_w = _TF_WEIGHT.get(z.timeframe, 1)
            # Confluence: count overlapping zones at this level
            conf_count = sum(
                1 for oz in zones
                if oz is not z and oz.direction == z.direction
                and not (oz.top < z.bottom or oz.bottom > z.top)
            )
            # SL quality: reward wider SL (better breathing room)
            sl_pct = risk / entry * 100 if entry > 0 else 0
            sl_bonus = 0
            if sl_pct >= 1.5:
                sl_bonus = 6   # excellent breathing room
            elif sl_pct >= 1.0:
                sl_bonus = 4   # good
            elif sl_pct >= 0.7:
                sl_bonus = 2   # acceptable
            # sl_pct < 0.7 → 0 bonus (tight, risky)

            score = min(100, int(
                base_q * 6            # 0-48
                + tf_w * 4            # 0-20
                + min(conf_count, 3) * 6  # 0-18
                + min(rr, 5) * 3      # 0-15
                + sl_bonus            # 0-6
            ))

            # Label
            _type_labels = {
                "ob": "Order Block", "fvg": "FVG",
                "ftr": "FTR", "breaker": "Breaker",
            }
            label = f"{_type_labels.get(z.zone_type, z.zone_type)} {z.timeframe}"

            results.append(LimitZone(
                zone_type=z.zone_type,
                direction=direction,
                entry_price=round(entry, 8),
                stop_loss=round(sl, 8),
                take_profit=[round(t, 8) for t in tps[:2]],
                risk_reward=round(rr, 2),
                timeframe=z.timeframe,
                score=score,
                distance_pct=round(dist_pct, 2),
                label=label,
            ))

        # Deduplicate zones too close together (within 0.5%)
        deduped: list[LimitZone] = []
        for lz in sorted(results, key=lambda x: -x.score):
            if not any(
                abs(lz.entry_price - d.entry_price) / lz.entry_price < 0.005
                and lz.direction == d.direction
                for d in deduped
            ):
                deduped.append(lz)

        return deduped[:6]  # max 6 limit zones

    # ── Market Context ───────────────────────────────────────────────

    def _build_market_context(
        self,
        df_dict: dict,
        htf: str, mtf: str, ltf: str,
        btc_df: pd.DataFrame | None = None,
    ) -> dict:
        ctx: dict = {"htf": htf, "mtf": mtf, "ltf": ltf}

        for role, key in [("htf", htf), ("mtf", mtf), ("ltf", ltf)]:
            df = df_dict.get(key)
            if df is None or df.empty:
                ctx[f"{role}_trend"] = 0
                ctx[f"{role}_rsi"] = 50.0
                continue
            ctx[f"{role}_trend"] = int(df["trend"].iloc[-1]) if "trend" in df.columns else 0
            ctx[f"{role}_rsi"] = float(df["rsi"].iloc[-1]) if "rsi" in df.columns else 50.0

        # BTC correlation
        ctx["btc_trend"] = 0
        ctx["btc_data_available"] = False
        if btc_df is not None and "trend" in btc_df.columns and len(btc_df) > 0:
            ctx["btc_trend"] = int(btc_df["trend"].iloc[-1])
            ctx["btc_data_available"] = True

        # Premium / Discount via HTF swing range (ICT OTE concept)
        ctx["premium_discount"] = 0  # 0=neutral, 1=discount, -1=premium
        htf_df = df_dict.get(htf)
        if htf_df is not None and len(htf_df) > 20:
            from core.market_structure import get_swing_levels
            swings = get_swing_levels(htf_df, lookback=50)
            highs = [float(h[1]) if isinstance(h, (list, tuple)) else float(h) for h in swings.get("swing_highs", [])]
            lows = [float(l[1]) if isinstance(l, (list, tuple)) else float(l) for l in swings.get("swing_lows", [])]
            if highs and lows:
                swing_high = max(highs[-3:]) if len(highs) >= 3 else max(highs)
                swing_low = min(lows[-3:]) if len(lows) >= 3 else min(lows)
                if swing_high > swing_low:
                    equilibrium = (swing_high + swing_low) / 2
                    current = float(htf_df["close"].iloc[-1])
                    ctx["equilibrium"] = equilibrium
                    ctx["swing_high"] = swing_high
                    ctx["swing_low"] = swing_low
                    if current < equilibrium:
                        ctx["premium_discount"] = 1   # discount zone
                    else:
                        ctx["premium_discount"] = -1  # premium zone

        # Range-bound detection: is price currently inside a consolidation range?
        ctx["is_ranging"] = False
        mtf_df = df_dict.get(mtf)
        range_check_df = mtf_df if mtf_df is not None and len(mtf_df) >= 30 else htf_df
        if range_check_df is not None and len(range_check_df) >= 30:
            from core.range_detector import detect_ranges
            ranges = detect_ranges(range_check_df)
            if ranges:
                current = float(range_check_df["close"].iloc[-1])
                r_atr = calc_atr(range_check_df, 14)
                tol = r_atr * 0.3 if r_atr > 0 else 0
                for r in ranges:
                    if (r["range_low"] - tol) <= current <= (r["range_top"] + tol):
                        ctx["is_ranging"] = True
                        break

        return ctx

    # ── Zone Strength Scoring ─────────────────────────────────────────

    _TF_WEIGHT = {"4h": 3, "1d": 3, "1w": 3, "1h": 2, "15m": 1, "5m": 0, "30m": 1}

    def _calc_zone_strength(self, zone: Zone, df: pd.DataFrame) -> float:
        """Assign a 0-10 quality score to an individual zone.

        Factors: displacement, TF weight, freshness, zone thickness.
        """
        score = 0.0
        atr = calc_atr(df, 14) if len(df) >= 14 else 1e-12

        # 1. Displacement — how strong was the impulse that created this zone
        #    OBs carry volume/strength, FVGs carry gap_pct
        if zone.zone_type == "ob":
            ob_strength = zone.source_data.get("strength", 1.0)
            score += min(ob_strength * 1.5, 3.0)  # 0-3 pts
        elif zone.zone_type == "fvg":
            gap_pct = zone.source_data.get("gap_pct", 0.5)
            score += min(gap_pct * 3.0, 3.0)  # bigger gap = stronger
        elif zone.zone_type == "breaker":
            br_strength = zone.source_data.get("strength", 0.5)
            score += min(br_strength * 3.0, 3.0)  # displacement-based 0-3 pts
        else:
            score += 1.5  # default mid-range for ftr/qml/sr

        # 2. HTF weight — higher TF zones are more significant
        score += self._TF_WEIGHT.get(zone.timeframe, 1)  # 0-3 pts

        # 3. Freshness — pristine (untouched) zones are strongest
        mitigation_pct = zone.source_data.get("mitigation_pct", 0)
        if mitigation_pct == 0:
            score += 2  # pristine
        elif mitigation_pct < 50:
            score += 1  # partially tested
        # else: 0 pts (heavily mitigated)

        # 4. Zone thickness — thin zones are more precise
        thickness = zone.top - zone.bottom
        if atr > 0:
            ratio = thickness / atr
            if ratio < 0.5:
                score += 1  # very precise
            elif ratio > 2.0:
                score -= 1  # too wide

        return max(0.0, min(10.0, score))

    # ── Zone Collection ──────────────────────────────────────────────

    def _collect_zones(
        self,
        df_dict: dict,
        htf: str, mtf: str, ltf: str,
    ) -> list[Zone]:
        from core.order_block import get_active_obs, get_active_breakers
        from core.fvg_detector import get_active_fvgs
        from core.structure_patterns import get_active_qml
        from core.sr_channels import get_sr_channels
        from core.ote_detector import get_active_otes
        from core.range_detector import get_active_ranges
        from core.tt3_detector import get_active_tt3s
        from core.failure_swing_detector import get_active_failure_swings

        zones: list[Zone] = []
        # Minimum zone age: skip zones from the last (potentially unclosed) bar.
        # In live, the last bar may be incomplete — zones detected on it are unreliable.
        # This aligns live behavior closer to backtest (which only sees closed bars).
        _min_zone_age = 1

        for tf_key in [htf, mtf, ltf]:
            df = df_dict.get(tf_key)
            if df is None or len(df) < 20:
                continue

            # Use all available candles for each TF
            n = len(df)

            # ATR for this TF — used by OB width filter and range min-width check
            tf_atr = calc_atr(df, 14) if len(df) >= 14 else 0

            # Order Blocks — filter out zones wider than 2x ATR (unusable)
            try:
                max_ob_width = tf_atr * 2.0 if tf_atr > 0 else float("inf")
                for ob in get_active_obs(df, lookback=n)[:8]:
                    if ob.get("age", 0) < _min_zone_age:
                        continue  # zone from unclosed bar — skip
                    ob_width = ob["top"] - ob["bottom"]
                    if ob_width > max_ob_width:
                        continue  # OB too wide — skip
                    zones.append(Zone(
                        zone_type="ob",
                        direction=ob["direction"],
                        top=ob["top"],
                        bottom=ob["bottom"],
                        strength=ob.get("strength", 1.0),
                        age=ob.get("age", 0),
                        timeframe=tf_key,
                        source_data=ob,
                    ))
            except Exception as e:
                logger.warning("OB collection failed on %s: %s", tf_key, e)

            # Breaker Blocks
            try:
                for bb in get_active_breakers(df, lookback=n)[:6]:
                    if bb.get("age", 0) < _min_zone_age:
                        continue
                    zones.append(Zone(
                        zone_type="breaker",
                        direction=bb["direction"],
                        top=bb["top"],
                        bottom=bb["bottom"],
                        strength=bb.get("strength", 0.5),
                        age=bb.get("age", 0),
                        timeframe=tf_key,
                        source_data=bb,
                    ))
            except Exception as e:
                logger.warning("Breaker collection failed on %s: %s", tf_key, e)

            # FVGs
            try:
                for fvg in get_active_fvgs(df, lookback=n)[:8]:
                    if fvg.get("age", 0) < _min_zone_age:
                        continue
                    zones.append(Zone(
                        zone_type="fvg",
                        direction=fvg["direction"],
                        top=fvg["top"],
                        bottom=fvg["bottom"],
                        strength=fvg.get("gap_pct", 0.5),
                        age=fvg.get("age", 0),
                        timeframe=tf_key,
                        source_data=fvg,
                    ))
            except Exception as e:
                logger.warning("FVG collection failed on %s: %s", tf_key, e)

            # IFVGs (Inversion Fair Value Gaps)
            try:
                if "ifvg" in df.columns:
                    ifvg_vals = df["ifvg"].values
                    ifvg_top = df["ifvg_top"].values
                    ifvg_bot = df["ifvg_bottom"].values
                    ifvg_inv = df["ifvg_inv_bar"].values
                    for j in range(max(0, n - 100), n):
                        if n - 1 - j < _min_zone_age:
                            continue  # zone from unclosed bar
                        if ifvg_vals[j] != 0 and not np.isnan(ifvg_top[j]):
                            inv_bar = int(ifvg_inv[j])
                            age_from_inv = n - 1 - inv_bar if inv_bar > 0 else n - 1 - j
                            if age_from_inv > 80:
                                continue
                            zones.append(Zone(
                                zone_type="ifvg",
                                direction=int(ifvg_vals[j]),
                                top=float(ifvg_top[j]),
                                bottom=float(ifvg_bot[j]),
                                strength=0.7,
                                age=age_from_inv,
                                timeframe=tf_key,
                                source_data={"fvg_idx": j, "inv_bar": inv_bar},
                            ))
            except Exception as e:
                logger.warning("IFVG collection failed on %s: %s", tf_key, e)

            # QML
            try:
                for q in get_active_qml(df, lookback=n)[:4]:
                    level = q["level"]
                    head = q["head"]
                    margin = abs(level - head) * 0.05
                    zones.append(Zone(
                        zone_type="qml",
                        direction=q["direction"],
                        top=level + margin,
                        bottom=level - margin,
                        strength=1.0,
                        age=q.get("age", 0),
                        timeframe=tf_key,
                        source_data=q,
                    ))
            except Exception as e:
                logger.warning("QML collection failed on %s: %s", tf_key, e)

            # S/R Channels
            try:
                for ch in get_sr_channels(df, prd=10, max_channels=6, min_strength=2):
                    zones.append(Zone(
                        zone_type="sr",
                        direction=0,  # neutral — classified by price position later
                        top=ch["top"],
                        bottom=ch["bottom"],
                        strength=ch.get("strength", 20),
                        age=0,
                        timeframe=tf_key,
                        source_data=ch,
                    ))
            except Exception as e:
                logger.warning("S/R collection failed on %s: %s", tf_key, e)

            # OTE Zones
            try:
                for ote in get_active_otes(df, lookback=n)[:4]:
                    zones.append(Zone(
                        zone_type="ote",
                        direction=ote["direction"],
                        top=ote["top"],
                        bottom=ote["bottom"],
                        strength=ote["strength"],
                        age=ote.get("age", 0),
                        timeframe=tf_key,
                        source_data=ote,
                    ))
            except Exception as e:
                logger.warning("OTE collection failed on %s: %s", tf_key, e)

            # Range Zones — only at range boundaries (top/bottom 10% band)
            try:
                current = float(df["close"].iloc[-1])
                for rng in get_active_ranges(df)[:4]:
                    if rng.get("broken"):
                        continue
                    r_top = rng["range_top"]
                    r_low = rng["range_low"]
                    r_range = r_top - r_low
                    if r_range <= 0 or r_range < tf_atr * 2.0:
                        continue  # too narrow — noise, not a real range
                    band = r_range * 0.10  # 10% boundary band
                    # Only create zone if price is actually near a boundary
                    if current <= r_low + band:
                        # Price at range bottom → demand zone (bounce long)
                        zones.append(Zone(
                            zone_type="range",
                            direction=1,
                            top=r_low + band,
                            bottom=r_low,
                            strength=rng.get("score", 5.0),
                            age=0,
                            timeframe=tf_key,
                            source_data=rng,
                        ))
                    elif current >= r_top - band:
                        # Price at range top → supply zone (bounce short)
                        zones.append(Zone(
                            zone_type="range",
                            direction=-1,
                            top=r_top,
                            bottom=r_top - band,
                            strength=rng.get("score", 5.0),
                            age=0,
                            timeframe=tf_key,
                            source_data=rng,
                        ))
                    # Price in middle → no range bounce zone
            except Exception as e:
                logger.debug("Range zone collection failed on %s: %s", tf_key, e)

            # TT3 (Three Tap) zones
            try:
                for tt3 in get_active_tt3s(df, lookback=n)[:4]:
                    zones.append(Zone(
                        zone_type="tt3",
                        direction=tt3["direction"],
                        top=tt3["top"],
                        bottom=tt3["bottom"],
                        strength=tt3["strength"],
                        age=tt3.get("age", 0),
                        timeframe=tf_key,
                        source_data=tt3,
                    ))
            except Exception as e:
                logger.warning("TT3 collection failed on %s: %s", tf_key, e)

            # Failure Swing zones — disabled (see concept_matchers comment above)
            # try:
            #     for fs in get_active_failure_swings(df, lookback=n)[:2]:
            #         zones.append(Zone(
            #             zone_type="failure_swing",
            #             direction=fs["direction"],
            #             top=fs["top"],
            #             bottom=fs["bottom"],
            #             strength=fs["strength"],
            #             age=fs.get("age", 0),
            #             timeframe=tf_key,
            #             source_data=fs,
            #         ))
            # except Exception:
            #     pass

        # Score each zone
        for z in zones:
            df = df_dict.get(z.timeframe)
            if df is not None and len(df) >= 14:
                z.zone_score = self._calc_zone_strength(z, df)

        return zones

    # ── Helper: structural SL (1H/4H swing) ────────────────────────

    # Per-concept / per-timeframe minimum SL distance overrides
    _MIN_SL_OVERRIDES: dict[tuple[str, str], float] = {
        # displacement_ob on 15m: wicks sweep tight stops too easily
        ("displacement_ob", "15m"): 0.010,  # 1.0% min SL
    }
    _DEFAULT_MIN_SL_PCT = 0.005  # 0.5%

    @staticmethod
    def _structural_sl(
        direction: str, entry: float, zone: Zone,
        df_dict: dict, ctx: dict, atr: float,
        concept_name: str = "",
    ) -> float | None:
        """Calculate SL just beyond zone edge + small ATR buffer.

        Long  → SL = zone.bottom - 0.4 * MTF_ATR
        Short → SL = zone.top    + 0.4 * MTF_ATR

        Returns None if structural SL is closer than min_sl_pct from entry,
        meaning the zone is too tight for a safe stop — signal rejected.
        """
        mtf_df = df_dict.get(ctx.get("mtf", "1h"))

        # Use MTF ATR for buffer if available
        mtf_atr = atr
        if mtf_df is not None and len(mtf_df) >= 14:
            try:
                from strategies.base_strategy import calc_atr as _calc_atr
                mtf_atr = _calc_atr(mtf_df, 14)
                if mtf_atr <= 0:
                    mtf_atr = atr
            except Exception:
                mtf_atr = atr

        # Determine min SL distance — per-concept/TF override or default
        ltf = ctx.get("ltf", "")
        min_sl_pct = PAEngine._MIN_SL_OVERRIDES.get(
            (concept_name, ltf), PAEngine._DEFAULT_MIN_SL_PCT
        )

        if direction == "long":
            sl = zone.bottom - mtf_atr * 0.4
        else:
            sl = zone.top + mtf_atr * 0.4

        # Min/max constraints
        if direction == "long":
            min_sl_price = entry * (1 - min_sl_pct)
            if sl > min_sl_price:
                if min_sl_pct > PAEngine._DEFAULT_MIN_SL_PCT:
                    sl = min_sl_price
                    logger.info(
                        "SL_WIDEN: %s long SL widened to %.5f (min %.1f%%) entry %.5f",
                        concept_name, sl, min_sl_pct * 100, entry,
                    )
                else:
                    logger.debug(
                        "SL_REJECT: long structural SL %.5f too close to entry %.5f "
                        "(dist=%.3f%%, min=%.2f%%)", sl, entry,
                        (entry - sl) / entry * 100, min_sl_pct * 100,
                    )
                    return None
        else:
            max_sl_price = entry * (1 + min_sl_pct)
            if sl < max_sl_price:
                if min_sl_pct > PAEngine._DEFAULT_MIN_SL_PCT:
                    sl = max_sl_price
                    logger.info(
                        "SL_WIDEN: %s short SL widened to %.5f (min %.1f%%) entry %.5f",
                        concept_name, sl, min_sl_pct * 100, entry,
                    )
                else:
                    logger.debug(
                        "SL_REJECT: short structural SL %.5f too close to entry %.5f "
                        "(dist=%.3f%%, min=%.2f%%)", sl, entry,
                        (sl - entry) / entry * 100, min_sl_pct * 100,
                    )
                    return None

        return sl

    # ── Helper: price near zone ──────────────────────────────────────

    @staticmethod
    def _price_in_zone(price: float, zone: Zone, atr: float, buffer_mult: float = 0.3) -> bool:
        """Check if price is within or very close to a zone."""
        buf = atr * buffer_mult
        return (zone.bottom - buf) <= price <= (zone.top + buf)

    @staticmethod
    def _bar_touches_zone(
        bar_high: float, bar_low: float, zone: Zone, atr: float, buffer_mult: float = 0.3,
    ) -> bool:
        """Check if a bar's range overlaps with a zone (more accurate than close-only)."""
        buf = atr * buffer_mult
        zone_top = zone.top + buf
        zone_bot = zone.bottom - buf
        return bar_low <= zone_top and bar_high >= zone_bot

    # ── Helper: impulse-away-and-return validation ──────────────────

    @staticmethod
    def _has_impulse_and_retest(
        df: pd.DataFrame, zone: Zone, atr: float, min_away_mult: float = 1.0,
    ) -> bool:
        """Verify price moved away from the zone then returned (true retest).

        Only checks bars AFTER zone formation (uses zone.age) to avoid
        false positives from all-time highs/lows in the full dataset.

        This prevents matching freshly-formed zones that price never left.
        """
        if df is None or len(df) < 5:
            return False

        n = len(df)
        highs = df["high"].values
        lows = df["low"].values
        min_away = atr * min_away_mult

        # Find zone formation bar from age
        ob_idx = max(0, n - 1 - zone.age) if zone.age > 0 else 0

        check_start = ob_idx + 1
        check_end = n - 2  # skip last 2 candles (current retest)

        if check_end <= check_start:
            return False

        if zone.direction == 1:  # bullish — price should have moved UP then pulled back
            max_high = highs[check_start:check_end].max()
            away_dist = max_high - zone.top
        else:  # bearish — price should have moved DOWN then pulled back
            min_low = lows[check_start:check_end].min()
            away_dist = zone.bottom - min_low

        return away_dist >= min_away

    # ── Helper: zones overlap ────────────────────────────────────────

    @staticmethod
    def _zones_overlap(a: Zone, b: Zone) -> bool:
        return a.bottom <= b.top and a.top >= b.bottom

    # ── Helper: LTF confirmation ─────────────────────────────────────

    def _get_ltf_confirmation(self, ltf_df: pd.DataFrame, direction: int) -> str | None:
        """Check LTF for reversal candle or structure break.

        Only high-quality confirmations: engulfing, pinbar, or LTF BOS/CHoCH.
        Rejection and inside_bar removed — too noisy for OB retest entries.

        In reanalysis mode, returns 'reanalysis_pass' to skip confirmation
        requirement — live LimitWatcher doesn't re-check confirmation.
        """
        # Reanalysis mode: skip confirmation (live doesn't re-check at fill time)
        if self.config.get("_reanalysis_mode"):
            return "reanalysis_pass"

        from core.candle_patterns import get_reversal_confirmation

        # 1) Reversal candle — only engulfing and pinbar (skip inside_bar)
        conf = get_reversal_confirmation(ltf_df, direction, lookback=3)
        if conf and conf != "inside_bar":
            return conf

        # 2) Recent BOS/CHoCH in the right direction
        if "bos" in ltf_df.columns:
            recent = ltf_df.iloc[-5:]
            for i in range(len(recent)):
                bos = recent["bos"].iloc[i] if "bos" in recent.columns else 0
                choch = recent["choch"].iloc[i] if "choch" in recent.columns else 0
                if direction == 1 and (bos == 1 or choch == 1):
                    return "ltf_bos"
                if direction == -1 and (bos == -1 or choch == -1):
                    return "ltf_bos"

        return None

    # ── Recent sweep check (legacy SMC-based) ─────────────────────────

    @staticmethod
    def _recent_sweep(ltf_df: pd.DataFrame, lookback: int = 10) -> dict | None:
        """Find best quality liquidity sweep in last N bars (not just most recent).

        Uses sweep quality scoring: depth, tier, recency, rejection strength.
        Returns full candle data for SFP validation:
        - direction: 1=buyside swept, -1=sellside swept
        - level: the liquidity level that was swept
        - bars_ago: how many bars ago
        - wick_extreme: sweep candle's wick tip (high for buyside, low for sellside)
        - candle_open/close/high/low: sweep candle OHLC
        - sweep_wick_pct: how far past the level price went (%)
        - rejection_ratio: wick beyond level / total candle range (0-1)
        - quality_score: sweep quality (0-100)
        """
        if "sweep" not in ltf_df.columns:
            return None

        # Use quality-based selection instead of "most recent"
        sweep = best_sweep(ltf_df, direction=0, lookback=lookback)
        if sweep is None:
            return None

        s = sweep["direction"]
        h = sweep["candle_high"]
        l = sweep["candle_low"]
        o = sweep["candle_open"]
        c = sweep["candle_close"]
        level = sweep["level"]

        if s == 1:
            wick_extreme = h
        else:
            wick_extreme = l

        # Direction-based confirmation: check next close
        bar_idx = sweep["bar_index"]
        confirm_candle_close = None
        if bar_idx + 1 < len(ltf_df):
            nc_c = float(ltf_df["close"].values[bar_idx + 1])
            if s == 1 and nc_c < c:
                confirm_candle_close = nc_c
            elif s == -1 and nc_c > c:
                confirm_candle_close = nc_c

        return {
            "direction": s,
            "level": level,
            "bars_ago": sweep["bars_ago"],
            "wick_extreme": wick_extreme,
            "candle_open": o,
            "candle_close": c,
            "candle_high": h,
            "candle_low": l,
            "sweep_wick_pct": sweep["wick_pct"],
            "rejection_ratio": sweep["rejection_ratio"],
            "confirm_candle_close": confirm_candle_close,
            "quality_score": sweep["quality_score"],
        }

    # ═════════════════════════════════════════════════════════════════
    #  CONFLUENCE SCORING
    # ═════════════════════════════════════════════════════════════════

    def _score_match(
        self,
        match: ConceptMatch,
        ctx: dict,
        all_zones: list[Zone],
        price: float,
        atr: float,
        market_type: str,
        df_dict: dict | None = None,
    ) -> None:
        """Score a concept match with confluence bonuses and penalties.

        Scoring v2:
        - Base scores spread 66-82 (was 70-80) for better differentiation
        - Total bonus capped at _MAX_BONUS (+20)
        - Double-counting prevention via _SKIP_BONUS
        - Dynamic zone_touch threshold (base + 5, not fixed 78)
        """
        score = match.base_score
        dir_int = 1 if match.direction == "long" else -1
        breakdown: dict = {"base": match.base_score}
        skip = _SKIP_BONUS.get(match.concept_name, set())
        concept = match.concept_name
        weights = _CONCEPT_WEIGHTS.get(concept, _DEFAULT_WEIGHTS)

        # ── BTC-specific adjustments ──
        # 2026-03-26: BTC disp_ob penalty re-enabled (backtest: -5.11R, but 2 NM TP2)
        # Changed from full disable to -5 penalty (high score BTC disp_ob can still enter)
        pair = ctx.get("pair", "") or ""
        if concept == "displacement_ob" and "BTC" in pair.upper():
            score -= 5
            breakdown["btc_disp_penalty"] = -5

        # ── Trend alignment ──
        htf_trend = ctx.get("htf_trend", 0)
        mtf_trend = ctx.get("mtf_trend", 0)
        ltf_trend = ctx.get("ltf_trend", 0)

        # ── Counter-HTF trend (concept-specific: REJECT / penalty / nötr) ──
        if htf_trend == -dir_int:
            ct_weight = weights.get("counter_trend", -3)
            # Pair-spesifik bypass: kanıtlanmış winner combo'lar için counter_trend
            # hard reject'i atlanır. Format: "PAIR/USDT:concept:tf:direction"
            # ör: "ADA/USDT:sweep_mss:1h:long" (live data: 6/6 closed, 3 TP2, 0 SL, +6.31R net)
            ct_exempt = self.config.get("_counter_trend_exempt", []) if hasattr(self, "config") else []
            ltf = ctx.get("ltf", "")
            dir_str = "long" if dir_int == 1 else "short"
            combo_key = f"{pair}:{concept}:{ltf}:{dir_str}"
            is_exempt = combo_key in ct_exempt

            if ct_weight == "REJECT" and not is_exempt:
                match.total_score = 0
                match.metadata["score_breakdown"] = {**breakdown, "would_be_score": score, "rejected": "counter_trend_reject"}
                return
            elif is_exempt and ct_weight == "REJECT":
                # Exempt: REJECT yerine -3 penalty uygula (yumuşatılmış)
                score -= 3
                breakdown["counter_trend"] = -3
                breakdown["ct_exempt"] = combo_key
            elif ct_weight != 0:
                score += ct_weight
                breakdown["counter_trend"] = ct_weight
            else:
                breakdown["counter_trend"] = "yes"  # log only (fvg_retrace: nötr)

        # HTF trend aligned → bonus
        if htf_trend == dir_int:
            bonus = weights.get("htf_trend", 3)
            score += bonus
            breakdown["htf_trend"] = bonus

        # MTF trend aligned → bonus
        if mtf_trend == dir_int:
            bonus = weights.get("mtf_trend", 2)
            score += bonus
            breakdown["mtf_trend"] = bonus

        # LTF trend aligned → bonus
        if ltf_trend == dir_int:
            bonus = weights.get("ltf_trend", 2)
            score += bonus
            breakdown["ltf_trend"] = bonus

        # ── Bias alignment metric (0-4) ──
        bias_alignment = sum(1 for t in (htf_trend, mtf_trend, ltf_trend) if t == dir_int)
        btc_trend = ctx.get("btc_trend", 0)
        if market_type == "crypto" and btc_trend == dir_int:
            bias_alignment += 1
        match.metadata["bias_alignment"] = bias_alignment

        # ── Ranging: HTF=0 + MTF=0 → penalty ──
        if htf_trend == 0 and mtf_trend == 0:
            penalty = weights.get("ranging", 0)
            if penalty != 0:
                score += penalty
                breakdown["ranging"] = penalty
            else:
                breakdown["ranging"] = "yes"

        # ── MTF against trade direction → penalty ──
        if mtf_trend == -dir_int:
            penalty = weights.get("mtf_against", -2)
            if penalty != 0:
                score += penalty
                breakdown["mtf_against"] = penalty
            else:
                breakdown["mtf_against"] = "yes"

        # ── BTC correlation conflict → penalty (altcoins only) ──
        pair = ctx.get("pair", "")
        if market_type == "crypto" and btc_trend != 0 and btc_trend == -dir_int:
            if pair != "BTC/USDT":
                match.metadata["shadow"] = "btc_trend_conflict"
                # Config override (backtest A/B testing) or concept weights
                btc_penalty_override = self.config.get("_btc_conflict_penalty")
                if btc_penalty_override is not None:
                    if btc_penalty_override == -999:
                        # Hard block mode
                        match.total_score = 0
                        match.metadata["score_breakdown"] = {**breakdown, "rejected": "btc_conflict_block"}
                        return
                    penalty = btc_penalty_override
                else:
                    penalty = weights.get("btc_conflict", -3)
                if penalty == "REJECT":
                    match.total_score = 0
                    match.metadata["score_breakdown"] = {**breakdown, "rejected": "btc_conflict_reject"}
                    return
                if isinstance(penalty, (int, float)) and penalty != 0:
                    score += penalty
                    breakdown["btc_conflict"] = penalty
                else:
                    breakdown["btc_conflict"] = "yes"
            else:
                breakdown["btc_conflict"] = "yes"  # BTC itself, log only

        # ── BTC data unavailable → conservative penalty (altcoins only) ──
        if market_type == "crypto" and not ctx.get("btc_data_available") and pair != "BTC/USDT":
            btc_miss_penalty = weights.get("btc_data_missing", -3)
            if btc_miss_penalty != 0:
                score += btc_miss_penalty
                breakdown["btc_data_missing"] = btc_miss_penalty

        # ── Confluence: other zones at same level → bonus ──
        conf_count = 0
        for z in all_zones:
            if z is match.primary_zone:
                continue
            if z in match.confluence_zones:
                continue
            if z.direction not in (0, match.primary_zone.direction):
                continue
            if self._zones_overlap(match.primary_zone, z):
                conf_count += 1
                match.confluence_zones.append(z)
        # 2026-03-26: confluence max +6 → +8 (backtest: strongest TP2 predictor, 92.9% WR)
        if conf_count > 0 and "zone_confluence" not in skip:
            conf_bonus = min(conf_count * 4, 8)
            score += conf_bonus
            breakdown["zone_confluence"] = conf_bonus

        # ── Recent liquidity sweep → bonus ──
        ltf_key = ctx.get("ltf", "")
        ltf_df = df_dict.get(ltf_key) if df_dict else None
        has_recent_sweep = False
        if ltf_df is not None and "recent_sweep" not in skip:
            sweep = self._recent_sweep(ltf_df, lookback=10)
            if sweep is not None:
                if (dir_int == 1 and sweep["direction"] == -1) or \
                   (dir_int == -1 and sweep["direction"] == 1):
                    has_recent_sweep = True
                    bonus = weights.get("recent_sweep", 3)
                    score += bonus
                    breakdown["recent_sweep"] = bonus

        # ── No-sweep penalty (displacement_ob only) ──
        if concept == "displacement_ob" and not match.metadata.get("has_sweep"):
            penalty = weights.get("no_sweep", -3)
            if penalty != 0:
                score += penalty
                breakdown["no_sweep"] = penalty
            else:
                breakdown["no_sweep"] = "yes"

        # ── Premium / Discount ──
        pd_val = ctx.get("premium_discount", 0)

        # Wrong-side penalty (or hard reject if _pd_reject enabled)
        _pd_penalty_concepts = {"range_bounce", "po3_amd", "displacement_ob", "ob_retest"}
        _is_wrong_pd = (match.direction == "long" and pd_val == -1) or \
                       (match.direction == "short" and pd_val == 1)
        if _is_wrong_pd and self.config.get("_pd_reject"):
            match.total_score = 0
            breakdown["wrong_pd"] = "REJECT"
            return
        if concept in _pd_penalty_concepts and _is_wrong_pd:
            penalty = weights.get("wrong_pd", -1)
            if penalty != 0:
                score += penalty
                breakdown["wrong_pd"] = penalty
            else:
                breakdown["wrong_pd"] = "yes"

        # Correct side bonus
        if match.direction == "long" and pd_val == 1:
            bonus = weights.get("premium_discount", 1)
            score += bonus
            breakdown["premium_discount"] = bonus
        elif match.direction == "short" and pd_val == -1:
            bonus = weights.get("premium_discount", 1)
            score += bonus
            breakdown["premium_discount"] = bonus

        # Zone quality: log (informational)
        zs = match.primary_zone.zone_score
        breakdown["zone_quality"] = zs

        # displacement_ob debug fields → score_breakdown for backtest analysis
        if concept == "displacement_ob":
            meta = match.metadata or {}
            for _dbg_key in ("body_atr", "disp_entry_depth", "disp_age",
                             "confirm_type", "price_dist_atr", "risk_atr",
                             "sl_pct_calc", "entry_zone_width_atr"):
                if _dbg_key in meta:
                    breakdown[_dbg_key] = meta[_dbg_key]

        # OB volume strength: log
        z = match.primary_zone
        if z.zone_type == "ob" and hasattr(z, "strength") and z.strength is not None:
            breakdown["ob_strength"] = round(z.strength, 2)

        # HTF zone weight: log
        breakdown["zone_tf"] = match.primary_zone.timeframe

        # Skip 1h zones if configured (aligned with live 1h→near-miss routing)
        if self.config.get("_no_1h_zones") and match.primary_zone.timeframe == "1h":
            match.total_score = 0
            breakdown["rejected"] = "1h_zone_skip"
            return

        # OTE entry: log
        if "ote_entry" not in skip:
            z = match.primary_zone
            zone_range = z.top - z.bottom
            if zone_range > 0 and match.entry_price > 0:
                if z.direction == 1:
                    ote_bot = z.bottom + zone_range * 0.214
                    ote_top = z.bottom + zone_range * 0.382
                else:
                    ote_bot = z.top - zone_range * 0.382
                    ote_top = z.top - zone_range * 0.214
                if ote_bot <= match.entry_price <= ote_top:
                    breakdown["ote_entry"] = "yes"

        # ── Confirmation type ──
        breakdown["confirm"] = match.confirmation_type or "none"
        _hard_reject = None

        # ── Near-miss concepts: entire concept routed to near-miss tracking ──
        _nearmiss_concepts = self.config.get("_nearmiss_concepts", [])
        if concept in _nearmiss_concepts:
            _hard_reject = f"nearmiss_concept_{concept}"
            breakdown["nearmiss_concept"] = concept

        # ── Near-miss pairs: produce signal but hard reject → near-miss tracking ──
        _nearmiss_pairs = self.config.get("_nearmiss_pairs", [])
        if pair in _nearmiss_pairs:
            _hard_reject = f"nearmiss_pair_{pair}"
            breakdown["nearmiss_pair"] = pair

        # Hard reject: zone_touch for ob_retest/fvg_retrace has 0% WR
        # sweep_mss whitelisted: 15m zone_touch +10R/3wk, +0.29R/trade (live near-miss data)
        if match.confirmation_type == "zone_touch":
            if concept not in ("displacement_ob", "liq_sweep_cisd", "fvg_poi_anchored", "vshape_extreme", "sweep_mss"):
                _hard_reject = "zone_touch_no_confirm"

        # ── Counter-trend + pinbar = penalty (not hard reject) ──
        is_counter_trend = (htf_trend != 0 and htf_trend == -dir_int)

        # ── Confirmation scoring (Plan A: concept-specific) ──
        if concept == "displacement_ob":
            # disp_ob: engulfing 0% WR → penalty; pinbar neutral
            if match.confirmation_type == "engulfing":
                score -= 2
                breakdown["engulfing_penalty"] = -2
            elif match.confirmation_type == "zone_touch":
                # zone_touch 82.2% WR vs engulfing 96.8% — 14pt gap
                zt_tf = match.primary_zone.timeframe
                if zt_tf == "1h":
                    # zone_touch+1h = %22 SL (240d data) — hard penalty
                    score -= 5
                    breakdown["zone_touch_1h_penalty"] = -5
                else:
                    score -= 3
                    breakdown["zone_touch_penalty"] = -3
            # pinbar: 0 (neutral for disp_ob)
        elif concept == "sweep_mss":
            # sweep_mss: engulfing 91.3% WR vs pinbar 74.1% — big gap
            # 2026-03-26: +4 → +6 (engulfing is strongest confirmation across all concepts)
            if match.confirmation_type == "engulfing":
                score += 6
                breakdown["engulfing_bonus"] = 6
            elif match.confirmation_type == "pinbar":
                score -= 3
                breakdown["pinbar_penalty"] = -3
        elif concept == "breaker_block":
            # breaker: engulfing 93.6% WR vs pinbar 85.1% — penalty for pinbar
            # 2026-03-26: +4 → +6
            if match.confirmation_type == "engulfing":
                score += 6
                breakdown["engulfing_bonus"] = 6
            elif match.confirmation_type == "pinbar":
                score -= 3
                breakdown["pinbar_penalty"] = -3
        else:
            # fvg_retrace / ifvg: engulfing +6 (was +4), pinbar penalty
            # 2026-03-26: engulfing +4→+6 (live: 74% WR vs pinbar 51%, backtest: strongest TP2 signal)
            if match.confirmation_type == "engulfing":
                score += 6
                breakdown["engulfing_bonus"] = 6
            elif match.confirmation_type == "pinbar":
                # 2026-03-26: fvg_retrace pinbar -1→-3 (live: 27 trades 48% WR, backtest: 54% of MFE=0)
                _pin_pen = -3
                score += _pin_pen
                breakdown["pinbar_penalty"] = _pin_pen

        # ── Zone quality scoring & hard filter ──
        zq = match.primary_zone.zone_score
        breakdown["zone_quality"] = round(zq, 2)
        # 2026-03-26: low_zone_quality changed from hard reject to -5 penalty
        # Live NM data: 19 rejected, 6 TP2 (31.6%!) — filter was killing good trades
        if zq < 3.0 and concept != "liq_sweep_cisd":
            score -= 5
            breakdown["low_zq_penalty"] = -5
        # sweep_mss ZQ<4: %27 SL vs %5-7 SL (240d data)
        if concept == "sweep_mss" and zq < 4.0:
            score -= 8
            breakdown["zq_low_penalty"] = -8
        # 2026-03-26: zq_high_bonus +5/+4 → +3 (backtest: ZQ 7+ actually BELOW avg 0.38 vs 0.42)
        if zq >= 7:
            zq_bonus = 3
            score += zq_bonus
            breakdown["zq_high_bonus"] = zq_bonus
        elif zq >= 5:
            zq_mid = -2 if concept == "fvg_retrace" else 0
            if zq_mid != 0:
                score += zq_mid
                breakdown["zq_mid_penalty"] = zq_mid

        # ── fvg_retrace concept-specific penalties (2026-03-26) ──
        if concept == "fvg_retrace":
            # 1h zone: live 7 trades, 28.6% WR, 0 TP2 — very bad
            if match.primary_zone.timeframe == "1h":
                score -= 5
                breakdown["fvg_1h_zone_penalty"] = -5
            # No confluence: live 7 trades, 28.6% WR — needs confluence
            if not any(k == "zone_confluence" for k in breakdown):
                score -= 5
                breakdown["fvg_no_confluence_penalty"] = -5

        # ── ifvg_entry concept-specific penalties (2026-03-26) ──
        if concept == "ifvg_entry":
            # 4h zone: live 2/2 SL — disable
            if match.primary_zone.timeframe == "4h":
                _hard_reject = "ifvg_4h_zone_disabled"
            # SL >= 1.0%: live 6 trades, 16.7% WR
            _ifvg_sl_pct = abs(match.entry_price - match.stop_loss) / match.entry_price * 100 if match.entry_price > 0 else 0
            if _ifvg_sl_pct >= 1.0:
                score -= 3
                breakdown["ifvg_big_sl_penalty"] = -3

        # ── IFVG-specific bonuses ──
        if concept == "ifvg_entry":
            meta = match.metadata or {}
            if meta.get("inv_displacement"):
                score += 3
                breakdown["inv_displacement_bonus"] = 3
            if meta.get("has_sweep"):
                # sweep bonus already applied via recent_sweep,
                # but add extra for IFVG (PJ Trades A+ model)
                score += 2
                breakdown["ifvg_sweep_bonus"] = 2

            # ── IFVG pinbar quality filters (live data: 5 SL eliminated, 0 TP2 lost) ──
            if match.confirmation_type == "pinbar":
                # Pinbar + no inversion displacement → weak setup, near-miss
                if not meta.get("inv_displacement"):
                    _hard_reject = "ifvg_pinbar_no_inv_disp"
                    breakdown["ifvg_pinbar_reject"] = "no_inv_displacement"
                # Pinbar + ranging market → unreliable, near-miss
                elif breakdown.get("ranging"):
                    _hard_reject = "ifvg_pinbar_ranging"
                    breakdown["ifvg_pinbar_reject"] = "ranging"

            # ── IFVG inversion quality: weak chop through FVG → near-miss ──
            # Backtest 18 token 1Y: max_body_atr>=0.7 → 94% WR, <0.7 → 83% WR
            # SUI/DOGE: fiyat yatay chop ile FVG'den geçmiş, güçlü displacement yok
            _inv_quality = meta.get("inv_quality_atr", 999)
            _min_inv_quality = self.config.get("_ifvg_min_inv_quality_atr", 0.7)
            if _inv_quality < _min_inv_quality:
                _hard_reject = "ifvg_weak_inversion"
                breakdown["ifvg_inv_quality_reject"] = round(_inv_quality, 3)

        # Zone age: log
        age = match.primary_zone.age
        if age > 50:
            breakdown["zone_age"] = age

        # ── Clamp: cap bonus at _MAX_BONUS, floor at 0 ──
        max_score = match.base_score + _MAX_BONUS
        score = max(0, min(max_score, score))

        # ── Tier System (data-driven from 143 live trades) ──
        # Calculated BEFORE hard reject so near-misses also get tier
        _trend_count = sum(1 for k in ("htf_trend", "mtf_trend", "ltf_trend")
                          if isinstance(breakdown.get(k), (int, float)) and breakdown[k] > 0)
        _is_ranging = bool(breakdown.get("ranging"))
        if _is_ranging:
            breakdown["tier"] = "C"
        elif _trend_count == 0:
            breakdown["tier"] = "S"
        elif _trend_count >= 2:
            breakdown["tier"] = "A"
        else:
            breakdown["tier"] = "B"

        # ── Concept-specific tier near-miss routing ──
        # Zararda olan konsept+tier kombinasyonları near-miss'e yönlendirilir
        # fvg_retrace B: -0.03R avg (19t) | ifvg A: -0.04R (21t) | ifvg C: -0.04R (15t)
        _nearmiss_tiers = {
            "fvg_retrace": ["B"],
            "ifvg_entry": ["A", "C"],
        }
        _tier = breakdown["tier"]
        if concept in _nearmiss_tiers and _tier in _nearmiss_tiers[concept]:
            _hard_reject = f"nearmiss_tier_{concept}_{_tier}"
            breakdown["nearmiss_tier"] = _tier

        # IFVG relabel: kârlı B → A (performans sıralaması: S > A)
        if concept == "ifvg_entry" and breakdown["tier"] == "B":
            breakdown["tier"] = "A"

        # Apply hard reject AFTER full scoring + tier — so near-misses get real score & tier
        if _hard_reject:
            match.total_score = 0
            breakdown["rejected"] = _hard_reject
            breakdown["would_be_score"] = score
            match.metadata["score_breakdown"] = breakdown
            return

        match.total_score = score
        match.confluence_bonus = score - match.base_score
        match.metadata["score_breakdown"] = breakdown

