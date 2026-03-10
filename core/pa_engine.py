"""
Pure Price Action Engine — deterministic rule-based signal generation.

Replaces AI (LLM) decision-making with hard-coded PA rules derived from
ICT/SMC concepts (ALFA CRYPTO PDF reference). AI is only used for Turkish
commentary text AFTER the signal is generated.

Concepts implemented:
  1. Dragon Fruit   (OB + FVG overlap)
  2. Liq Sweep + Reversal
  3. OB Retest
  4. QML Pattern
  5. Breaker Retest
  6. FTR Retest
  7. PO3 (AMD) wrapper
  8. FVG Continuation
  9. OTE Retest
  10. Range Bounce
  11. TT3 (Three Tap)
  12. Failure Swing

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
from strategies.base_strategy import calc_atr, BaseStrategy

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
class PAEngineResult:
    matches: list[ConceptMatch] = field(default_factory=list)
    best_match: Optional[ConceptMatch] = None
    market_context: dict = field(default_factory=dict)
    limit_zones: list[LimitZone] = field(default_factory=list)


# ── Concept base scores ─────────────────────────────────────────────

CONCEPT_SCORES = {
    "dragon_fruit":       82,   # T1: OB+FVG overlap = ICT "Unicorn", gold standard
    "liq_sweep_reversal": 78,   # T1: Sweep + MSB + reversal
    "ob_retest":          75,   # T2: Institutional footprint, core ICT
    "qml_pattern":        74,   # T2: Strong reversal pattern (inactive)
    "ote_retest":         73,   # T2: Fibo zone + S&D confluence (inactive)
    "ftr_retest":         73,   # T3: FTR zone retest — needs margin above min_score
    "breaker_retest":     72,   # T3: Failed OB flip, reversal = riskier (inactive)
    "range_bounce":       72,   # T3: Range boundary bounce — recalibrated for 5-concept set
    "tt3":                71,   # T3: Alfa Crypto specific (inactive)
    "po3_amd":            71,   # T3: AMD timing — recalibrated for 5-concept set
    "failure_swing":      68,   # T4: Conditional HL/LH failure (inactive)
}

# Concepts that already include certain features — skip double-counting bonuses
_SKIP_BONUS = {
    "dragon_fruit": {"zone_confluence"},       # OB+FVG overlap IS the concept
    "liq_sweep_reversal": {"recent_sweep"},    # Sweep IS the concept
    "ote_retest": {"ote_entry"},               # OTE entry IS the concept
}

_MAX_BONUS = 20  # Maximum total bonus on top of base score


# ═════════════════════════════════════════════════════════════════════
#  PA Engine
# ═════════════════════════════════════════════════════════════════════


class PAEngine:
    """Pure Price Action rule engine — replaces AI decision making."""

    def __init__(self, config: dict, risk_config: dict | None = None,
                 po3_cooldown: dict[str, int] | None = None,
                 sfp_cooldown: dict | None = None):
        self.config = config
        self.risk_config = risk_config or {}
        self.min_rr = self.risk_config.get(
            "min_rr", self.risk_config.get("min_risk_reward", 2.0)
        )
        self.min_score = config.get("pa_engine_min_score", 70)
        # po3_amd cooldown: track (box_key → last_bar_idx) to prevent duplicate signals
        # Accept external dict to persist across PAEngine instantiations.
        self._po3_cooldown: dict[str, int] = po3_cooldown if po3_cooldown is not None else {}
        self._PO3_COOLDOWN_BARS = 20  # min bars between signals from same zone
        # SFP state machine: pending setups + used levels (persists across calls)
        self._sfp_cooldown: dict = sfp_cooldown if sfp_cooldown is not None else {
            "pending": [],       # SFP setups waiting for confirmation
            "used_levels": [],   # already traded levels (dedup)
        }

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

        matches: list[ConceptMatch] = []
        # Concept ID → matcher; filtered by active_concepts config if set
        _all_matchers = {
            "ob_retest": self._match_ob_retest,
            "liq_sweep_reversal": self._match_liq_sweep_reversal,
            "ftr_retest": self._match_ftr_retest,
            "range_bounce": self._match_range_bounce,
            "po3_amd": self._match_po3_amd,
            # "dragon_fruit": self._match_dragon_fruit,  # disabled — 5 aktif strateji kararı
            # "qml_pattern": self._match_qml_pattern,  # disabled — 5 aktif strateji kararı
            # "breaker_retest": self._match_breaker_retest,  # disabled — 5 aktif strateji kararı
            # "ote_retest": self._match_ote_retest,  # disabled — overfires (49% of trades), 9W/14L
            # "tt3": self._match_tt3,  # disabled — 0W/2L, MFE=2.27R but never captures
            # "failure_swing" disabled — backtest shows consistent heavy losses
        }
        # Aliases: config-level concept IDs → PA engine IDs
        _aliases = {
            "sweep_fvg": "liq_sweep_reversal",
            "po3_crypto": "po3_amd",
            "breakout_retest": "breaker_retest",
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
        for fn in matchers:
            try:
                results = fn(zones, df_dict, context, current_price, atr)
                matches.extend(results)
            except Exception as e:
                logger.debug("Concept matcher %s failed for %s: %s", fn.__name__, pair, e)
                if "liq_sweep" in fn.__name__:
                    import traceback
                    print(f"LSR_CRASH: {fn.__name__} → {e}")
                    traceback.print_exc()

        # Score all matches
        for m in matches:
            self._score_match(m, context, zones, current_price, atr, market_type, df_dict)

        # DEBUG: show raw matches before filtering
        if matches:
            logger.debug("PA_DBG: raw=%d | %s", len(matches), [(m.concept_name, m.total_score, round(m.risk_reward, 2)) for m in matches])

        # Filter (relaxed in force mode for /analyze)
        if force:
            valid = [m for m in matches if m.risk_reward >= 1.0 and m.total_score > 0]
        else:
            valid = [
                m for m in matches
                if m.risk_reward >= self.min_rr and m.total_score >= self.min_score
            ]

        # DEBUG: show what passed/failed for SFP signals
        for m in matches:
            if m.concept_name == "liq_sweep_reversal":
                passed = m in valid
                print(f"LSR_SCORE: score={m.total_score} rr={m.risk_reward:.2f} "
                      f"min_score={self.min_score} min_rr={self.min_rr} → {'PASS' if passed else 'FILTERED'}")

        if matches and not valid:
            logger.debug("PA_DBG: ALL FILTERED — min_rr=%s, min_score=%s", self.min_rr, self.min_score)

        valid.sort(key=lambda m: -m.total_score)

        # ── TP Cap: clamp take-profits to realistic R multiples ──
        pre_cap_rrs = {id(m): m.risk_reward for m in valid}
        for m in valid:
            self._cap_take_profits(m)
        # Re-filter: cap may have reduced weighted RR below threshold
        cap_filtered = [m for m in valid if m.risk_reward < self.min_rr]
        for m in cap_filtered:
            if m.concept_name == "liq_sweep_reversal":
                print(f"LSR_CAP_KILL: rr {pre_cap_rrs[id(m)]:.2f} → {m.risk_reward:.2f} (< {self.min_rr})")
        valid = [m for m in valid if m.risk_reward >= self.min_rr]

        if valid:
            logger.debug("PA_DBG: valid=%d → %s score=%d rr=%.2f", len(valid), valid[0].concept_name, valid[0].total_score, valid[0].risk_reward)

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
        )

    # ── TP Cap ──────────────────────────────────────────────────────

    @staticmethod
    def _cap_take_profits(m: ConceptMatch) -> None:
        """Cap TP1 at max 1.5R, TP2 = first DOL/S/R beyond TP1.

        TP1: nearest DOL target, capped at max 1.5R.
              If DOL < 1.5R → keep DOL. If DOL > 1.5R → cap to 1.5R.
        TP2: first DOL/S/R beyond TP1, capped at 4.0R max.
        Recalculates risk_reward after adjustment.
        """
        if not m.take_profit or m.stop_loss == 0 or m.entry_price == 0:
            return
        risk = abs(m.entry_price - m.stop_loss)
        if risk <= 0:
            return

        is_long = m.direction == "long"

        # TP1: nearest DOL, capped at MAX 1.5R
        if m.take_profit:
            raw_tp1 = m.take_profit[0]
        else:
            raw_tp1 = m.entry_price + (risk * 1.5 if is_long else -risk * 1.5)

        if is_long:
            max_tp1 = m.entry_price + risk * 1.5
            tp1 = round(min(raw_tp1, max_tp1), 8)
        else:
            min_tp1 = m.entry_price - risk * 1.5
            tp1 = round(max(raw_tp1, min_tp1), 8)

        # TP2: first DOL target beyond TP1, capped at 4.0R
        tp2 = None
        for tp in m.take_profit:
            if is_long and tp > tp1 + risk * 0.1:
                tp2 = tp
                break
            elif not is_long and tp < tp1 - risk * 0.1:
                tp2 = tp
                break

        if tp2 is None:
            # No DOL beyond TP1 → next S/R at 2.5R
            if is_long:
                tp2 = round(m.entry_price + risk * 2.5, 8)
            else:
                tp2 = round(m.entry_price - risk * 2.5, 8)

        # Cap TP2 at 4.0R
        tp2_rr = abs(tp2 - m.entry_price) / risk
        if tp2_rr > 4.0:
            if is_long:
                tp2 = round(m.entry_price + risk * 4.0, 8)
            else:
                tp2 = round(m.entry_price - risk * 4.0, 8)

        m.take_profit = [tp1, tp2]

        # Recalculate weighted R:R: 50% TP1 + 50% TP2
        tp1_rr_val = abs(tp1 - m.entry_price) / risk
        tp2_rr_val = abs(tp2 - m.entry_price) / risk
        m.risk_reward = round(0.5 * tp1_rr_val + 0.5 * tp2_rr_val, 2)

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
        # Zone type base quality
        _ZONE_QUALITY = {
            "ob": 8, "fvg": 6, "ftr": 7, "breaker": 7,
            "qml": 8, "ote": 7, "sr": 5, "range": 4, "tt3": 6,
            "po3_box": 6, "sweep": 5, "failure_swing": 6,
        }

        ltf_key = context.get("ltf", "15m")
        mtf_key = context.get("mtf", "1h")
        ltf_df = df_dict.get(ltf_key)
        mtf_df = df_dict.get(mtf_key)

        for z in zones:
            if id(z) in matched_zone_ids:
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

            # Score: zone quality + TF weight + confluence
            base_q = _ZONE_QUALITY.get(z.zone_type, 5)
            tf_w = _TF_WEIGHT.get(z.timeframe, 1)
            # Confluence: count overlapping zones at this level
            conf_count = sum(
                1 for oz in zones
                if oz is not z and oz.direction == z.direction
                and not (oz.top < z.bottom or oz.bottom > z.top)
            )
            score = min(100, int(
                base_q * 6            # 0-48
                + tf_w * 4            # 0-20
                + min(conf_count, 3) * 6  # 0-18
                + min(rr, 5) * 3      # 0-15
            ))

            # Label
            _type_labels = {
                "ob": "Order Block", "fvg": "FVG", "ftr": "FTR",
                "breaker": "Breaker", "qml": "QML", "ote": "OTE",
                "sr": "S/R", "range": "Range", "tt3": "TT3",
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
        if btc_df is not None and "trend" in btc_df.columns and len(btc_df) > 0:
            ctx["btc_trend"] = int(btc_df["trend"].iloc[-1])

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
        from core.ftr_detector import get_active_ftrs
        from core.structure_patterns import get_active_qml
        from core.sr_channels import get_sr_channels
        from core.ote_detector import get_active_otes
        from core.range_detector import get_active_ranges
        from core.tt3_detector import get_active_tt3s
        from core.failure_swing_detector import get_active_failure_swings

        zones: list[Zone] = []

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
            except Exception:
                pass

            # Breaker Blocks
            try:
                for bb in get_active_breakers(df, lookback=n)[:6]:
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
            except Exception:
                pass

            # FVGs
            try:
                for fvg in get_active_fvgs(df, lookback=n)[:8]:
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
            except Exception:
                pass

            # FTR zones
            try:
                for ftr in get_active_ftrs(df, lookback=n)[:6]:
                    zones.append(Zone(
                        zone_type="ftr",
                        direction=ftr["direction"],
                        top=ftr["top"],
                        bottom=ftr["bottom"],
                        strength=ftr.get("strength", 1.0),
                        age=ftr.get("age", 0),
                        timeframe=tf_key,
                        source_data=ftr,
                    ))
            except Exception:
                pass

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
            except Exception:
                pass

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
            except Exception:
                pass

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
            except Exception:
                pass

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
            except Exception:
                pass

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

    # ── SL/TP Calculation ────────────────────────────────────────────

    @staticmethod
    def _calc_sl_tp(
        direction: str,
        entry: float,
        zone: Zone,
        df_dict: dict,
        ltf_key: str,
        mtf_key: str,
        atr: float,
        tight_sl: bool = False,
    ) -> tuple[float, list[float], float] | None:
        """Calculate SL/TP from structural zone. Returns (sl, [tp1,tp2], rr) or None.

        Args:
            tight_sl: If True, place SL just beyond zone edge (ICT-style OB stop).
                      Used by dragon_fruit where SL sits just below/above the OB.
        """
        dir_int = 1 if direction == "long" else -1

        ltf_df = df_dict.get(ltf_key)
        mtf_df = df_dict.get(mtf_key)
        if ltf_df is None or mtf_df is None:
            return None

        if tight_sl:
            # ICT-style tight SL: just beyond the zone edge + small ATR buffer
            if direction == "long":
                sl = zone.bottom - atr * 0.3
                risk = entry - sl
            else:
                sl = zone.top + atr * 0.3
                risk = sl - entry

            # Reject if risk too small (< 0.5 ATR) or too large (> 3% of price)
            if risk <= 0 or risk < atr * 0.5 or risk / entry > 0.03:
                return None

            # TP still uses DOL targets
            targets = BaseStrategy.find_dol_targets(
                direction=dir_int,
                entry_price=entry,
                risk=risk,
                ltf_df=ltf_df,
                mtf_df=mtf_df,
                atr=atr,
                min_rr=1.0,
            )
            if not targets:
                return None  # no real DOL targets
            tp1 = targets[0]
            tp2 = targets[1] if len(targets) > 1 else (
                entry + risk * 3.0 if direction == "long" else entry - risk * 3.0
            )
            # Weighted R:R: 50% TP1 + 50% TP2
            tp1_rr = abs(tp1 - entry) / risk
            tp2_rr = abs(tp2 - entry) / risk
            rr = round(0.5 * tp1_rr + 0.5 * tp2_rr, 2)
            if rr < 2.0:
                return None
            return (sl, [tp1, tp2], rr)

        # Default: structural SL (swing low/high + ATR buffer)
        ref_sl = zone.bottom if direction == "long" else zone.top
        result = BaseStrategy.calc_structural_sl_tp(
            direction=dir_int,
            entry_price=entry,
            ref_sl_level=ref_sl,
            ltf_df=ltf_df,
            mtf_df=mtf_df,
            atr=atr,
        )
        if result is None:
            return None

        sl, tp1, tp2 = result
        risk = abs(entry - sl)
        if risk <= 0 or risk < atr * 0.5:
            return None
        # Weighted R:R: 50% TP1 + 50% TP2
        tp1_rr = abs(tp1 - entry) / risk
        tp2_rr = abs(tp2 - entry) / risk
        rr = round(0.5 * tp1_rr + 0.5 * tp2_rr, 2)
        if rr < 2.0:
            return None
        return (sl, [tp1, tp2], rr)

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

    @staticmethod
    def _get_ltf_confirmation(ltf_df: pd.DataFrame, direction: int) -> str | None:
        """Check LTF for reversal candle or structure break.

        Only high-quality confirmations: engulfing, pinbar, or LTF BOS/CHoCH.
        Rejection and inside_bar removed — too noisy for OB retest entries.
        """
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
        """Find most recent liquidity sweep in last N bars.

        Returns full candle data for SFP validation:
        - direction: 1=buyside swept, -1=sellside swept
        - level: the liquidity level that was swept
        - bars_ago: how many bars ago
        - wick_extreme: sweep candle's wick tip (high for buyside, low for sellside)
        - candle_open/close/high/low: sweep candle OHLC
        - sweep_wick_pct: how far past the level price went (%)
        - rejection_ratio: wick beyond level / total candle range (0-1)
        """
        if "sweep" not in ltf_df.columns:
            return None
        recent = ltf_df.iloc[-lookback:]
        for i in range(len(recent) - 1, -1, -1):
            s = int(recent["sweep"].iloc[i])
            if s != 0:
                h = float(recent["high"].iloc[i])
                l = float(recent["low"].iloc[i])
                o = float(recent["open"].iloc[i])
                c = float(recent["close"].iloc[i])
                level = float(recent["sweep_price"].iloc[i]) if "sweep_price" in recent.columns else 0
                candle_range = h - l if h > l else 1e-10

                if s == 1:  # buyside sweep — upper wick is the rejection
                    wick_extreme = h
                    rejection_ratio = (h - max(o, c)) / candle_range
                else:  # sellside sweep — lower wick is the rejection
                    wick_extreme = l
                    rejection_ratio = (min(o, c) - l) / candle_range
                swp = float(recent["sweep_wick_pct"].iloc[i]) if "sweep_wick_pct" in recent.columns else 0

                # Direction-based confirmation: next close in trade direction
                confirm_candle_close = None
                if i + 1 < len(recent):
                    nc_c = float(recent["close"].iloc[i + 1])
                    if s == 1 and nc_c < c:  # buyside swept → next close < sweep close
                        confirm_candle_close = nc_c
                    elif s == -1 and nc_c > c:  # sellside swept → next close > sweep close
                        confirm_candle_close = nc_c

                return {
                    "direction": s,
                    "level": level,
                    "bars_ago": len(recent) - 1 - i,
                    "wick_extreme": wick_extreme,
                    "candle_open": o,
                    "candle_close": c,
                    "candle_high": h,
                    "candle_low": l,
                    "sweep_wick_pct": swp,
                    "rejection_ratio": rejection_ratio,
                    "confirm_candle_close": confirm_candle_close,
                }
        return None

    # ═════════════════════════════════════════════════════════════════
    #  CONCEPT MATCHERS
    # ═════════════════════════════════════════════════════════════════

    def _match_dragon_fruit(
        self, zones: list[Zone], df_dict: dict, ctx: dict,
        price: float, atr: float,
    ) -> list[ConceptMatch]:
        """Dragon Fruit: OB + FVG overlap — highest reliability.

        Alfa Crypto rules:
        1. OB and FVG must overlap in price AND be from the same timeframe
           (same impulsive move creates both)
        2. A BOS/CHoCH must have occurred in that direction (MSB confirmation)
        3. Price must have left the zone and returned (impulse-and-retest)
        4. LTF confirmation (reversal candle or LTF BOS) strengthens the signal
        """
        matches = []
        obs = [z for z in zones if z.zone_type == "ob"]
        fvgs = [z for z in zones if z.zone_type == "fvg"]
        ltf_df = df_dict.get(ctx["ltf"])

        for ob in obs:
            for fvg in fvgs:
                if ob.direction != fvg.direction:
                    continue
                # Same timeframe only
                if ob.timeframe != fvg.timeframe:
                    continue
                # Temporal proximity (same impulse move)
                if abs(ob.age - fvg.age) > 5:
                    continue
                # Proximity: OB and FVG must overlap or be within 2 ATR
                gap = 0.0
                if ob.bottom > fvg.top:
                    gap = ob.bottom - fvg.top
                elif fvg.bottom > ob.top:
                    gap = fvg.bottom - ob.top
                if gap > atr * 2.0:
                    continue

                direction = "long" if ob.direction == 1 else "short"

                # Require BOS/CHoCH (Market Structure Break)
                tf_df = df_dict.get(ob.timeframe)
                if tf_df is not None and "bos" in tf_df.columns:
                    recent = tf_df.iloc[-20:]
                    has_msb = False
                    for i in range(len(recent)):
                        bos_val = int(recent["bos"].values[i]) if "bos" in recent.columns else 0
                        choch_val = int(recent["choch"].values[i]) if "choch" in recent.columns else 0
                        if ob.direction == 1 and (bos_val == 1 or choch_val == 1):
                            has_msb = True
                            break
                        if ob.direction == -1 and (bos_val == -1 or choch_val == -1):
                            has_msb = True
                            break
                    if not has_msb:
                        continue

                # Impulse-and-retest — price must have left zone then returned
                retest_df = df_dict.get(ob.timeframe, ltf_df)
                if retest_df is not None:
                    if not self._has_impulse_and_retest(retest_df, ob, atr, min_away_mult=1.0):
                        continue

                # Price must be approaching the OB zone (within 2 ATR)
                if not self._price_in_zone(price, ob, atr, 2.0):
                    continue

                # Entry at the nearest zone edge (limit order logic)
                if ob.direction == 1:  # bullish — entry at zone top
                    entry = ob.top
                else:  # bearish — entry at zone bottom
                    entry = ob.bottom

                confirm = self._get_ltf_confirmation(ltf_df, ob.direction) if ltf_df is not None else None

                result = self._calc_sl_tp(direction, entry, ob, df_dict, ctx["ltf"], ctx["mtf"], atr, tight_sl=True)
                if result is None:
                    continue
                sl, tps, rr = result

                matches.append(ConceptMatch(
                    concept_name="dragon_fruit",
                    direction=direction,
                    primary_zone=ob,
                    confluence_zones=[fvg],
                    confirmation_type=confirm or "zone_touch",
                    entry_price=entry,
                    stop_loss=sl,
                    take_profit=tps,
                    risk_reward=rr,
                    base_score=CONCEPT_SCORES["dragon_fruit"],
                    trigger_reason=f"Dragon Fruit: OB+FVG proximity @ {entry:.2f} ({ob.timeframe})",
                ))

        return matches

    def _match_ob_retest(
        self, zones: list[Zone], df_dict: dict, ctx: dict,
        price: float, atr: float,
    ) -> list[ConceptMatch]:
        """OB Retest: first return to active LTF/MTF OB with optional LTF confirmation.

        PDF-aligned rules:
        - Only 15m/1h OBs used for entry (HTF OBs = bias/confluence only)
        - Entry defaults to the nearest zone edge on first return
        - Strong first-touch OBs may trigger without LTF confirmation if confluence exists
        - SL stays just beyond the outer edge + 0.3 ATR buffer
        - Real DOL targets required (min 2), no fallback TPs
        """
        matches = []
        htf = ctx.get("htf", "4h")
        ltf_df = df_dict.get(ctx["ltf"])
        if ltf_df is None or len(ltf_df) < 5:
            return matches

        entry_obs = [z for z in zones if z.zone_type == "ob" and z.timeframe != htf]
        htf_obs = [z for z in zones if z.zone_type == "ob" and z.timeframe == htf]

        bar_high = float(ltf_df["high"].iloc[-1])
        bar_low = float(ltf_df["low"].iloc[-1])

        if not hasattr(self, '_ob_dbg'):
            self._ob_dbg = {"total": 0, "quality": 0, "width": 0, "touch": 0,
                            "retest": 0, "confirm": 0, "risk": 0, "dol": 0, "rr": 0, "pass": 0}

        for ob in entry_obs:
            self._ob_dbg["total"] += 1

            if ob.strength < 0.25:
                self._ob_dbg["quality"] += 1
                continue

            if (ob.top - ob.bottom) > atr * 2.0:
                self._ob_dbg["width"] += 1
                continue

            if not self._bar_touches_zone(bar_high, bar_low, ob, atr, 0.3):
                self._ob_dbg["touch"] += 1
                continue

            retest_df = df_dict.get(ob.timeframe)
            if retest_df is None:
                retest_df = ltf_df
            if not self._has_impulse_and_retest(retest_df, ob, atr, min_away_mult=1.0):
                self._ob_dbg["retest"] += 1
                continue

            direction = "long" if ob.direction == 1 else "short"
            entry = ob.top if direction == "long" else ob.bottom

            aligned_htf_obs = [
                h for h in htf_obs
                if h.direction == ob.direction and self._zones_overlap(ob, h)
            ]
            local_confluence = [
                z for z in zones
                if z is not ob
                and z.zone_type in ("fvg", "sr", "range")
                and z.direction in (0, ob.direction)
                and self._zones_overlap(ob, z)
            ]
            has_fvg_confluence = any(z.zone_type == "fvg" for z in local_confluence)
            has_sr_confluence = any(z.zone_type in ("sr", "range") for z in local_confluence)
            first_return = int(ob.source_data.get("touches", 0)) <= 1
            htf_aligned = bool(aligned_htf_obs)

            confirm = self._get_ltf_confirmation(ltf_df, ob.direction)
            aggressive_touch_ok = (
                first_return
                and ob.strength >= 0.45
                and (htf_aligned or has_fvg_confluence or has_sr_confluence)
            )
            if confirm is None and not aggressive_touch_ok:
                self._ob_dbg["confirm"] += 1
                continue
            if confirm is None:
                confirm = "zone_touch"

            if direction == "long":
                sl = ob.bottom - atr * 0.3
                risk = entry - sl
            else:
                sl = ob.top + atr * 0.3
                risk = sl - entry

            if risk <= 0 or risk < atr * 0.3:
                self._ob_dbg["risk"] += 1
                continue
            if risk / entry > 0.03:
                self._ob_dbg["risk"] += 1
                continue

            from strategies.base_strategy import BaseStrategy
            dir_int = 1 if direction == "long" else -1
            mtf_df = df_dict.get(ctx["mtf"])
            if mtf_df is None:
                mtf_df = ltf_df
            _tp_tf_step = {"4h": "1h", "1h": "15m", "15m": "5m", "30m": "15m"}
            tp_sub_tf = _tp_tf_step.get(ob.timeframe, "5m")
            sub_ltf_df = df_dict.get(tp_sub_tf)
            targets = BaseStrategy.find_dol_targets(
                direction=dir_int, entry_price=entry, risk=risk,
                ltf_df=ltf_df, mtf_df=mtf_df, atr=atr, min_rr=1.0,
                sub_ltf_df=sub_ltf_df,
            )
            if len(targets) < 2:
                self._ob_dbg["dol"] += 1
                continue
            tp1, tp2 = targets[0], targets[1]

            tp1_rr = abs(tp1 - entry) / risk
            tp2_rr = abs(tp2 - entry) / risk
            rr = round(0.5 * tp1_rr + 0.5 * tp2_rr, 2)
            if rr < 2.0:
                self._ob_dbg["rr"] += 1
                continue

            self._ob_dbg["pass"] += 1

            trigger = f"OB Retest @ {entry:.2f} ({ob.timeframe})"
            if confirm == "zone_touch":
                trigger += " [first touch]"
            elif confirm == "ltf_bos":
                trigger += " [ltf break]"
            else:
                trigger += f" [{confirm}]"
            if has_fvg_confluence:
                trigger += " [imbalance]"
            if has_sr_confluence:
                trigger += " [S/R]"
            if htf_aligned:
                trigger += " [HTF aligned]"

            matches.append(ConceptMatch(
                concept_name="ob_retest",
                direction=direction,
                primary_zone=ob,
                confluence_zones=local_confluence + aligned_htf_obs,
                confirmation_type=confirm,
                entry_price=entry,
                stop_loss=sl,
                take_profit=[tp1, tp2],
                risk_reward=rr,
                base_score=CONCEPT_SCORES["ob_retest"],
                trigger_reason=trigger,
                metadata={
                    "first_return": first_return,
                    "pdf_touch_entry": confirm == "zone_touch",
                },
            ))

        logger.debug("OB_DBG: %s", self._ob_dbg)

        return matches

    def _match_liq_sweep_reversal(
        self, zones: list[Zone], df_dict: dict, ctx: dict,
        price: float, atr: float,
    ) -> list[ConceptMatch]:
        """Liq Sweep Reversal (SFP) — LuxAlgo faithful port.

        SETUP-based entry (like LuxAlgo TradingView):
        1. SFP detected: wick exceeds pivot, body stays inside → ENTER
        2. SL = SFP wick extreme + 0.15 ATR buffer (tight, near swing)
        3. TP1 = 1.5R fixed, TP2 = opposite level (neckline) or DOL
        4. Each SFP level traded only once (cooldown/dedup)

        Key insight: entering at SETUP (not confirmation) keeps entry
        near the swing level → small risk, meaningful SL, high WR.
        """
        from core.sfp_detector import scan_sfp

        matches = []
        ltf_df = df_dict.get(ctx["ltf"])
        if ltf_df is None or len(ltf_df) < 20:
            return matches

        current_bar = len(ltf_df) - 1

        # Monotonically increasing call sequence — fixes cooldown/purge
        # bug where current_bar (= len(window)-1) stays constant after
        # the sliding window reaches its max size (~300).
        call_seq = self._sfp_cooldown.get("call_seq", 0) + 1
        self._sfp_cooldown["call_seq"] = call_seq

        used = self._sfp_cooldown.get("used_levels", [])

        # Purge old used entries (> 50 calls ≈ 200 bars with check_every_n=4)
        used = [u for u in used if call_seq - u["seq"] < 50]
        self._sfp_cooldown["used_levels"] = used

        # Min 2 calls between any SFP trade (≈ 8 bars with check_every_n=4)
        last_seq = self._sfp_cooldown.get("last_trade_seq", -9999)
        if call_seq - last_seq < 2:
            return matches

        # ── Run LuxAlgo SFP scanner on LTF data ──
        # swing_length=50 matches LuxAlgo default: only significant
        # swing points (12.5h on 15m) produce valid SFPs.
        sfp_signals = scan_sfp(ltf_df, swing_length=50)

        # Find most recent SETUP signal (within last 3 bars).
        # Enter at setup like LuxAlgo, not at confirmation.
        # 3-bar window matches signal_check_every_n=4 (max delay = 3).
        recent = None
        for s in reversed(sfp_signals):
            bars_since_setup = current_bar - s.bar_index
            if 0 <= bars_since_setup <= 3:
                recent = s
                break

        if recent is None:
            return matches

        sweep_level = recent.swing_price

        # Level dedup: don't trade same area twice (ATR-based proximity)
        for u in used:
            if abs(sweep_level - u["level"]) < atr * 0.5:
                return matches

        # ── Direction ──
        if recent.direction == "bullish":
            trade_dir = "long"
            dir_int = 1
        else:
            trade_dir = "short"
            dir_int = -1

        # ── Entry / SL ──
        entry = price
        if trade_dir == "long":
            sl = recent.wick_low - atr * 0.15
        else:
            sl = recent.wick_high + atr * 0.15
        risk = abs(entry - sl)

        # SL validation
        if trade_dir == "long" and sl >= entry:
            return matches
        if trade_dir == "short" and sl <= entry:
            return matches
        if risk < atr * 0.30:
            return matches
        if risk > atr * 1.5:
            sl = entry - atr * 1.5 if trade_dir == "long" else entry + atr * 1.5
            risk = atr * 1.5

        # ── TP: fixed 1.5R for TP1, opposite level (neckline) for TP2 ──
        tp1 = entry + risk * 1.5 * dir_int

        # TP2: use the SFP opposite level (neckline) as the natural target.
        # This is where ~75% of SFPs reach per LuxAlgo statistics.
        oppos_rr = abs(entry - recent.oppos_price) / risk if risk > 0 else 0
        tp2 = None
        if oppos_rr >= 2.0:
            tp2 = recent.oppos_price
        else:
            # Opposite too close — use DOL target or fallback
            _tp_tf_step = {"4h": "1h", "1h": "15m", "15m": "5m", "30m": "15m"}
            tp_sub_tf = _tp_tf_step.get(ctx["ltf"], "5m")
            sub_ltf_df = df_dict.get(tp_sub_tf)
            sr_targets = BaseStrategy.find_dol_targets(
                direction=dir_int, entry_price=entry, risk=risk,
                ltf_df=ltf_df, mtf_df=df_dict.get(ctx["mtf"]),
                atr=atr, min_rr=2.0, sub_ltf_df=sub_ltf_df,
            )
            if sr_targets:
                for t in sr_targets:
                    t_rr = abs(t - entry) / risk
                    if t_rr >= 2.0:
                        tp2 = t
                        break
        if tp2 is None:
            tp2 = entry + risk * 3.0 * dir_int

        tps = [tp1, tp2]
        tp1_rr = abs(tps[0] - entry) / risk
        tp2_rr = abs(tps[1] - entry) / risk
        rr = round(0.5 * tp1_rr + 0.5 * tp2_rr, 2)
        if rr < 1.5:
            return matches

        bars_since = current_bar - recent.bar_index
        print(f"LSR_DBG: SFP {trade_dir} @ {sweep_level:.0f} | entry={entry:.0f} "
              f"sl={sl:.0f} risk={risk:.0f} setup_ago={bars_since} "
              f"opposite={recent.oppos_price:.0f} oppos_rr={oppos_rr:.1f} RR={rr}")

        zone_margin = max(atr * 0.15, abs(sweep_level - (recent.wick_high if dir_int == -1 else recent.wick_low)))
        pseudo_zone = Zone(
            "sweep", dir_int,
            sweep_level + zone_margin, sweep_level - zone_margin,
            1.0, 0, ctx["ltf"],
        )

        matches.append(ConceptMatch(
            concept_name="liq_sweep_reversal",
            direction=trade_dir,
            primary_zone=pseudo_zone,
            confirmation_type="sfp_confirmed",
            entry_price=entry,
            stop_loss=sl,
            take_profit=tps,
            risk_reward=rr,
            base_score=CONCEPT_SCORES["liq_sweep_reversal"],
            trigger_reason=f"SFP @ {sweep_level:.0f} setup_ago={bars_since}",
            metadata={
                "wick_stop": True,
                "bars_after_sweep": bars_since,
                "market_entry": True,
            },
        ))

        # Record: this level is used
        self._sfp_cooldown["last_trade_seq"] = call_seq
        self._sfp_cooldown["used_levels"].append({
            "level": sweep_level, "seq": call_seq,
        })

        return matches

    def _match_qml_pattern(
        self, zones: list[Zone], df_dict: dict, ctx: dict,
        price: float, atr: float,
    ) -> list[ConceptMatch]:
        """QML Pattern: Quasimodo level retest with LTF confirmation."""
        matches = []
        qmls = [z for z in zones if z.zone_type == "qml"]
        ltf_df = df_dict.get(ctx["ltf"])

        for qml in qmls:
            if not self._price_in_zone(price, qml, atr, 0.3):
                continue

            direction = "long" if qml.direction == 1 else "short"
            entry = qml.midpoint

            confirm = self._get_ltf_confirmation(ltf_df, qml.direction) if ltf_df is not None else None

            # SL direkt head seviyesinde: Bearish → HH üstü, Bullish → LL altı
            head = qml.source_data.get("head", 0)
            if head <= 0:
                continue
            if direction == "long":
                sl = head - atr * 0.5
            else:
                sl = head + atr * 0.5

            risk = abs(entry - sl)
            if risk <= 0 or risk / entry > 0.08:
                continue

            # TP1 = MSB seviyesi (Bullish → HH, Bearish → LL)
            msb = qml.source_data.get("msb", 0)
            tp1 = msb if msb > 0 else (entry + risk * 2 if direction == "long" else entry - risk * 2)

            # TP2 = DOL hedefi — use one-step-down TF for finer S/R
            dir_int = 1 if direction == "long" else -1
            _tp_tf_step = {"4h": "1h", "1h": "15m", "15m": "5m", "30m": "15m"}
            tp_sub_tf = _tp_tf_step.get(qml.timeframe, "5m")
            sub_ltf_df = df_dict.get(tp_sub_tf)
            all_targets = BaseStrategy.find_dol_targets(
                direction=dir_int,
                entry_price=entry,
                risk=risk,
                ltf_df=df_dict.get(ctx["ltf"]),
                mtf_df=df_dict.get(ctx["mtf"]),
                atr=atr,
                min_rr=1.5,
                sub_ltf_df=sub_ltf_df,
            )
            if direction == "long":
                beyond = [t for t in all_targets if t > tp1]
            else:
                beyond = [t for t in all_targets if t < tp1]
            tp2 = beyond[0] if beyond else (entry + risk * 3 if direction == "long" else entry - risk * 3)

            tps = [tp1, tp2]
            tp1_rr = abs(tp1 - entry) / risk if risk > 0 else 0
            tp2_rr = abs(tp2 - entry) / risk if risk > 0 else 0
            rr = round(0.5 * tp1_rr + 0.5 * tp2_rr, 2)

            if rr < 2.0:
                continue  # minimum RR requirement

            matches.append(ConceptMatch(
                concept_name="qml_pattern",
                direction=direction,
                primary_zone=qml,
                confirmation_type=confirm or "zone_touch",
                entry_price=entry,
                stop_loss=sl,
                take_profit=tps,
                risk_reward=rr,
                base_score=CONCEPT_SCORES["qml_pattern"],
                trigger_reason=f"QML Pattern @ {entry:.2f} head={head:.2f} ({qml.timeframe})",
            ))
        return matches

    def _match_breaker_retest(
        self, zones: list[Zone], df_dict: dict, ctx: dict,
        price: float, atr: float,
    ) -> list[ConceptMatch]:
        """Breaker Block Retest: price pulled back to CHoCH-based breaker zone."""
        matches = []
        breakers = [z for z in zones if z.zone_type == "breaker"]
        ltf_df = df_dict.get(ctx["ltf"])
        if ltf_df is None or len(ltf_df) < 5:
            return matches

        bar_high = float(ltf_df["high"].iloc[-1])
        bar_low = float(ltf_df["low"].iloc[-1])

        for bb in breakers:
            # Quality gate: skip weak breakers
            if bb.strength < 0.25:
                continue

            # Zone width filter: skip breakers wider than 2 ATR
            if (bb.top - bb.bottom) > atr * 2.0:
                continue

            if not self._bar_touches_zone(bar_high, bar_low, bb, atr, 0.3):
                continue

            # Must be a true retest: price moved away then returned
            retest_df = df_dict.get(bb.timeframe)
            if retest_df is None:
                retest_df = ltf_df
            if not self._has_impulse_and_retest(retest_df, bb, atr, min_away_mult=1.0):
                continue

            direction = "long" if bb.direction == 1 else "short"

            # Entry at zone EDGE (consistent with ob_retest)
            if direction == "long":
                entry = bb.top
            else:
                entry = bb.bottom

            # LTF confirmation REQUIRED (reversal candle or MSB)
            confirm = self._get_ltf_confirmation(ltf_df, bb.direction)
            if confirm is None:
                continue

            # SL: zone edge + buffer, capped at 1.5 ATR max risk
            if direction == "long":
                zone_sl = bb.bottom - atr * 0.5
                max_sl = entry - atr * 1.5
                sl = max(zone_sl, max_sl)
                risk = entry - sl
            else:
                zone_sl = bb.top + atr * 0.5
                max_sl = entry + atr * 1.5
                sl = min(zone_sl, max_sl)
                risk = sl - entry

            if risk <= 0 or risk < atr * 0.3:
                continue
            if risk / entry > 0.03:
                continue

            # TP from DOL targets — use one-step-down TF for finer S/R
            from strategies.base_strategy import BaseStrategy
            dir_int = 1 if direction == "long" else -1
            mtf_df = df_dict.get(ctx["mtf"])
            if mtf_df is None:
                mtf_df = ltf_df
            _tp_tf_step = {"4h": "1h", "1h": "15m", "15m": "5m", "30m": "15m"}
            tp_sub_tf = _tp_tf_step.get(bb.timeframe, "5m")
            sub_ltf_df = df_dict.get(tp_sub_tf)
            targets = BaseStrategy.find_dol_targets(
                direction=dir_int, entry_price=entry, risk=risk,
                ltf_df=ltf_df, mtf_df=mtf_df, atr=atr, min_rr=0.8,
                sub_ltf_df=sub_ltf_df,
            )
            tp1 = targets[0] if targets else (
                entry + risk * 1.5 if direction == "long" else entry - risk * 1.5)
            tp2 = targets[1] if len(targets) > 1 else (
                entry + risk * 2.5 if direction == "long" else entry - risk * 2.5)

            tp1_rr = abs(tp1 - entry) / risk
            tp2_rr = abs(tp2 - entry) / risk
            rr = round(0.5 * tp1_rr + 0.5 * tp2_rr, 2)
            if rr < 1.5:
                continue

            matches.append(ConceptMatch(
                concept_name="breaker_retest",
                direction=direction,
                primary_zone=bb,
                confirmation_type=confirm,
                entry_price=entry,
                stop_loss=sl,
                take_profit=[tp1, tp2],
                risk_reward=rr,
                base_score=CONCEPT_SCORES["breaker_retest"],
                trigger_reason=f"Breaker Retest @ {entry:.2f} ({bb.timeframe})",
            ))
        return matches

    def _match_ftr_retest(
        self, zones: list[Zone], df_dict: dict, ctx: dict,
        price: float, atr: float,
    ) -> list[ConceptMatch]:
        """FTR Retest: first-time-back to the FTR zone, optionally with LTF confirmation.

        PDF-aligned rules:
        - This matcher trades FTB / first return only
        - Entry defaults to the nearest zone edge on the first return
        - Strong FTR + imbalance/OB confluence may trigger directly on touch
        - SL is the wick extreme of the FTR waiting candle(s)
        """
        matches = []
        ftrs = [z for z in zones if z.zone_type == "ftr"]
        ltf_df = df_dict.get(ctx["ltf"])

        for ftr in ftrs:
            if not self._price_in_zone(price, ftr, atr, 0.3):
                continue

            retest_df = df_dict.get(ftr.timeframe)
            if retest_df is None:
                retest_df = ltf_df
            if not self._has_impulse_and_retest(retest_df, ftr, atr, min_away_mult=1.0):
                continue

            src = ftr.source_data if isinstance(ftr.source_data, dict) else {}
            first_return = int(src.get("touches", 0)) <= 1
            if not first_return:
                continue

            direction = "long" if ftr.direction == 1 else "short"
            entry = ftr.top if direction == "long" else ftr.bottom

            local_confluence = [
                z for z in zones
                if z is not ftr
                and z.zone_type in ("ob", "fvg")
                and z.direction == ftr.direction
                and self._zones_overlap(ftr, z)
            ]
            has_fvg_confluence = any(z.zone_type == "fvg" for z in local_confluence)
            has_ob_confluence = any(z.zone_type == "ob" for z in local_confluence)

            confirm = self._get_ltf_confirmation(ltf_df, ftr.direction) if ltf_df is not None else None
            aggressive_touch_ok = ftr.strength >= 1.75 and (has_fvg_confluence or has_ob_confluence)
            if confirm is None and not aggressive_touch_ok:
                continue
            if confirm is None:
                confirm = "zone_touch"

            wick_low = src.get("wick_low", ftr.bottom)
            wick_high = src.get("wick_high", ftr.top)
            if direction == "long":
                sl = wick_low
                risk = entry - sl
            else:
                sl = wick_high
                risk = sl - entry

            if risk <= 0 or risk < atr * 0.05 or risk / entry > 0.03:
                continue

            dir_int = 1 if direction == "long" else -1
            mtf_df = df_dict.get(ctx["mtf"])
            if ltf_df is None or mtf_df is None:
                continue
            _tp_tf_step = {"4h": "1h", "1h": "15m", "15m": "5m", "30m": "15m"}
            tp_sub_tf = _tp_tf_step.get(ftr.timeframe, "5m")
            sub_ltf_df = df_dict.get(tp_sub_tf)
            targets = BaseStrategy.find_dol_targets(
                direction=dir_int,
                entry_price=entry,
                risk=risk,
                ltf_df=ltf_df,
                mtf_df=mtf_df,
                atr=atr,
                min_rr=1.0,
                sub_ltf_df=sub_ltf_df,
            )
            if not targets:
                continue
            tp1 = targets[0]
            tp2 = targets[1] if len(targets) > 1 else (
                entry + risk * 3.0 if direction == "long" else entry - risk * 3.0
            )
            tp1_rr = abs(tp1 - entry) / risk
            tp2_rr = abs(tp2 - entry) / risk
            rr = round(0.5 * tp1_rr + 0.5 * tp2_rr, 2)
            if rr < 1.5:
                continue

            trigger = f"FTR Retest @ {entry:.2f} ({ftr.timeframe})"
            if confirm == "zone_touch":
                trigger += " [FTB]"
            elif confirm == "ltf_bos":
                trigger += " [ltf break]"
            else:
                trigger += f" [{confirm}]"
            if has_fvg_confluence:
                trigger += " [imbalance]"
            if has_ob_confluence:
                trigger += " [OB leave]"

            matches.append(ConceptMatch(
                concept_name="ftr_retest",
                direction=direction,
                primary_zone=ftr,
                confluence_zones=local_confluence,
                confirmation_type=confirm,
                entry_price=entry,
                stop_loss=sl,
                take_profit=[tp1, tp2],
                risk_reward=rr,
                base_score=CONCEPT_SCORES["ftr_retest"],
                trigger_reason=trigger,
                metadata={
                    "first_return": first_return,
                    "pdf_touch_entry": confirm == "zone_touch",
                },
            ))
        return matches

    def _match_ote_retest(
        self, zones: list[Zone], df_dict: dict, ctx: dict,
        price: float, atr: float,
    ) -> list[ConceptMatch]:
        """OTE Retest (Sihirli Fibo): golden zone (0.5-0.65) + S&D confluence.

        Entry requires:
        1. Price in OTE golden zone (0.5-0.65 fib retracement)
        2. Golden zone MUST overlap with an S&D zone (OB or FVG) - confluence
        3. LTF confirmation (reversal candle or market structure break)
        4. SL at stop zone (beyond 0.786 fib level)
        5. TP targets: fib extensions -0.236, -0.618, -1.0
        """
        matches = []
        otes = [z for z in zones if z.zone_type == "ote"]
        ltf_df = df_dict.get(ctx["ltf"])

        # OTE = trend-following pullback entry — MUST align with HTF trend
        htf_trend = ctx.get("htf_trend", 0)

        # Collect S&D zones for confluence check
        sd_zones = [z for z in zones if z.zone_type in ("ob", "fvg")]

        for ote in otes:
            # Hard block: OTE against HTF trend is never valid
            if htf_trend != 0 and ote.direction != htf_trend:
                continue

            if not self._price_in_zone(price, ote, atr, 0.3):
                continue

            # ── S&D Confluence REQUIRED ──────────────────────────────
            # OTE golden zone must overlap with at least one OB or FVG
            has_confluence = False
            confluence_zone = None
            for sd in sd_zones:
                if sd.direction != ote.direction:
                    continue
                if self._zones_overlap(ote, sd):
                    has_confluence = True
                    confluence_zone = sd
                    break
            if not has_confluence:
                continue  # no S&D confluence → skip

            # Must be a true retest: price moved away then returned
            retest_df = df_dict.get(ote.timeframe)
            if retest_df is None:
                retest_df = ltf_df
            if not self._has_impulse_and_retest(retest_df, ote, atr, min_away_mult=1.0):
                continue

            direction = "long" if ote.direction == 1 else "short"
            entry = ote.midpoint

            # ── LTF confirmation REQUIRED ────────────────────────────
            confirm = self._get_ltf_confirmation(ltf_df, ote.direction) if ltf_df is not None else None
            if confirm is None:
                continue  # need reversal or market structure break

            # ── SL at stop zone (0.786 fib) ──────────────────────────
            src = ote.source_data
            stop_bottom = src.get("stop_bottom")  # 0.786 level
            if stop_bottom and stop_bottom > 0:
                sl_buffer = atr * 0.3
                if direction == "long":
                    sl = stop_bottom - sl_buffer  # below 0.786
                else:
                    sl = src.get("stop_top", stop_bottom) + sl_buffer  # above 0.786
            else:
                # Fallback: tight SL at zone edge
                if direction == "long":
                    sl = ote.bottom - atr * 0.3
                else:
                    sl = ote.top + atr * 0.3

            risk = abs(entry - sl)
            if risk <= 0 or risk / entry > 0.05:
                continue

            # ── TP: DOL targets (structural S/R, OB, FVG) ─────────────
            dir_int = 1 if direction == "long" else -1
            mtf_df = df_dict.get(ctx["mtf"])
            tps = BaseStrategy.find_dol_targets(dir_int, entry, risk, ltf_df, mtf_df, atr)
            if not tps:
                tps = [entry + risk * 2.5 * dir_int, entry + risk * 4.0 * dir_int]

            tp1_rr = abs(tps[0] - entry) / risk if risk > 0 else 0
            tp2_rr = abs(tps[-1] - entry) / risk if risk > 0 else 0
            rr = round(0.5 * tp1_rr + 0.5 * tp2_rr, 2)
            if rr < 2.0:
                continue

            sd_label = f"{confluence_zone.zone_type.upper()} {confluence_zone.timeframe}" if confluence_zone else ""
            matches.append(ConceptMatch(
                concept_name="ote_retest",
                direction=direction,
                primary_zone=ote,
                confluence_zones=[confluence_zone] if confluence_zone else [],
                confirmation_type=confirm,
                entry_price=entry,
                stop_loss=sl,
                take_profit=tps,
                risk_reward=rr,
                base_score=CONCEPT_SCORES["ote_retest"],
                trigger_reason=f"OTE + {sd_label} @ {entry:.2f} golden zone ({ote.timeframe})",
            ))
        return matches

    def _match_range_bounce(
        self, zones: list[Zone], df_dict: dict, ctx: dict,
        price: float, atr: float,
    ) -> list[ConceptMatch]:
        """Range Bounce: price at range boundary with fakeout/bounce confirmation."""
        matches = []
        range_zones = [z for z in zones if z.zone_type == "range"]
        ltf_df = df_dict.get(ctx["ltf"])

        htf_trend = ctx.get("htf_trend", 0)

        for rz in range_zones:
            if not self._price_in_zone(price, rz, atr, 0.3):
                continue

            direction = "long" if rz.direction == 1 else "short"
            dir_int = rz.direction

            # Counter-trend range bounce: penalty in scoring, not hard reject.
            # Range bounce is inherently counter-trend (dip buy in downtrend,
            # top sell in uptrend) - valid if zone + confirmation are strong.
            counter_trend = (
                (htf_trend == -1 and direction == "long")
                or (htf_trend == 1 and direction == "short")
            )
            src = rz.source_data
            r_top = src.get("range_top", rz.top)
            r_low = src.get("range_low", rz.bottom)
            midpoint = src.get("midpoint", (r_top + r_low) / 2)

            last = ltf_df.iloc[-1] if ltf_df is not None and len(ltf_df) >= 3 else None
            fakeout = False
            strong_rejection = False
            wick_stop = None
            if last is not None:
                last_open = float(last["open"])
                last_close = float(last["close"])
                last_high = float(last["high"])
                last_low = float(last["low"])
                candle_range = max(last_high - last_low, 1e-10)
                if direction == "long":
                    fakeout = last_low < r_low and last_close > r_low
                    rejection_ratio = (min(last_open, last_close) - last_low) / candle_range
                    strong_rejection = (
                        last_low <= (r_low + atr * 0.05)
                        and last_close >= (r_low + atr * 0.08)
                        and rejection_ratio >= 0.35
                    )
                    wick_stop = last_low
                else:
                    fakeout = last_high > r_top and last_close < r_top
                    rejection_ratio = (last_high - max(last_open, last_close)) / candle_range
                    strong_rejection = (
                        last_high >= (r_top - atr * 0.05)
                        and last_close <= (r_top - atr * 0.08)
                        and rejection_ratio >= 0.35
                    )
                    wick_stop = last_high

            local_confluence = [
                z for z in zones
                if z is not rz
                and z.direction == dir_int
                and z.zone_type in ("ob", "fvg", "sr")
                and self._zones_overlap(rz, z)
            ]

            confirm = self._get_ltf_confirmation(ltf_df, dir_int) if ltf_df is not None else None
            pdf_touch_entry = False
            if confirm is None and strong_rejection and local_confluence:
                confirm = "rejection"
                pdf_touch_entry = True
            if confirm is None and not fakeout:
                continue  # need fakeout, reversal, or confluence-backed rejection

            # PDF-style bounce entry: exact range boundary.
            entry = r_low if direction == "long" else r_top
            boundary_pad = max(atr * 0.15, (rz.top - rz.bottom) * 0.10)
            if direction == "long":
                sl = min(wick_stop, r_low - boundary_pad) if wick_stop is not None else (r_low - boundary_pad)
            else:
                sl = max(wick_stop, r_top + boundary_pad) if wick_stop is not None else (r_top + boundary_pad)

            risk = abs(entry - sl)
            if risk <= 0 or risk / entry > 0.03:
                continue

            # PDF-style bounce targets stay inside the range:
            # first scale at midpoint, runner toward the opposite boundary.
            tp1 = midpoint
            tp2 = r_top if direction == "long" else r_low
            tp1_rr = abs(tp1 - entry) / risk
            tp2_rr = abs(tp2 - entry) / risk
            rr = round(0.5 * tp1_rr + 0.5 * tp2_rr, 2)

            conf_type = "fakeout" if fakeout else (confirm or "zone_touch")

            matches.append(ConceptMatch(
                concept_name="range_bounce",
                direction=direction,
                primary_zone=rz,
                confirmation_type=conf_type,
                entry_price=entry,
                stop_loss=sl,
                take_profit=[tp1, tp2],
                risk_reward=rr,
                base_score=CONCEPT_SCORES["range_bounce"],
                trigger_reason=(
                    f"Range Bounce @ {entry:.2f} "
                    f"({'fakeout' if fakeout else ('rejection' if pdf_touch_entry else 'bounce')}) "
                    f"({rz.timeframe})"
                ),
                metadata={
                    "counter_trend": counter_trend,
                    "pdf_touch_entry": pdf_touch_entry,
                    "wick_stop": wick_stop is not None,
                    "range_midpoint_tp": midpoint,
                    "range_boundary_tp": tp2,
                    "confluence_types": [z.zone_type for z in local_confluence],
                },
            ))
        return matches
    def _match_tt3(
        self, zones: list[Zone], df_dict: dict, ctx: dict,
        price: float, atr: float,
    ) -> list[ConceptMatch]:
        """TT3 (Three Tap): Alfa Crypto likidite konsepti.

        Tap1 → Tap2 (sweep tap1 liq) → Tap3 (no sweep tap2) → ENTRY
        SL = tap2 extreme (2. hareketin tepe/dibi)
        TP = DOL targets
        """
        matches = []
        tt3_zones = [z for z in zones if z.zone_type == "tt3"]
        ltf_df = df_dict.get(ctx["ltf"])
        mtf_df = df_dict.get(ctx["mtf"])

        for tz in tt3_zones:
            if not self._price_in_zone(price, tz, atr, 0.5):
                continue

            direction = "long" if tz.direction == 1 else "short"
            dir_int = tz.direction
            entry = tz.midpoint

            # Need LTF confirmation (reversal candle or structure break)
            confirm = self._get_ltf_confirmation(ltf_df, dir_int) if ltf_df is not None else None
            if confirm is None:
                continue

            # SL = tap2 extreme (Alfa Crypto: "2. hareketin tepe ya da dibi")
            src = tz.source_data
            tap2_extreme = src.get("tap2_extreme", 0)

            if direction == "long":
                sl = tap2_extreme if tap2_extreme > 0 else tz.bottom - atr * 0.3
                risk = entry - sl
            else:
                sl = tap2_extreme if tap2_extreme > 0 else tz.top + atr * 0.3
                risk = sl - entry

            if risk <= 0 or risk / entry > 0.08:
                continue

            # TP from DOL targets
            tps = BaseStrategy.find_dol_targets(dir_int, entry, risk, ltf_df, mtf_df, atr)
            if not tps:
                continue

            tp1_rr = abs(tps[0] - entry) / risk
            tp2_rr = abs(tps[-1] - entry) / risk
            rr = round(0.5 * tp1_rr + 0.5 * tp2_rr, 2)

            tap_count = src.get("tap_count", 3)
            side = src.get("side", "taps")

            matches.append(ConceptMatch(
                concept_name="tt3",
                direction=direction,
                primary_zone=tz,
                confirmation_type=confirm,
                entry_price=entry,
                stop_loss=sl,
                take_profit=tps,
                risk_reward=rr,
                base_score=CONCEPT_SCORES["tt3"],
                trigger_reason=f"TT3 ({tap_count} taps, {side}) @ {entry:.2f} ({tz.timeframe})",
            ))
        return matches

    def _match_failure_swing(
        self, zones: list[Zone], df_dict: dict, ctx: dict,
        price: float, atr: float,
    ) -> list[ConceptMatch]:
        """Failure Swing: OB (primary) or MB (alternative) entry.

        OB = failure swing noktası (HL/LH) → ana entry
        MB = failed leg mumları → trend güçlüyse fiyat OB'ye ulaşamaz, MB'den döner
        """
        matches = []
        fs_zones = [z for z in zones if z.zone_type == "failure_swing"]
        ltf_df = df_dict.get(ctx["ltf"])
        mtf_df = df_dict.get(ctx["mtf"])

        for fz in fs_zones:
            src = fz.source_data
            direction = "long" if fz.direction == 1 else "short"
            dir_int = fz.direction

            # Determine which zone price is in: OB or MB
            ob_top = fz.top
            ob_bottom = fz.bottom
            mb_top = src.get("mb_top", 0)
            mb_bottom = src.get("mb_bottom", 0)

            in_ob = ob_bottom - atr * 0.3 <= price <= ob_top + atr * 0.3
            in_mb = mb_top > 0 and mb_bottom > 0 and mb_bottom - atr * 0.3 <= price <= mb_top + atr * 0.3

            if not in_ob and not in_mb:
                continue

            # Must be a true retest: price moved away then returned
            retest_df = df_dict.get(fz.timeframe)
            if retest_df is None:
                retest_df = ltf_df
            if not self._has_impulse_and_retest(retest_df, fz, atr, min_away_mult=0.8):
                continue

            # Entry at whichever zone price is in
            if in_ob:
                entry = (ob_top + ob_bottom) / 2
                entry_zone = "OB"
            else:
                entry = (mb_top + mb_bottom) / 2
                entry_zone = "MB"

            confirm = self._get_ltf_confirmation(ltf_df, dir_int) if ltf_df is not None else None

            # SL: below/above failure swing point (OB extreme)
            fs_level = src.get("fs_level", 0)
            if direction == "long":
                sl = (fs_level - atr * 0.3) if fs_level > 0 else ob_bottom - atr * 0.5
            else:
                sl = (fs_level + atr * 0.3) if fs_level > 0 else ob_top + atr * 0.5

            risk = abs(entry - sl)
            if risk <= 0 or risk / entry > 0.04:
                continue
            # Min SL distance: reject if too tight (noise)
            if risk / entry < 0.003:
                continue

            # Require real LTF confirmation (no zone_touch)
            if confirm is None or confirm == "zone_touch":
                continue

            # TP: DOL targets
            tps = BaseStrategy.find_dol_targets(dir_int, entry, risk, ltf_df, mtf_df, atr)
            if not tps:
                if direction == "long":
                    tps = [entry + risk * 2.5, entry + risk * 4.0]
                else:
                    tps = [entry - risk * 2.5, entry - risk * 4.0]

            tp1_rr = abs(tps[0] - entry) / risk if tps else 0
            tp2_rr = abs(tps[-1] - entry) / risk if tps else 0
            rr = round(0.5 * tp1_rr + 0.5 * tp2_rr, 2)

            msb_type = src.get("msb_type", "msb")

            matches.append(ConceptMatch(
                concept_name="failure_swing",
                direction=direction,
                primary_zone=fz,
                confirmation_type=confirm,
                entry_price=entry,
                stop_loss=sl,
                take_profit=tps,
                risk_reward=rr,
                base_score=CONCEPT_SCORES["failure_swing"],
                trigger_reason=f"Failure Swing {entry_zone} ({msb_type}) @ {entry:.2f} ({fz.timeframe})",
            ))
        return matches

    def _match_po3_amd(
        self, zones: list[Zone], df_dict: dict, ctx: dict,
        price: float, atr: float,
    ) -> list[ConceptMatch]:
        """PO3 (AMD) wrapper — delegates to existing Po3Crypto / Po3Forex strategy."""
        matches = []
        market_type = self.config.get("market_type", "crypto")

        try:
            if market_type == "forex":
                from strategies.po3_forex import Po3Forex
                strat = Po3Forex()
            else:
                from strategies.po3_crypto import Po3Crypto
                strat = Po3Crypto()

            strat_cfg = strat.get_config()
            strat_cfg.update(self.config)
            analysis = strat.analyze(df_dict, strat_cfg)
            if analysis is None or not analysis.get("setup_valid"):
                return matches

            entry_setup = strat.get_entry(df_dict, analysis)
            if entry_setup is None:
                return matches

            direction = entry_setup.direction  # "long" / "short"
            dir_int = 1 if direction == "long" else -1

            # Build a pseudo-zone from the consolidation box / Asian range
            box_high = analysis.get("box_high") or analysis.get("asian_high", 0)
            box_low = analysis.get("box_low") or analysis.get("asian_low", 0)
            if box_high <= 0 or box_low <= 0:
                return matches

            # ── Per-zone cooldown: prevent duplicate signals from same box ──
            ltf_df = df_dict.get(ctx.get("ltf", ""))
            current_bar_idx = len(ltf_df) if ltf_df is not None else 0
            box_key = f"{box_high:.0f}_{box_low:.0f}_{direction}"
            last_bar = self._po3_cooldown.get(box_key, -9999)
            if current_bar_idx - last_bar < self._PO3_COOLDOWN_BARS:
                return matches  # too recent, skip duplicate
            # NOTE: cooldown written AFTER validation passes (before matches.append)

            pseudo_zone = Zone(
                zone_type="po3_box",
                direction=dir_int,
                top=box_high,
                bottom=box_low,
                strength=1.0,
                age=0,
                timeframe=ctx.get("mtf", ""),
                source_data=analysis,
            )

            # Use entry/SL/TP from the strategy — recalculate with DOL targets
            risk = abs(entry_setup.entry_price - entry_setup.stop_loss)
            if risk <= 0:
                return matches

            # Replace strategy TPs with DOL targets to prevent absurd RR values
            from strategies.base_strategy import BaseStrategy
            _tp_tf_step = {"4h": "1h", "1h": "15m", "15m": "5m", "30m": "15m"}
            tp_sub_tf = _tp_tf_step.get(ctx.get("ltf", ""), "5m")
            sub_ltf_df = df_dict.get(tp_sub_tf)
            dol_targets = BaseStrategy.find_dol_targets(
                direction=dir_int, entry_price=entry_setup.entry_price,
                risk=risk,
                ltf_df=ltf_df if ltf_df is not None else df_dict.get(ctx.get("ltf", "")),
                mtf_df=df_dict.get(ctx.get("mtf")),
                atr=atr, min_rr=2.0, sub_ltf_df=sub_ltf_df,
            )
            if len(dol_targets) < 1:
                return matches
            tps = dol_targets[:2] if len(dol_targets) >= 2 else dol_targets
            tp1_rr = abs(tps[0] - entry_setup.entry_price) / risk
            tp2_rr = abs(tps[-1] - entry_setup.entry_price) / risk
            rr = round(0.5 * tp1_rr + 0.5 * tp2_rr, 2)

            manip = analysis.get("manipulation", {})
            confirm = analysis.get("distribution_confirm", "zone_touch")
            side = manip.get("side", "unknown")

            # Commit cooldown only after all validation passed
            self._po3_cooldown[box_key] = current_bar_idx

            matches.append(ConceptMatch(
                concept_name="po3_amd",
                direction=direction,
                primary_zone=pseudo_zone,
                confirmation_type=confirm,
                entry_price=entry_setup.entry_price,
                stop_loss=entry_setup.stop_loss,
                take_profit=tps,
                risk_reward=rr,
                base_score=CONCEPT_SCORES["po3_amd"],
                trigger_reason=f"PO3 AMD: {side} sweep → {confirm} ({ctx.get('mtf', '')})",
                metadata={"po3_analysis": analysis},
            ))
        except Exception as e:
            logger.debug("PO3 AMD matcher failed: %s", e)

        return matches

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

        # ── Trend alignment — HARD FILTERS + bonuses ──
        htf_trend = ctx.get("htf_trend", 0)
        mtf_trend = ctx.get("mtf_trend", 0)
        ltf_trend = ctx.get("ltf_trend", 0)

        # ── Counter-HTF trend handling: graduated penalty system ──
        # Reversal concepts get penalty (they ARE counter-trend by nature).
        # Continuation concepts require MTF+LTF+PD gating (2/3 must pass).
        # OTE is always hard-rejected counter-trend.
        if htf_trend == -dir_int:
            _REVERSAL_PENALTIES = {
                "liq_sweep_reversal": -6,
                "dragon_fruit": -6,
                "qml_pattern": -6,
                "breaker_retest": -8,
                "failure_swing": -8,
                "range_bounce": -8,
                "tt3": -8,
                "po3_amd": -5,
            }
            concept = match.concept_name
            if concept in _REVERSAL_PENALTIES:
                penalty = _REVERSAL_PENALTIES[concept]
                score += penalty
                breakdown["counter_trend_penalty"] = penalty
            elif concept == "ote_retest":
                # OTE = pure continuation pullback, never valid counter-trend
                match.total_score = 0
                match.metadata["score_breakdown"] = {"rejected": "htf_trend_conflict"}
                return
            else:
                # ob_retest, ftr_retest — continuation concepts
                # Need 2 of 3 gating conditions to pass as counter-trend reversal
                pd_val = ctx.get("premium_discount", 0)
                mtf_aligned = (mtf_trend == dir_int)
                ltf_confirmed = match.confirmation_type in ("engulfing", "pinbar", "ltf_bos", "rejection")
                pd_correct = (dir_int == 1 and pd_val == 1) or (dir_int == -1 and pd_val == -1)
                gates_passed = sum([mtf_aligned, ltf_confirmed, pd_correct])
                if gates_passed < 2:
                    match.total_score = 0
                    match.metadata["score_breakdown"] = {"rejected": "htf_trend_conflict"}
                    return
                # Passed gating — apply penalty based on how many gates passed
                penalty = -5 if gates_passed == 3 else -8
                score += penalty
                breakdown["counter_trend_penalty"] = penalty

        if htf_trend == dir_int:
            score += 4
            breakdown["htf_trend"] = 4

        if mtf_trend == dir_int:
            score += 3
            breakdown["mtf_trend"] = 3

        if ltf_trend == dir_int:
            score += 2
            breakdown["ltf_trend"] = 2

        # ── Bias alignment metric (0-4) ──
        # Counts how many of [HTF, MTF, LTF, BTC] align with trade direction
        bias_alignment = sum(1 for t in (htf_trend, mtf_trend, ltf_trend) if t == dir_int)
        btc_trend = ctx.get("btc_trend", 0)
        if market_type == "crypto" and btc_trend == dir_int:
            bias_alignment += 1
        match.metadata["bias_alignment"] = bias_alignment

        # ── Ranging (trendless) penalty ──
        if htf_trend == 0 and mtf_trend == 0 and ltf_trend == 0:
            score -= 8
            breakdown["ranging_penalty"] = -8
        elif htf_trend == 0 and mtf_trend == 0:
            score -= 6
            breakdown["ranging_penalty"] = -6
        elif htf_trend == 0:
            score -= 3
            breakdown["ranging_penalty"] = -3

        # ── Range-bound penalty for non-range concepts ──
        if ctx.get("is_ranging") and match.concept_name not in ("range_bounce", "po3_amd"):
            score -= 5
            breakdown["range_bound_penalty"] = -5

        # ── BTC correlation — HARD FILTER for crypto altcoins only ──
        pair = ctx.get("pair", "")
        if market_type == "crypto" and btc_trend != 0 and btc_trend == -dir_int:
            if pair != "BTC/USDT":
                match.total_score = 0
                match.metadata["score_breakdown"] = {"rejected": "btc_trend_conflict"}
                return
            # BTC/USDT itself: soft penalty only
            score -= 10
            breakdown["btc_conflict"] = -10

        # ── Confluence: other zones at same level ──
        conf_count = 0
        for z in all_zones:
            if z is match.primary_zone:
                continue
            if z in match.confluence_zones:
                continue
            # Skip opposing-direction zones (they are resistance, not confluence)
            if z.direction not in (0, match.primary_zone.direction):
                continue
            if self._zones_overlap(match.primary_zone, z):
                conf_count += 1
                match.confluence_zones.append(z)
        if conf_count > 0 and "zone_confluence" not in skip:
            bonus = min(conf_count * 3, 6)
            score += bonus
            breakdown["zone_confluence"] = bonus

        # ── Recent liquidity sweep bonus ──
        ltf_key = ctx.get("ltf", "")
        ltf_df = df_dict.get(ltf_key) if df_dict else None
        if ltf_df is not None and "recent_sweep" not in skip:
            sweep = self._recent_sweep(ltf_df, lookback=10)
            if sweep is not None:
                # Sweep in trade direction's favor (swept opposite side)
                if (dir_int == 1 and sweep["direction"] == -1) or \
                   (dir_int == -1 and sweep["direction"] == 1):
                    score += 4
                    breakdown["recent_sweep"] = 4

        # ── Displacement bonus ──
        if ltf_df is not None:
            from core.candle_patterns import has_displacement
            if has_displacement(ltf_df, dir_int, lookback=5):
                score += 3
                breakdown["displacement"] = 3

        # ── Premium / Discount (swing range based, not RSI) ──
        # Hard reject: longs in premium, shorts in discount for reversal concepts
        pd_val = ctx.get("premium_discount", 0)
        _reversal_concepts = {"range_bounce", "po3_amd"}
        if match.concept_name in _reversal_concepts:
            if match.direction == "long" and pd_val == -1:
                # Long in premium — penalty, not hard reject (range bounce at
                # premium range low is valid)
                score -= 5
                breakdown["premium_discount_penalty"] = -5
            elif match.direction == "short" and pd_val == 1:
                # Short in discount — penalty, not hard reject
                score -= 5
                breakdown["premium_discount_penalty"] = -5

        if match.direction == "long" and pd_val == 1:
            score += 2
            breakdown["premium_discount"] = 2
        elif match.direction == "short" and pd_val == -1:
            score += 2
            breakdown["premium_discount"] = 2

        # ── Zone quality score bonus ──
        zs = match.primary_zone.zone_score
        if zs >= 7:
            score += 3
            breakdown["zone_quality"] = 3
        elif zs >= 5:
            score += 2
            breakdown["zone_quality"] = 2

        # ── OB volume strength bonus/penalty ──
        z = match.primary_zone
        if z.zone_type == "ob" and hasattr(z, "strength") and z.strength is not None:
            if z.strength >= 0.7:
                score += 2
                breakdown["ob_volume_strong"] = 2
            elif z.strength < 0.3:
                score -= 2
                breakdown["ob_volume_weak"] = -2

        # ── HTF zone weight bonus ──
        tf_bonus = self._TF_WEIGHT.get(match.primary_zone.timeframe, 0)
        if tf_bonus >= 2:
            score += 2
            breakdown["htf_zone"] = 2

        # ── OTE entry refinement (Fibonacci 62-79% of zone) ──
        if "ote_entry" not in skip:
            z = match.primary_zone
            zone_range = z.top - z.bottom
            if zone_range > 0 and match.entry_price > 0:
                if z.direction == 1:  # demand zone
                    ote_bot = z.bottom + zone_range * 0.214
                    ote_top = z.bottom + zone_range * 0.382
                else:  # supply zone
                    ote_bot = z.top - zone_range * 0.382
                    ote_top = z.top - zone_range * 0.214
                if ote_bot <= match.entry_price <= ote_top:
                    score += 2
                    breakdown["ote_entry"] = 2

        # ── Apply bonus cap (dynamic, based on bias alignment) ──
        _BIAS_CAP = {4: 20, 3: 18, 2: 15, 1: 12, 0: 10}
        max_bonus = _BIAS_CAP.get(bias_alignment, 10)
        total_bonus = score - match.base_score
        if total_bonus > max_bonus:
            score = match.base_score + max_bonus
            breakdown["bonus_capped"] = max_bonus

        # ── Confirmation type gating + bonus/penalty ──
        if match.confirmation_type in ("engulfing", "pinbar", "ltf_bos", "rejection"):
            # LTF BOS/MSB is the strongest entry confirmation per PDF
            if match.confirmation_type == "ltf_bos":
                score += 3
                breakdown["ltf_bos_confirm"] = 3
        elif match.confirmation_type == "inside_bar":
            score -= 2
            breakdown["weak_confirm"] = -2
        elif match.confirmation_type == "zone_touch":
            # Concepts with built-in structural checks (MSB + impulse-retest)
            # get a lower threshold since their matcher already validates structure
            structural_concepts = {"dragon_fruit", "liq_sweep_reversal", "ob_retest", "ftr_retest"}
            if match.concept_name in structural_concepts:
                zt_threshold = match.base_score + 2
                zt_penalty = 3
            else:
                zt_threshold = match.base_score + 5
                zt_penalty = 5
            if score < zt_threshold:
                match.total_score = 0
                match.metadata["score_breakdown"] = {"rejected": "zone_touch_weak"}
                return
            score -= zt_penalty
            breakdown["no_confirm"] = -zt_penalty

        # ── Zone age penalty ──
        age = match.primary_zone.age
        if age > 50:
            penalty = min((age - 50) // 50 * 3, 9)
            score -= penalty
            if penalty > 0:
                breakdown["zone_age"] = -penalty

        # ── Clamp and assign ──
        match.total_score = max(0, min(100, score))
        match.confluence_bonus = match.total_score - match.base_score
        match.metadata["score_breakdown"] = breakdown


