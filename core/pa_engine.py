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
  5. OTE Entry      (Fibonacci Golden Zone)
  6. Breaker Retest
  7. FTR Retest     (with FTB tracking)
  8. Range Trade    (consolidation breakout/bounce)
  9. PO3 (AMD) wrapper
  10. FVG Continuation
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
    zone_type: str        # "ob", "breaker", "fvg", "ftr", "qml", "sr", "eq_level"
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
class PAEngineResult:
    matches: list[ConceptMatch] = field(default_factory=list)
    best_match: Optional[ConceptMatch] = None
    market_context: dict = field(default_factory=dict)


# ── Concept base scores ─────────────────────────────────────────────

CONCEPT_SCORES = {
    "dragon_fruit":       80,
    "liq_sweep_reversal": 78,
    "ote_entry":          76,
    "ob_retest":          75,
    "qml_pattern":        75,
    "breaker_retest":     73,
    "ftr_retest":         72,
    "range_trade":        71,
    "po3_amd":            70,
    "fvg_continuation":   68,
}


# ═════════════════════════════════════════════════════════════════════
#  PA Engine
# ═════════════════════════════════════════════════════════════════════


class PAEngine:
    """Pure Price Action rule engine — replaces AI decision making."""

    def __init__(self, config: dict, risk_config: dict | None = None):
        self.config = config
        self.risk_config = risk_config or {}
        self.min_rr = self.risk_config.get(
            "min_rr", self.risk_config.get("min_risk_reward", 2.0)
        )
        self.min_score = config.get("pa_engine_min_score", 75)

    # ── Public API ───────────────────────────────────────────────────

    def scan(
        self,
        df_dict: dict[str, pd.DataFrame],
        pair: str,
        market_type: str = "crypto",
        btc_df: pd.DataFrame | None = None,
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
        matchers = [
            self._match_dragon_fruit,
            self._match_ob_retest,
            self._match_liq_sweep_reversal,
            self._match_qml_pattern,
            self._match_ote_entry,
            self._match_breaker_retest,
            self._match_ftr_retest,
            self._match_range_trade,
            self._match_fvg_continuation,
            self._match_po3_amd,
        ]
        for fn in matchers:
            try:
                results = fn(zones, df_dict, context, current_price, atr)
                matches.extend(results)
            except Exception as e:
                logger.debug("Concept matcher %s failed for %s: %s", fn.__name__, pair, e)

        # Score all matches
        for m in matches:
            self._score_match(m, context, zones, current_price, atr, market_type, df_dict)

        # Filter
        valid = [
            m for m in matches
            if m.risk_reward >= self.min_rr and m.total_score >= self.min_score
        ]
        valid.sort(key=lambda m: -m.total_score)

        return PAEngineResult(
            matches=valid,
            best_match=valid[0] if valid else None,
            market_context=context,
        )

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
        else:
            score += 1.5  # default mid-range for breaker/ftr/qml/sr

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
        from core.ote_detector import detect_ote_zones
        from core.range_detector import get_active_ranges

        zones: list[Zone] = []

        for tf_key in [htf, mtf, ltf]:
            df = df_dict.get(tf_key)
            if df is None or len(df) < 20:
                continue

            # Use all available candles for each TF
            n = len(df)

            # Order Blocks
            try:
                for ob in get_active_obs(df, lookback=n)[:8]:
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
                        strength=1.0,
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

            # QML — zone at LEFT SHOULDER level (entry on pullback)
            try:
                for q in get_active_qml(df, lookback=n)[:4]:
                    ls = q.get("left_shoulder", q["level"])
                    head = q["head"]
                    margin = abs(ls - head) * 0.05
                    zones.append(Zone(
                        zone_type="qml",
                        direction=q["direction"],
                        top=ls + margin,
                        bottom=ls - margin,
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

            # OTE Zones (Fibonacci Golden Zone)
            try:
                for ote in detect_ote_zones(df, lookback=n)[:4]:
                    zones.append(Zone(
                        zone_type="ote",
                        direction=ote["direction"],
                        top=ote["golden_top"],
                        bottom=ote["golden_bottom"],
                        strength=1.0,
                        age=ote.get("age", 0),
                        timeframe=tf_key,
                        source_data=ote,
                    ))
            except Exception:
                pass

            # Range Zones
            try:
                for rng in get_active_ranges(df)[:3]:
                    # Range as a zone — direction is 0 (neutral, determined by price position)
                    zones.append(Zone(
                        zone_type="range",
                        direction=0,
                        top=rng["range_top"],
                        bottom=rng["range_low"],
                        strength=rng.get("score", 5.0),
                        age=0,
                        timeframe=tf_key,
                        source_data=rng,
                    ))
            except Exception:
                pass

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
    ) -> tuple[float, list[float], float] | None:
        """Calculate SL/TP from structural zone. Returns (sl, [tp1,tp2], rr) or None."""
        dir_int = 1 if direction == "long" else -1
        ref_sl = zone.bottom if direction == "long" else zone.top

        ltf_df = df_dict.get(ltf_key)
        mtf_df = df_dict.get(mtf_key)
        if ltf_df is None or mtf_df is None:
            return None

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
        if risk <= 0:
            return None
        rr = abs(tp2 - entry) / risk
        return (sl, [tp1, tp2], rr)

    # ── Helper: price near zone ──────────────────────────────────────

    @staticmethod
    def _price_in_zone(price: float, zone: Zone, atr: float, buffer_mult: float = 0.3) -> bool:
        """Check if price is within or very close to a zone."""
        buf = atr * buffer_mult
        return (zone.bottom - buf) <= price <= (zone.top + buf)

    # ── Helper: zones overlap ────────────────────────────────────────

    @staticmethod
    def _zones_overlap(a: Zone, b: Zone) -> bool:
        return a.bottom <= b.top and a.top >= b.bottom

    # ── Helper: LTF confirmation ─────────────────────────────────────

    @staticmethod
    def _get_ltf_confirmation(ltf_df: pd.DataFrame, direction: int) -> str | None:
        """Check LTF for reversal candle or structure break."""
        from core.candle_patterns import get_reversal_confirmation

        # 1) Reversal candle
        conf = get_reversal_confirmation(ltf_df, direction, lookback=3)
        if conf:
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

    # ── Recent sweep check ───────────────────────────────────────────

    @staticmethod
    def _recent_sweep(ltf_df: pd.DataFrame, lookback: int = 10) -> dict | None:
        """Find most recent liquidity sweep in last N bars."""
        if "sweep" not in ltf_df.columns:
            return None
        recent = ltf_df.iloc[-lookback:]
        for i in range(len(recent) - 1, -1, -1):
            s = int(recent["sweep"].iloc[i])
            if s != 0:
                return {
                    "direction": s,
                    "level": float(recent["sweep_price"].iloc[i]) if "sweep_price" in recent.columns else 0,
                    "bars_ago": len(recent) - 1 - i,
                }
        return None

    # ═════════════════════════════════════════════════════════════════
    #  CONCEPT MATCHERS
    # ═════════════════════════════════════════════════════════════════

    def _match_dragon_fruit(
        self, zones: list[Zone], df_dict: dict, ctx: dict,
        price: float, atr: float,
    ) -> list[ConceptMatch]:
        """Dragon Fruit: OB + FVG overlap — highest reliability."""
        matches = []
        obs = [z for z in zones if z.zone_type == "ob"]
        fvgs = [z for z in zones if z.zone_type == "fvg"]
        ltf_df = df_dict.get(ctx["ltf"])

        for ob in obs:
            for fvg in fvgs:
                if ob.direction != fvg.direction:
                    continue
                if not self._zones_overlap(ob, fvg):
                    continue

                # Overlap zone
                overlap_top = min(ob.top, fvg.top)
                overlap_bot = max(ob.bottom, fvg.bottom)
                if overlap_top <= overlap_bot:
                    continue

                direction = "long" if ob.direction == 1 else "short"
                entry = (overlap_top + overlap_bot) / 2

                if not self._price_in_zone(price, Zone("", ob.direction, overlap_top, overlap_bot, 0, 0, ""), atr, 0.5):
                    continue

                confirm = self._get_ltf_confirmation(ltf_df, ob.direction) if ltf_df is not None else None

                result = self._calc_sl_tp(direction, entry, ob, df_dict, ctx["ltf"], ctx["mtf"], atr)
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
                    trigger_reason=f"Dragon Fruit: OB+FVG overlap @ {entry:.2f} ({ob.timeframe})",
                ))
        return matches

    def _match_ob_retest(
        self, zones: list[Zone], df_dict: dict, ctx: dict,
        price: float, atr: float,
    ) -> list[ConceptMatch]:
        """OB Retest: price at active OB zone with LTF confirmation."""
        matches = []
        obs = [z for z in zones if z.zone_type == "ob"]
        ltf_df = df_dict.get(ctx["ltf"])

        for ob in obs:
            if not self._price_in_zone(price, ob, atr, 0.3):
                continue

            direction = "long" if ob.direction == 1 else "short"
            entry = ob.midpoint

            confirm = self._get_ltf_confirmation(ltf_df, ob.direction) if ltf_df is not None else None

            result = self._calc_sl_tp(direction, entry, ob, df_dict, ctx["ltf"], ctx["mtf"], atr)
            if result is None:
                continue
            sl, tps, rr = result

            matches.append(ConceptMatch(
                concept_name="ob_retest",
                direction=direction,
                primary_zone=ob,
                confirmation_type=confirm or "zone_touch",
                entry_price=entry,
                stop_loss=sl,
                take_profit=tps,
                risk_reward=rr,
                base_score=CONCEPT_SCORES["ob_retest"],
                trigger_reason=f"OB Retest @ {entry:.2f} ({ob.timeframe})",
            ))
        return matches

    def _match_liq_sweep_reversal(
        self, zones: list[Zone], df_dict: dict, ctx: dict,
        price: float, atr: float,
    ) -> list[ConceptMatch]:
        """Liq Sweep + Reversal: sweep detected, then reversal candle."""
        matches = []
        ltf_df = df_dict.get(ctx["ltf"])
        if ltf_df is None:
            return matches

        sweep = self._recent_sweep(ltf_df, lookback=10)
        if sweep is None:
            return matches

        # Sweep of lows → bullish setup, sweep of highs → bearish
        if sweep["direction"] == -1:
            trade_dir = "long"
            dir_int = 1
        else:
            trade_dir = "short"
            dir_int = -1

        confirm = self._get_ltf_confirmation(ltf_df, dir_int)
        if confirm is None:
            return matches  # need confirmation after sweep

        sweep_level = sweep["level"] if sweep["level"] > 0 else price
        entry = price  # enter at confirmation candle close

        # Build a pseudo-zone for SL calc
        zone_margin = atr * 0.3
        if trade_dir == "long":
            pseudo_zone = Zone("sweep", 1, sweep_level + zone_margin, sweep_level - zone_margin, 1.0, 0, ctx["ltf"])
        else:
            pseudo_zone = Zone("sweep", -1, sweep_level + zone_margin, sweep_level - zone_margin, 1.0, 0, ctx["ltf"])

        result = self._calc_sl_tp(trade_dir, entry, pseudo_zone, df_dict, ctx["ltf"], ctx["mtf"], atr)
        if result is None:
            return matches
        sl, tps, rr = result

        matches.append(ConceptMatch(
            concept_name="liq_sweep_reversal",
            direction=trade_dir,
            primary_zone=pseudo_zone,
            confirmation_type=confirm,
            entry_price=entry,
            stop_loss=sl,
            take_profit=tps,
            risk_reward=rr,
            base_score=CONCEPT_SCORES["liq_sweep_reversal"],
            trigger_reason=f"Liq Sweep @ {sweep_level:.2f} + {confirm} reversal",
        ))
        return matches

    def _match_qml_pattern(
        self, zones: list[Zone], df_dict: dict, ctx: dict,
        price: float, atr: float,
    ) -> list[ConceptMatch]:
        """QML Pattern: entry at LEFT SHOULDER level after MSB confirmation.

        Correct QML flow:
        Bearish: H(left shoulder) → HH(head) → LL(MSB break) → price returns to H → SHORT
        Bullish: L(left shoulder) → LL(head) → HH(MSB break) → price returns to L → LONG

        Entry is at LEFT SHOULDER level, NOT at the right shoulder pivot.
        MSB must be confirmed (price went past MSB after pattern detection).
        """
        matches = []
        qmls = [z for z in zones if z.zone_type == "qml"]
        ltf_df = df_dict.get(ctx["ltf"])
        pair = ctx.get("pair", "?")

        for qml in qmls:
            # Zone is now built around left shoulder — check price is there
            if not self._price_in_zone(price, qml, atr, 0.3):
                continue

            direction = "long" if qml.direction == 1 else "short"
            left_shoulder = qml.source_data.get("left_shoulder", qml.midpoint)
            entry = left_shoulder
            msb = qml.source_data.get("msb", 0)
            head = qml.source_data.get("head", 0)

            if head <= 0 or msb <= 0:
                continue

            # --- MSB Confirmation: price must have gone PAST MSB after detection ---
            # This confirms the structure break was real, not a fake-out
            primary_df = df_dict.get(qml.timeframe)
            if primary_df is not None:
                detect_idx = qml.source_data.get("index", 0)
                msb_confirmed = False
                if direction == "long":
                    # Bullish: at least one candle high must have reached MSB
                    for j in range(detect_idx + 1, len(primary_df)):
                        if primary_df["high"].iloc[j] >= msb * 0.998:
                            msb_confirmed = True
                            break
                else:
                    # Bearish: at least one candle low must have reached MSB
                    for j in range(detect_idx + 1, len(primary_df)):
                        if primary_df["low"].iloc[j] <= msb * 1.002:
                            msb_confirmed = True
                            break
                if not msb_confirmed:
                    logger.debug("[QML] %s skip: MSB %.5f not confirmed after detection", pair, msb)
                    continue

            # Pattern must have some age — don't enter at initial formation
            if qml.age < 3:
                logger.debug("[QML] %s skip: pattern too fresh (age=%d)", pair, qml.age)
                continue

            confirm = self._get_ltf_confirmation(ltf_df, qml.direction) if ltf_df is not None else None

            # SL at head level: Bullish → below LL, Bearish → above HH
            if direction == "long":
                sl = head - atr * 0.5
            else:
                sl = head + atr * 0.5

            risk = abs(entry - sl)
            if risk <= 0 or risk / entry > 0.08:
                continue

            # TP1 = MSB level
            tp1 = msb

            # TP2 = DOL target beyond MSB
            dir_int = 1 if direction == "long" else -1
            all_targets = BaseStrategy.find_dol_targets(
                direction=dir_int,
                entry_price=entry,
                risk=risk,
                ltf_df=df_dict.get(ctx["ltf"]),
                mtf_df=df_dict.get(ctx["mtf"]),
                atr=atr,
                min_rr=1.5,
            )
            if direction == "long":
                beyond = [t for t in all_targets if t > tp1]
            else:
                beyond = [t for t in all_targets if t < tp1]
            tp2 = beyond[0] if beyond else (entry + risk * 3 if direction == "long" else entry - risk * 3)

            tps = [tp1, tp2]
            rr = abs(tps[-1] - entry) / risk if risk > 0 else 0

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
                trigger_reason=f"QML @ left_shoulder={entry:.4f} head={head:.4f} msb={msb:.4f} ({qml.timeframe})",
            ))
        return matches

    def _match_ote_entry(
        self, zones: list[Zone], df_dict: dict, ctx: dict,
        price: float, atr: float,
    ) -> list[ConceptMatch]:
        """OTE Entry: price in Fibonacci Golden Zone (0.618–0.786) with confluence.

        Golden Zone is the highest-probability pullback entry area.
        If OB/FVG/FTR confluence exists → direct entry.
        Otherwise → requires LTF reversal candle or BOS confirmation.

        SL: beyond fib_786 + ATR buffer
        TP: Sihirli Fibo extensions (-0.236, -0.618, -1.0)
        """
        matches = []
        otes = [z for z in zones if z.zone_type == "ote"]
        ltf_df = df_dict.get(ctx["ltf"])

        for ote in otes:
            if not self._price_in_zone(price, ote, atr, 0.2):
                continue

            direction = "long" if ote.direction == 1 else "short"
            dir_int = ote.direction

            src = ote.source_data
            golden_top = src["golden_top"]
            golden_bottom = src["golden_bottom"]
            entry = (golden_top + golden_bottom) / 2  # midpoint of golden zone

            # Check for confluence with OB, FVG, or FTR zones
            confluence = []
            for z in zones:
                if z.zone_type in ("ob", "fvg", "ftr") and z.direction == dir_int:
                    if self._zones_overlap(ote, z):
                        confluence.append(z)

            has_confluence = len(confluence) > 0

            # Without confluence, require LTF confirmation
            if not has_confluence:
                confirm = self._get_ltf_confirmation(ltf_df, dir_int) if ltf_df is not None else None
                if confirm is None:
                    continue
            else:
                confirm = self._get_ltf_confirmation(ltf_df, dir_int) if ltf_df is not None else None

            # SL: beyond fib_786 + ATR buffer
            fib_786 = src["fib_786"]
            if direction == "long":
                sl = fib_786 - atr * 0.5
            else:
                sl = fib_786 + atr * 0.5

            risk = abs(entry - sl)
            if risk <= 0 or risk / entry > 0.08:
                continue

            # TP: Sihirli Fibo extensions
            tp1 = src["ext_236"]
            tp2 = src["ext_618"]

            tps = [tp1, tp2]
            rr = abs(tps[-1] - entry) / risk if risk > 0 else 0

            matches.append(ConceptMatch(
                concept_name="ote_entry",
                direction=direction,
                primary_zone=ote,
                confluence_zones=confluence,
                confirmation_type=confirm or "zone_touch",
                entry_price=entry,
                stop_loss=sl,
                take_profit=tps,
                risk_reward=rr,
                base_score=CONCEPT_SCORES["ote_entry"],
                trigger_reason=f"OTE Golden Zone @ {entry:.4f} ({ote.timeframe})"
                               + (f" +{len(confluence)} confluence" if confluence else ""),
                metadata={"has_confluence": has_confluence},
            ))
        return matches

    def _match_breaker_retest(
        self, zones: list[Zone], df_dict: dict, ctx: dict,
        price: float, atr: float,
    ) -> list[ConceptMatch]:
        """Breaker Block Retest: price at breaker zone with confirmation."""
        matches = []
        breakers = [z for z in zones if z.zone_type == "breaker"]
        ltf_df = df_dict.get(ctx["ltf"])

        for bb in breakers:
            if not self._price_in_zone(price, bb, atr, 0.3):
                continue

            direction = "long" if bb.direction == 1 else "short"
            entry = bb.midpoint

            confirm = self._get_ltf_confirmation(ltf_df, bb.direction) if ltf_df is not None else None

            result = self._calc_sl_tp(direction, entry, bb, df_dict, ctx["ltf"], ctx["mtf"], atr)
            if result is None:
                continue
            sl, tps, rr = result

            matches.append(ConceptMatch(
                concept_name="breaker_retest",
                direction=direction,
                primary_zone=bb,
                confirmation_type=confirm or "zone_touch",
                entry_price=entry,
                stop_loss=sl,
                take_profit=tps,
                risk_reward=rr,
                base_score=CONCEPT_SCORES["breaker_retest"],
                trigger_reason=f"Breaker Retest @ {entry:.2f} ({bb.timeframe})",
            ))
        return matches

    def _match_ftr_retest(
        self, zones: list[Zone], df_dict: dict, ctx: dict,
        price: float, atr: float,
    ) -> list[ConceptMatch]:
        """FTR Zone Retest with FTB (First Time Back) tracking.

        Two entry methods:
          1. FTB not happened yet + price in zone → "aggressive" entry
          2. FTB happened within last 5 bars → "ftb" entry (preferred, +3 bonus)

        SL: wick_extreme ± ATR * 0.3 (candle wick, not zone boundary)
        LTF confirmation required for both methods.
        """
        matches = []
        ftrs = [z for z in zones if z.zone_type == "ftr"]
        ltf_df = df_dict.get(ctx["ltf"])
        n = len(df_dict.get(ctx["ltf"], pd.DataFrame()))

        for ftr in ftrs:
            if not self._price_in_zone(price, ftr, atr, 0.3):
                continue

            direction = "long" if ftr.direction == 1 else "short"
            entry = ftr.midpoint

            confirm = self._get_ltf_confirmation(ltf_df, ftr.direction) if ltf_df is not None else None
            if confirm is None:
                continue  # LTF confirmation required

            # Determine entry method
            ftb_touched = ftr.source_data.get("ftb_touched", False)
            ftb_bar = ftr.source_data.get("ftb_bar")
            wick_extreme = ftr.source_data.get("wick_extreme", ftr.bottom if direction == "long" else ftr.top)

            entry_method = "aggressive"
            if ftb_touched and ftb_bar is not None and n > 0:
                bars_since_ftb = n - 1 - ftb_bar
                if bars_since_ftb <= 5:
                    entry_method = "ftb"

            # SL: wick extreme ± ATR buffer (more precise than zone boundary)
            if direction == "long":
                sl = wick_extreme - atr * 0.3
            else:
                sl = wick_extreme + atr * 0.3

            risk = abs(entry - sl)
            if risk <= 0 or risk / entry > 0.08:
                continue

            # Use structural TP
            result = self._calc_sl_tp(direction, entry, ftr, df_dict, ctx["ltf"], ctx["mtf"], atr)
            if result is None:
                continue
            _, tps, rr = result
            # Recalc RR with wick-based SL
            rr = abs(tps[-1] - entry) / risk if risk > 0 else 0

            matches.append(ConceptMatch(
                concept_name="ftr_retest",
                direction=direction,
                primary_zone=ftr,
                confirmation_type=confirm,
                entry_price=entry,
                stop_loss=sl,
                take_profit=tps,
                risk_reward=rr,
                base_score=CONCEPT_SCORES["ftr_retest"],
                trigger_reason=f"FTR Retest ({entry_method}) @ {entry:.2f} ({ftr.timeframe})",
                metadata={"entry_method": entry_method},
            ))
        return matches

    def _match_range_trade(
        self, zones: list[Zone], df_dict: dict, ctx: dict,
        price: float, atr: float,
    ) -> list[ConceptMatch]:
        """Range Trade: 5 entry methods based on price position within a range.

        A: Range bottom bounce → LONG to midpoint/top
        B: Fakeout below range + reclaim → LONG (strongest)
        C: Midpoint reaction → direction of approach
        D: Range top rejection → SHORT to midpoint/bottom
        E: Fib extension reversal → back into range

        All entries require reversal candle confirmation.
        """
        matches = []
        range_zones = [z for z in zones if z.zone_type == "range"]
        ltf_df = df_dict.get(ctx["ltf"])

        for rz in range_zones:
            src = rz.source_data
            range_top = src["range_top"]
            range_low = src["range_low"]
            midpoint = src["midpoint"]
            rng = range_top - range_low
            if rng <= 0:
                continue

            tolerance = atr * 0.3
            method = None
            direction = None
            entry = price
            sl = 0.0
            tp1 = 0.0
            tp2 = 0.0

            # Method A: Range bottom bounce
            if abs(price - range_low) <= tolerance and price >= range_low - tolerance:
                if not src.get("broken") or src.get("broken_dir") != -1:
                    method = "A"
                    direction = "long"
                    sl = range_low - atr * 0.5
                    tp1 = midpoint
                    tp2 = range_top

            # Method D: Range top rejection
            elif abs(price - range_top) <= tolerance and price <= range_top + tolerance:
                if not src.get("broken") or src.get("broken_dir") != 1:
                    method = "D"
                    direction = "short"
                    sl = range_top + atr * 0.5
                    tp1 = midpoint
                    tp2 = range_low

            # Method C: Midpoint reaction
            elif abs(price - midpoint) <= tolerance:
                # Determine direction from recent price movement
                if ltf_df is not None and len(ltf_df) >= 3:
                    recent_close = float(ltf_df["close"].iloc[-3])
                    if recent_close < midpoint:
                        # Approaching from below → likely rejection down
                        method = "C"
                        direction = "short"
                        sl = midpoint + atr * 0.5
                        tp1 = range_low
                        tp2 = range_low
                    elif recent_close > midpoint:
                        # Approaching from above → likely rejection up
                        method = "C"
                        direction = "long"
                        sl = midpoint - atr * 0.5
                        tp1 = range_top
                        tp2 = range_top

            # Method B: Fakeout below range + reclaim (broken_dir == -1 but price back inside)
            elif src.get("broken") and src.get("broken_dir") == -1:
                if range_low - atr * 1.0 <= price <= range_low + tolerance:
                    method = "B"
                    direction = "long"
                    sl = price - atr * 0.7
                    tp1 = midpoint
                    tp2 = range_top

            # Method E: Fib extension reversal
            elif src.get("broken"):
                for ext_key, level_key in [
                    ("ext_1272_high", 1), ("ext_1414_high", 1), ("ext_1500_high", 1),
                    ("ext_1272_low", -1), ("ext_1414_low", -1), ("ext_1500_low", -1),
                ]:
                    ext_level = src.get(ext_key, 0)
                    if ext_level > 0 and abs(price - ext_level) <= atr * 0.5:
                        method = "E"
                        if level_key == 1:
                            # At high extension → SHORT back into range
                            direction = "short"
                            sl = ext_level + atr * 0.5
                            tp1 = range_top
                            tp2 = midpoint
                        else:
                            # At low extension → LONG back into range
                            direction = "long"
                            sl = ext_level - atr * 0.5
                            tp1 = range_low
                            tp2 = midpoint
                        break

            if method is None or direction is None:
                continue

            dir_int = 1 if direction == "long" else -1

            # Reversal candle confirmation required for all methods
            confirm = self._get_ltf_confirmation(ltf_df, dir_int) if ltf_df is not None else None
            if confirm is None:
                continue

            risk = abs(entry - sl)
            if risk <= 0 or risk / entry > 0.08:
                continue

            tps = [tp1, tp2]
            rr = abs(tps[-1] - entry) / risk if risk > 0 else 0

            matches.append(ConceptMatch(
                concept_name="range_trade",
                direction=direction,
                primary_zone=rz,
                confirmation_type=confirm,
                entry_price=entry,
                stop_loss=sl,
                take_profit=tps,
                risk_reward=rr,
                base_score=CONCEPT_SCORES["range_trade"],
                trigger_reason=f"Range {method}: {direction.upper()} @ {entry:.4f} ({rz.timeframe})",
                metadata={
                    "range_method": method,
                    "total_touches": src.get("top_touches", 0) + src.get("bottom_touches", 0),
                },
            ))
        return matches

    def _match_fvg_continuation(
        self, zones: list[Zone], df_dict: dict, ctx: dict,
        price: float, atr: float,
    ) -> list[ConceptMatch]:
        """FVG Continuation: price pulls back into FVG in trending market."""
        matches = []
        fvgs = [z for z in zones if z.zone_type == "fvg"]
        ltf_df = df_dict.get(ctx["ltf"])
        htf_trend = ctx.get("htf_trend", 0)
        mtf_trend = ctx.get("mtf_trend", 0)

        for fvg in fvgs:
            if not self._price_in_zone(price, fvg, atr, 0.2):
                continue

            # FVG direction must align with at least MTF trend
            if fvg.direction == 1 and mtf_trend < 0:
                continue
            if fvg.direction == -1 and mtf_trend > 0:
                continue

            direction = "long" if fvg.direction == 1 else "short"
            entry = fvg.midpoint

            confirm = self._get_ltf_confirmation(ltf_df, fvg.direction) if ltf_df is not None else None

            result = self._calc_sl_tp(direction, entry, fvg, df_dict, ctx["ltf"], ctx["mtf"], atr)
            if result is None:
                continue
            sl, tps, rr = result

            matches.append(ConceptMatch(
                concept_name="fvg_continuation",
                direction=direction,
                primary_zone=fvg,
                confirmation_type=confirm or "zone_touch",
                entry_price=entry,
                stop_loss=sl,
                take_profit=tps,
                risk_reward=rr,
                base_score=CONCEPT_SCORES["fvg_continuation"],
                trigger_reason=f"FVG Continuation @ {entry:.2f} ({fvg.timeframe})",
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

            # Use entry/SL/TP from the strategy directly
            risk = abs(entry_setup.entry_price - entry_setup.stop_loss)
            if risk <= 0:
                return matches
            rr = abs(entry_setup.take_profit[-1] - entry_setup.entry_price) / risk if entry_setup.take_profit else 0

            manip = analysis.get("manipulation", {})
            confirm = analysis.get("distribution_confirm", "zone_touch")
            side = manip.get("side", "unknown")

            matches.append(ConceptMatch(
                concept_name="po3_amd",
                direction=direction,
                primary_zone=pseudo_zone,
                confirmation_type=confirm,
                entry_price=entry_setup.entry_price,
                stop_loss=entry_setup.stop_loss,
                take_profit=entry_setup.take_profit,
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
        """Score a concept match with confluence bonuses and penalties."""
        score = match.base_score
        dir_int = 1 if match.direction == "long" else -1
        breakdown: dict = {"base": match.base_score}

        # ── Trend alignment — HARD FILTERS + bonuses ──
        htf_trend = ctx.get("htf_trend", 0)
        mtf_trend = ctx.get("mtf_trend", 0)
        ltf_trend = ctx.get("ltf_trend", 0)

        # HARD FILTER: HTF trend karşıtı → reject
        # İstisna: MTF aynı yönde VE LTF konfirmasyon varsa (counter-trend reversal)
        if htf_trend == -dir_int:
            mtf_aligned = (mtf_trend == dir_int)
            ltf_confirmed = match.confirmation_type in ("engulfing", "pinbar", "ltf_bos")
            if not (mtf_aligned and ltf_confirmed):
                match.total_score = 0
                match.metadata["score_breakdown"] = {"rejected": "htf_trend_conflict"}
                return

        if htf_trend == dir_int:
            score += 8
            breakdown["htf_trend"] = 8

        if mtf_trend == dir_int:
            score += 6
            breakdown["mtf_trend"] = 6

        if ltf_trend == dir_int:
            score += 4
            breakdown["ltf_trend"] = 4

        # ── BTC correlation — HARD FILTER for altcoins ──
        btc_trend = ctx.get("btc_trend", 0)
        pair = ctx.get("pair", "")
        if btc_trend != 0 and btc_trend == -dir_int:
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
            if self._zones_overlap(match.primary_zone, z):
                conf_count += 1
                match.confluence_zones.append(z)
        if conf_count > 0:
            bonus = min(conf_count * 5, 15)
            score += bonus
            breakdown["zone_confluence"] = bonus

        # ── Recent liquidity sweep bonus ──
        ltf_key = ctx.get("ltf", "")
        ltf_df = df_dict.get(ltf_key) if df_dict else None
        if ltf_df is not None:
            sweep = self._recent_sweep(ltf_df, lookback=10)
            if sweep is not None:
                # Sweep in trade direction's favor (swept opposite side)
                if (dir_int == 1 and sweep["direction"] == -1) or \
                   (dir_int == -1 and sweep["direction"] == 1):
                    score += 5
                    breakdown["recent_sweep"] = 5

        # ── Displacement bonus ──
        if ltf_df is not None:
            from core.candle_patterns import has_displacement
            if has_displacement(ltf_df, dir_int, lookback=5):
                score += 5
                breakdown["displacement"] = 5

        # ── Premium / Discount (swing range based, not RSI) ──
        pd_val = ctx.get("premium_discount", 0)
        if match.direction == "long" and pd_val == 1:
            score += 3
            breakdown["premium_discount"] = 3
        elif match.direction == "short" and pd_val == -1:
            score += 3
            breakdown["premium_discount"] = 3

        # ── Zone quality score bonus ──
        zs = match.primary_zone.zone_score
        if zs >= 7:
            score += 4
            breakdown["zone_quality"] = 4
        elif zs >= 5:
            score += 2
            breakdown["zone_quality"] = 2

        # ── HTF zone weight bonus ──
        tf_bonus = self._TF_WEIGHT.get(match.primary_zone.timeframe, 0)
        if tf_bonus >= 3:
            score += 5
            breakdown["htf_zone"] = 5
        elif tf_bonus >= 2:
            score += 2
            breakdown["htf_zone"] = 2

        # ── OTE entry refinement (Fibonacci 62-79% of zone) ──
        z = match.primary_zone
        zone_range = z.top - z.bottom
        if zone_range > 0 and match.entry_price > 0:
            if z.direction == 1:  # demand zone — OTE in lower portion (fib 62-79%)
                ote_top = z.bottom + zone_range * 0.38  # fib 62% retrace from top
                ote_bot = z.bottom + zone_range * 0.21  # fib 79% retrace from top
            else:  # supply zone — OTE in upper portion
                ote_bot = z.top - zone_range * 0.38
                ote_top = z.top - zone_range * 0.21
            if ote_bot <= match.entry_price <= ote_top:
                score += 2
                breakdown["ote_entry"] = 2

        # ── Confirmation type gating + bonus/penalty ──
        if match.confirmation_type in ("engulfing", "pinbar", "ltf_bos"):
            pass  # no penalty, good confirmation
        elif match.confirmation_type == "inside_bar":
            score -= 2
            breakdown["weak_confirm"] = -2
        elif match.confirmation_type == "zone_touch":
            # zone_touch without reversal candle — only allow if very strong score
            if score < 85:
                match.total_score = 0
                match.metadata["score_breakdown"] = {"rejected": "zone_touch_weak"}
                return
            score -= 5
            breakdown["no_confirm"] = -5

        # ── Zone age penalty ──
        age = match.primary_zone.age
        if age > 50:
            penalty = min((age - 50) // 50 * 3, 9)
            score -= penalty
            if penalty > 0:
                breakdown["zone_age"] = -penalty

        # ── Concept-specific bonuses ──
        if match.concept_name == "ote_entry":
            # OTE + S&D confluence → +4
            if match.metadata.get("has_confluence"):
                score += 4
                breakdown["ote_confluence"] = 4

        elif match.concept_name == "ftr_retest":
            # FTB method → +3
            if match.metadata.get("entry_method") == "ftb":
                score += 3
                breakdown["ftb_method"] = 3

        elif match.concept_name == "range_trade":
            # Fakeout method B → +4
            if match.metadata.get("range_method") == "B":
                score += 4
                breakdown["range_fakeout"] = 4
            # High touch count → +2
            if match.metadata.get("total_touches", 0) >= 6:
                score += 2
                breakdown["range_touches"] = 2

        # ── Clamp and assign ──
        match.total_score = max(0, min(100, score))
        match.confluence_bonus = match.total_score - match.base_score
        match.metadata["score_breakdown"] = breakdown
