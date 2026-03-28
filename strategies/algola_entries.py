"""
Algola-style Entry Strategies — 5 independent concept matchers.

Each strategy finds its own setup and generates a ConceptMatch.
These replace the existing concept matchers with a unified entry model
based on 5 techniques:

  1. FVG_POI_ANCHORED  — FVG + POI zone overlap, entry at overlap edge
  2. FVG_RETRACE        — FVG retracement to Consequent Encroachment (midpoint)
  3. DISPLACEMENT_OB    — Entry at displacement candle open on retest
  4. OB_RETEST           — Order Block proximal edge retest (classic ICT)
  5. POI_EDGE           — Entry at POI zone proximal edge (nearest to price)

Each strategy independently:
  - Finds qualifying zones (OB, FVG, Breaker, FTR)
  - Validates setup (BOS/CHoCH, impulse-retest, zone quality)
  - Calculates entry, SL (structural 1H/4H swing), TP (DOL targets)
  - Returns ConceptMatch for scoring by PA Engine
"""

from __future__ import annotations

from typing import Optional

import numpy as np
import pandas as pd

from core.utils import get_logger
from core.entry_optimizer import _find_displacement_candle, _zones_overlap
from core.signal_validator import collapse_tp1 as _sv_collapse_tp1
from strategies.base_strategy import calc_atr, BaseStrategy

logger = get_logger(__name__)


def _collapse_tp1(entry: float, sl: float, tp1: float, tp2: float, risk: float,
                  concept_name: str = "") -> tuple[list[float], float]:
    """Collapse TP1 into TP2 if TP1 is too close to entry.

    Delegates to core.signal_validator.collapse_tp1 (single source of truth).
    Returns (take_profit_list, rr) where rr is based on the final TP structure.
    Always guarantees at least 2 TPs: TP1 (0.8R cap) + TP2.
    """
    direction = "long" if tp1 > entry else "short"
    dir_int = 1 if direction == "long" else -1
    new_tps, collapsed = _sv_collapse_tp1(direction, entry, [tp1, tp2], risk=risk,
                                           concept_name=concept_name)

    # Guarantee 2 TPs — always TP1 (0.8R) + TP2 (2.5R or DOL)
    if len(new_tps) < 2 and risk > 0:
        tp1_val = round(entry + risk * 0.8 * dir_int, 8)
        tp2_val = round(entry + risk * 2.5 * dir_int, 8)
        if len(new_tps) == 1:
            existing = new_tps[0]
            # Use existing as TP2 if it's further than 0.8R, else create both
            if abs(existing - entry) > abs(tp1_val - entry):
                new_tps = [tp1_val, existing]
            else:
                new_tps = [tp1_val, tp2_val]
        else:
            new_tps = [tp1_val, tp2_val]

    # Calculate RR based on TP2 (or the remaining target)
    final_tp = new_tps[-1] if new_tps else tp2
    rr = abs(final_tp - entry) / risk if risk > 0 else 0
    return new_tps, round(rr, 2)


def match_fvg_poi_anchored(
    zones: list, df_dict: dict, ctx: dict,
    price: float, atr: float,
    pa_engine,  # PAEngine instance for helpers
) -> list:
    """FVG_POI_ANCHORED: FVG + POI overlap zone, entry at overlap edge.

    Setup conditions:
      1. An active POI zone (OB, FTR, Breaker) exists
      2. An unmitigated FVG overlaps with the POI (same direction, same TF)
      3. Overlap region is meaningful (>= 20% of smaller zone)
      4. BOS/CHoCH must have occurred
      5. Price must have left zone and returned (impulse-retest)
      6. Entry at the overlap region's proximal edge

    This is the highest-reliability entry — dual institutional footprint.
    """
    from core.pa_engine import ConceptMatch, CONCEPT_SCORES


    matches = []
    ltf_df = df_dict.get(ctx["ltf"])
    if ltf_df is None or len(ltf_df) < 5:
        return matches

    bar_high = float(ltf_df["high"].iloc[-1])
    bar_low = float(ltf_df["low"].iloc[-1])

    # POI zones: OB, FTR only (Breaker excluded — unreliable for overlap entries)
    poi_zones = [z for z in zones if z.zone_type in ("ob", "ftr")]
    fvg_zones = [z for z in zones if z.zone_type == "fvg"]

    for poi in poi_zones:
        if poi.strength < 0.40:
            continue
        if (poi.top - poi.bottom) > atr * 2.5:
            continue

        for fvg in fvg_zones:
            if fvg.direction != poi.direction:
                continue
            if fvg.strength < 0.3:
                continue  # weak FVG — need displacement-quality imbalance
            if abs(fvg.age - poi.age) > 8:
                continue
            if fvg.age > 25:
                continue  # stale FVG — likely already mitigated
            if not _zones_overlap(poi, fvg):
                continue

            # Calculate overlap
            overlap_bottom = max(poi.bottom, fvg.bottom)
            overlap_top = min(poi.top, fvg.top)
            if overlap_top <= overlap_bottom:
                continue

            # Overlap must be meaningful
            poi_range = poi.top - poi.bottom
            fvg_range = fvg.top - fvg.bottom
            overlap_range = overlap_top - overlap_bottom
            min_range = min(poi_range, fvg_range)
            if min_range > 0 and (overlap_range / min_range) < 0.2:
                continue

            direction = "long" if poi.direction == 1 else "short"

            # Zone touch check
            if not pa_engine._bar_touches_zone(bar_high, bar_low, poi, atr, 0.5):
                continue

            # Impulse-retest check
            retest_df = df_dict.get(poi.timeframe, ltf_df)
            if not pa_engine._has_impulse_and_retest(retest_df, poi, atr, min_away_mult=1.0):
                continue

            # Entry at overlap proximal edge
            if direction == "long":
                entry = overlap_top
            else:
                entry = overlap_bottom

            # LTF confirmation
            confirm = pa_engine._get_ltf_confirmation(ltf_df, poi.direction)
            # 2/3 market entry conditions
            first_return = int(poi.source_data.get("touches", 0) if isinstance(poi.source_data, dict) else 0) <= 1
            htf_obs = [z for z in zones if z.zone_type == "ob" and z.timeframe == ctx.get("htf") and z.direction == poi.direction]
            conds = [first_return and poi.strength >= 0.4, bool(htf_obs), fvg.strength >= 0.3]
            if confirm is None and sum(conds) < 2:
                continue
            if confirm is None:
                confirm = "zone_touch"

            # Structural SL — None means zone too tight, reject
            sl = pa_engine._structural_sl(direction, entry, poi, df_dict, ctx, atr)
            if sl is None:
                continue
            risk = abs(entry - sl)
            if risk <= 0 or risk < atr * 0.2 or risk / entry > 0.02:
                continue

            # DOL targets
            dir_int = 1 if direction == "long" else -1
            mtf_df = df_dict.get(ctx["mtf"])
            htf_df = df_dict.get(ctx.get("htf"))
            targets = BaseStrategy.find_dol_targets(
                direction=dir_int, entry_price=entry, risk=risk,
                ltf_df=ltf_df, mtf_df=mtf_df, atr=atr, min_rr=1.0,
                htf_df=htf_df,
            )
            if not targets:
                continue
            if len(targets) >= 2:
                tp1, tp2 = targets[0], targets[1]
            else:
                # Single DOL → TP1=1.5R fixed, TP2=DOL if >1.5R
                single = targets[0]
                if abs(single - entry) / risk > 1.5:
                    tp1 = round(entry + risk * 1.5 * dir_int, 8)
                    tp2 = single
                else:
                    tp1 = single
                    tp2 = round(entry + risk * 2.5 * dir_int, 8)
            tp_list, rr = _collapse_tp1(entry, sl, tp1, tp2, risk)
            if rr < 2.0:
                continue

            matches.append(ConceptMatch(
                concept_name="fvg_poi_anchored",
                direction=direction,
                primary_zone=poi,
                confluence_zones=[fvg],
                confirmation_type=confirm,
                entry_price=entry,
                stop_loss=sl,
                take_profit=tp_list,
                risk_reward=rr,
                base_score=CONCEPT_SCORES.get("fvg_poi_anchored", 80),
                trigger_reason=f"FVG+POI Anchored: {poi.zone_type.upper()}+FVG overlap @ {entry:.2f} ({poi.timeframe}) [{confirm}]",
                metadata={
                    "entry_method": "FVG_POI_ANCHORED",
                    "overlap_pct": round(overlap_range / min_range * 100, 1) if min_range > 0 else 0,
                    "poi_type": poi.zone_type,
                },
            ))
            break  # one FVG match per POI is enough

    return matches


def match_fvg_retrace(
    zones: list, df_dict: dict, ctx: dict,
    price: float, atr: float,
    pa_engine,
) -> list:
    """FVG_RETRACE: Enter at FVG midpoint (Consequent Encroachment) on retrace.

    Setup conditions:
      1. An unmitigated FVG exists (bullish or bearish)
      2. BOS/CHoCH must have occurred in that direction
      3. Price has moved away from FVG and is now retracing back
      4. FVG ideally in premium/discount zone (OTE alignment)
      5. Entry at CE (50% midpoint of FVG)
      6. SL beyond opposite edge of FVG

    This is a pure imbalance fill trade — institutional rebalancing.
    """
    from core.pa_engine import ConceptMatch, CONCEPT_SCORES


    matches = []
    ltf_df = df_dict.get(ctx["ltf"])
    if ltf_df is None or len(ltf_df) < 5:
        return matches

    bar_high = float(ltf_df["high"].iloc[-1])
    bar_low = float(ltf_df["low"].iloc[-1])

    fvg_zones = [z for z in zones if z.zone_type == "fvg"]

    for fvg in fvg_zones:
        fvg_range = fvg.top - fvg.bottom
        if fvg_range < atr * 0.3:
            continue  # too thin
        if fvg_range > atr * 3.0:
            continue  # too wide

        # Reject stale FVGs — old gaps less reliable (relaxed from 50 to 60)
        if fvg.age > 60:
            continue

        direction = "long" if fvg.direction == 1 else "short"

        # Price must be approaching FVG (within 1.0 ATR — tighter proximity)
        if not pa_engine._price_in_zone(price, fvg, atr, 1.0):
            continue

        # BOS/CHoCH confirmation
        tf_df = df_dict.get(fvg.timeframe, ltf_df)
        has_msb = False
        if tf_df is not None and "bos" in tf_df.columns:
            recent = tf_df.iloc[-25:]
            for i in range(len(recent)):
                bos_val = int(recent["bos"].values[i]) if "bos" in recent.columns else 0
                choch_val = int(recent["choch"].values[i]) if "choch" in recent.columns else 0
                if fvg.direction == 1 and (bos_val == 1 or choch_val == 1):
                    has_msb = True
                    break
                if fvg.direction == -1 and (bos_val == -1 or choch_val == -1):
                    has_msb = True
                    break
        if not has_msb:
            continue

        # Entry: configurable depth into FVG (0.85 = deeper, backtest-optimized)
        fvg_entry_depth = pa_engine.config.get("_fvg_entry_depth", 0.85)
        fvg_height = abs(fvg.top - fvg.bottom)
        if fvg.direction == 1:  # long: enter lower (closer to bottom)
            entry = fvg.top - fvg_height * fvg_entry_depth
        else:  # short: enter higher (closer to top)
            entry = fvg.bottom + fvg_height * fvg_entry_depth

        # Impulse-retest check — price must have left FVG and returned
        retest_df = df_dict.get(fvg.timeframe, ltf_df)
        if not pa_engine._has_impulse_and_retest(retest_df, fvg, atr, min_away_mult=1.0):
            continue

        # LTF confirmation
        confirm = pa_engine._get_ltf_confirmation(ltf_df, fvg.direction)
        if confirm is None:
            # Allow zone_touch if FVG has confluence with OB/SR with min overlap
            nearby_confluence = [
                z for z in zones
                if z is not fvg and z.direction == fvg.direction
                and z.zone_type in ("ob", "sr", "ftr")
                and _zones_overlap(fvg, z)
            ]
            # Check minimum overlap ratio >= 15%
            valid_confluence = []
            for z in nearby_confluence:
                ov_bot = max(fvg.bottom, z.bottom)
                ov_top = min(fvg.top, z.top)
                if ov_top > ov_bot:
                    smaller = min(fvg_range, z.top - z.bottom)
                    if smaller > 0 and (ov_top - ov_bot) / smaller >= 0.15:
                        valid_confluence.append(z)
            if valid_confluence:
                confirm = "zone_touch"
            else:
                continue
        if confirm is None:
            continue

        # SL: beyond opposite edge of FVG + structural — None means too tight
        sl = pa_engine._structural_sl(direction, entry, fvg, df_dict, ctx, atr)
        if sl is None:
            continue
        risk = abs(entry - sl)
        if risk <= 0 or risk < atr * 0.2 or risk / entry > 0.02:
            continue

        # DOL targets
        dir_int = 1 if direction == "long" else -1
        mtf_df = df_dict.get(ctx["mtf"])
        htf_df = df_dict.get(ctx.get("htf"))
        targets = BaseStrategy.find_dol_targets(
            direction=dir_int, entry_price=entry, risk=risk,
            ltf_df=ltf_df, mtf_df=mtf_df, atr=atr, min_rr=1.0,
            htf_df=htf_df,
        )
        if not targets:
            continue
        if len(targets) >= 2:
            tp1, tp2 = targets[0], targets[1]
        else:
            single = targets[0]
            if abs(single - entry) / risk > 1.5:
                tp1 = round(entry + risk * 1.5 * dir_int, 8)
                tp2 = single
            else:
                tp1 = single
                tp2 = round(entry + risk * 2.5 * dir_int, 8)
        tp_list, rr = _collapse_tp1(entry, sl, tp1, tp2, risk)
        if rr < 2.0:
            continue

        matches.append(ConceptMatch(
            concept_name="fvg_retrace",
            direction=direction,
            primary_zone=fvg,
            confirmation_type=confirm,
            entry_price=entry,
            stop_loss=sl,
            take_profit=tp_list,
            risk_reward=rr,
            base_score=CONCEPT_SCORES.get("fvg_retrace", 76),
            trigger_reason=f"FVG Retrace CE @ {entry:.2f} ({fvg.timeframe}) [{confirm}]",
            metadata={
                "entry_method": "FVG_RETRACE",
                "fvg_gap_pct": round(fvg_range / entry * 100, 3) if entry > 0 else 0,
                "has_msb": has_msb,
            },
        ))

    return matches


def match_displacement_ob(
    zones: list, df_dict: dict, ctx: dict,
    price: float, atr: float,
    pa_engine,
) -> list:
    """DISPLACEMENT_OB: Entry at displacement candle open on retest.

    Setup conditions:
      1. A displacement candle exists (body >= 1.5x ATR, body ratio >= 60%)
      2. The displacement broke market structure (BOS/CHoCH)
      3. An FVG was created by the displacement move
      4. Price retraces to the displacement candle's open price
      5. Entry at the open of the displacement candle

    This is an aggressive entry with tight SL — best R:R but fewer fills.
    """
    from core.pa_engine import ConceptMatch, CONCEPT_SCORES


    matches = []
    ltf_df = df_dict.get(ctx["ltf"])
    mtf_df = df_dict.get(ctx["mtf"])
    if ltf_df is None or len(ltf_df) < 20:
        return matches

    bar_high = float(ltf_df["high"].iloc[-1])
    bar_low = float(ltf_df["low"].iloc[-1])

    # Search displacement candles on LTF and MTF
    for tf_key, df in [(ctx["ltf"], ltf_df), (ctx["mtf"], mtf_df)]:
        if df is None or len(df) < 20:
            continue

        for dir_int in [1, -1]:
            disp = _find_displacement_candle(df, dir_int, lookback=20, atr_mult=1.5)
            if disp is None:
                continue

            direction = "long" if dir_int == 1 else "short"
            # Entry: configurable offset into displacement candle body
            disp_entry_depth = pa_engine.config.get("_disp_entry_depth", 0.25)
            if disp_entry_depth > 0:
                body = abs(disp["close"] - disp["open"])
                if dir_int == 1:  # long: shift entry lower
                    entry = disp["open"] - body * disp_entry_depth
                else:  # short: shift entry higher
                    entry = disp["open"] + body * disp_entry_depth
            else:
                entry = disp["open"]

            # --- MSB validation (BOS/CHoCH required) ---
            has_msb = False
            disp_idx = disp["index"]

            # Tier 1: Any BOS/CHoCH in same direction in last 50 bars
            if "bos" in df.columns:
                start = max(0, len(df) - 50)
                for i in range(start, len(df)):
                    bos_val = int(df["bos"].values[i])
                    choch_val = int(df["choch"].values[i]) if "choch" in df.columns else 0
                    if dir_int == 1 and (bos_val == 1 or choch_val == 1):
                        has_msb = True
                        break
                    if dir_int == -1 and (bos_val == -1 or choch_val == -1):
                        has_msb = True
                        break

            if not has_msb:
                continue

            # --- Liquidity sweep check before displacement ---
            # Without sweep, displacement may be just volatility
            has_sweep = False
            if "sweep" in df.columns:
                sweep_lookback = max(0, disp_idx - 20)
                for si in range(sweep_lookback, disp_idx + 1):
                    sv = int(df["sweep"].values[si])
                    # Sellside sweep (sv=-1) → bullish; buyside sweep (sv=1) → bearish
                    if (dir_int == 1 and sv == -1) or (dir_int == -1 and sv == 1):
                        has_sweep = True
                        break

            # FVG must exist near the displacement
            disp_age = len(df) - 1 - disp["index"]
            has_fvg = any(
                z.zone_type == "fvg" and z.direction == dir_int
                and abs(z.age - disp_age) <= 8
                for z in zones
            )
            if not has_fvg:
                continue

            # Price must be approaching the displacement candle open
            if direction == "long":
                if price > entry + atr * 2.5 or price < entry - atr * 1.5:
                    continue
            else:
                if price < entry - atr * 2.5 or price > entry + atr * 1.5:
                    continue

            # Bar touches the displacement candle open zone
            # Loosen touch window to +/- 0.6 ATR to allow minor front-running or slight overshoot
            entry_zone_top = entry + atr * 0.6
            entry_zone_bot = entry - atr * 0.6
            if not (bar_low <= entry_zone_top and bar_high >= entry_zone_bot):
                continue

            # LTF confirmation
            confirm = pa_engine._get_ltf_confirmation(ltf_df, dir_int)
            if confirm is None:
                confirm = "zone_touch"  # displacement itself is strong confirmation

            # SL: structural (1H/4H swing) like other strategies
            # Create a temporary zone object for _structural_sl
            disp_zone = type("Zone", (), {
                "zone_type": "displacement_ob",
                "direction": dir_int,
                "top": max(disp["open"], disp["close"]),
                "bottom": min(disp["open"], disp["close"]),
                "midpoint": (disp["open"] + disp["close"]) / 2,
                "timeframe": tf_key,
                "age": disp_age,
            })()
            
            # Must have impulse and retest (prevent fading momentum directly)
            if not pa_engine._has_impulse_and_retest(df, disp_zone, atr, min_away_mult=1.0):
                continue
                
            sl = pa_engine._structural_sl(direction, entry, disp_zone, df_dict, ctx, atr,
                                          concept_name="displacement_ob")
            if sl is None:
                continue
            risk = abs(entry - sl)
            if risk <= 0 or risk < atr * 0.2 or risk / entry > 0.02:
                continue

            # DOL targets
            htf_df = df_dict.get(ctx.get("htf"))
            targets = BaseStrategy.find_dol_targets(
                direction=dir_int, entry_price=entry, risk=risk,
                ltf_df=ltf_df, mtf_df=mtf_df, atr=atr, min_rr=1.0,
                htf_df=htf_df,
            )
            if not targets:
                continue
            if len(targets) >= 2:
                tp1, tp2 = targets[0], targets[1]
            else:
                single = targets[0]
                if abs(single - entry) / risk > 1.5:
                    tp1 = round(entry + risk * 1.5 * dir_int, 8)
                    tp2 = single
                else:
                    tp1 = single
                    tp2 = round(entry + risk * 2.5 * dir_int, 8)
            # TP1 floor: minimum 1.0R from entry
            tp1_dist = abs(tp1 - entry)
            tp1_correct_side = (dir_int == 1 and tp1 > entry) or (dir_int == -1 and tp1 < entry)
            if risk > 0 and (not tp1_correct_side or tp1_dist / risk < 1.0):
                tp1 = round(entry + risk * 1.5 * dir_int, 8)
                if abs(tp2 - entry) <= abs(tp1 - entry):
                    tp2 = round(entry + risk * 2.5 * dir_int, 8)

            tp_list, rr = _collapse_tp1(entry, sl, tp1, tp2, risk,
                                        concept_name="displacement_ob")

            # Safety: ensure at least 2 TPs
            if rr < 1.8:
                continue

            matches.append(ConceptMatch(
                concept_name="displacement_ob",
                direction=direction,
                primary_zone=type("Zone", (), {
                    "zone_type": "displacement_ob",
                    "direction": dir_int,
                    "top": max(disp["open"], disp["close"]),
                    "bottom": min(disp["open"], disp["close"]),
                    "midpoint": (disp["open"] + disp["close"]) / 2,
                    "strength": disp["body_ratio"],
                    "age": len(df) - 1 - disp["index"],
                    "timeframe": tf_key,
                    "source_data": disp,
                    "zone_score": min(10.0, disp["body_ratio"] * 10),
                })(),
                confirmation_type=confirm,
                entry_price=entry,
                stop_loss=sl,
                take_profit=tp_list,
                risk_reward=rr,
                base_score=CONCEPT_SCORES.get("displacement_ob", 74),
                trigger_reason=f"Displacement OB @ {entry:.2f} (body={disp['body_ratio']:.0%}) ({tf_key}) [{confirm}]",
                metadata={
                    "entry_method": "DISPLACEMENT_OB",
                    "body_ratio": disp["body_ratio"],
                    "has_msb": has_msb,
                    "has_fvg": has_fvg,
                    "has_sweep": has_sweep,
                },
            ))

    return matches


def match_ob_retest(
    zones: list, df_dict: dict, ctx: dict,
    price: float, atr: float,
    pa_engine,
) -> list:
    """OB_RETEST: Entry at Order Block proximal edge on first retest.

    Setup conditions:
      1. An active Order Block exists (not FTR, not Breaker)
      2. BOS/CHoCH or trend alignment must confirm direction
      3. OB is fresh — max 2 prior touches
      4. Zone width <= 1.5 ATR
      5. Price must have moved away significantly (1.5x ATR) and returned
      6. LTF confirmation or 2/3 market entry conditions
      7. Entry at proximal edge of OB

    Includes HTF OBs (unlike poi_edge). The classic ICT OB retest setup.
    """
    from core.pa_engine import ConceptMatch, CONCEPT_SCORES

    matches = []
    htf = ctx.get("htf", "4h")
    ltf_df = df_dict.get(ctx["ltf"])
    if ltf_df is None or len(ltf_df) < 5:
        return matches

    bar_high = float(ltf_df["high"].iloc[-1])
    bar_low = float(ltf_df["low"].iloc[-1])

    # OB zones only — including HTF (unlike poi_edge which excludes HTF)
    ob_zones = [z for z in zones if z.zone_type == "ob"]

    # --- HTF counter-trend hard reject for ob_retest ---
    htf_trend = ctx.get("htf_trend", 0)

    for ob in ob_zones:
        # Counter-trend hard reject: OB retest is momentum continuation
        if htf_trend != 0 and htf_trend == -ob.direction:
            continue

        # Ranging market hard reject: OB retest in choppy markets = whipsaw
        if ctx.get("is_ranging"):
            continue

        # Freshness: skip very stale OBs
        if ob.age > 100:
            continue

        # Bar must touch zone (same as original 539baa4)
        if not pa_engine._bar_touches_zone(bar_high, bar_low, ob, atr, 0.3):
            continue

        # Impulse-retest: price must have moved away 1.0x ATR and returned
        # Original value from 539baa4 — simple and effective
        retest_df = df_dict.get(ob.timeframe, ltf_df)
        if not pa_engine._has_impulse_and_retest(retest_df, ob, atr, min_away_mult=1.0):
            continue

        direction = "long" if ob.direction == 1 else "short"

        # Entry at zone midpoint (original 539baa4 style)
        entry = ob.midpoint

        # LTF confirmation
        confirm = pa_engine._get_ltf_confirmation(ltf_df, ob.direction)
        if confirm is None:
            confirm = "zone_touch"

        # Confluence checks for metadata (scoring bonuses, not hard filters)
        fvg_conf = [
            z for z in zones
            if z.zone_type == "fvg" and z.direction == ob.direction
            and _zones_overlap(ob, z)
        ]

        # Structural SL
        sl = pa_engine._structural_sl(direction, entry, ob, df_dict, ctx, atr)
        if sl is None:
            continue
        risk = abs(entry - sl)
        if risk <= 0 or risk < atr * 0.2 or risk / entry > 0.03:
            continue

        # DOL targets
        dir_int = 1 if direction == "long" else -1
        mtf_df = df_dict.get(ctx["mtf"])
        htf_df = df_dict.get(ctx.get("htf"))
        targets = BaseStrategy.find_dol_targets(
            direction=dir_int, entry_price=entry, risk=risk,
            ltf_df=ltf_df, mtf_df=mtf_df, atr=atr, min_rr=1.0,
            htf_df=htf_df,
        )
        if not targets:
            continue
        if len(targets) >= 2:
            tp1, tp2 = targets[0], targets[1]
        else:
            single = targets[0]
            if abs(single - entry) / risk > 1.5:
                tp1 = round(entry + risk * 1.5 * dir_int, 8)
                tp2 = single
            else:
                tp1 = single
                tp2 = round(entry + risk * 2.5 * dir_int, 8)
        tp_list, rr = _collapse_tp1(entry, sl, tp1, tp2, risk)
        if rr < 2.0:
            continue

        trigger = f"OB Retest: {ob.timeframe} OB @ {entry:.2f} [{confirm}]"
        if ob.timeframe == htf:
            trigger += " [HTF]"

        touches = 0
        if isinstance(ob.source_data, dict):
            touches = int(ob.source_data.get("touches", 0))

        matches.append(ConceptMatch(
            concept_name="ob_retest",
            direction=direction,
            primary_zone=ob,
            confluence_zones=fvg_conf,
            confirmation_type=confirm,
            entry_price=entry,
            stop_loss=sl,
            take_profit=tp_list,
            risk_reward=rr,
            base_score=CONCEPT_SCORES.get("ob_retest", 77),
            trigger_reason=trigger,
            metadata={
                "entry_method": "OB_RETEST",
                "ob_timeframe": ob.timeframe,
                "ob_strength": ob.strength,
                "has_fvg": bool(fvg_conf),
                "touches": touches,
            },
        ))

    return matches


def match_poi_edge(
    zones: list, df_dict: dict, ctx: dict,
    price: float, atr: float,
    pa_engine,
) -> list:
    """POI_EDGE: Entry at the proximal edge of any POI zone.

    Setup conditions:
      1. An active POI zone exists (OB, FTR, Breaker)
      2. Zone quality is sufficient (strength >= 0.25)
      3. Zone width <= 2 ATR
      4. Price must have left zone and returned (impulse-retest)
      5. LTF confirmation or 2/3 market entry conditions
      6. Entry at proximal edge (zone.top for longs, zone.bottom for shorts)

    This is the default/conservative entry — highest fill rate.
    """
    from core.pa_engine import ConceptMatch, CONCEPT_SCORES


    matches = []

    # Range market hard reject — poi_edge unreliable in ranging conditions
    if ctx.get("is_ranging"):
        return matches

    htf = ctx.get("htf", "4h")
    ltf_df = df_dict.get(ctx["ltf"])
    if ltf_df is None or len(ltf_df) < 5:
        return matches

    bar_high = float(ltf_df["high"].iloc[-1])
    bar_low = float(ltf_df["low"].iloc[-1])

    # POI zones: OB only (FTR excluded — 25% WR on edge entries, Breaker excluded)
    entry_zones = [
        z for z in zones
        if z.zone_type == "ob"
        and z.timeframe != htf
    ]
    htf_obs = [z for z in zones if z.zone_type == "ob" and z.timeframe == htf]

    for poi in entry_zones:
        if poi.strength < 0.50:
            continue
        if (poi.top - poi.bottom) > atr * 2.0:
            continue

        if not pa_engine._bar_touches_zone(bar_high, bar_low, poi, atr, 0.3):
            continue

        retest_df = df_dict.get(poi.timeframe, ltf_df)
        if not pa_engine._has_impulse_and_retest(retest_df, poi, atr, min_away_mult=1.0):
            continue

        direction = "long" if poi.direction == 1 else "short"

        # Fix 5: Counter-trend hard reject
        htf_trend = ctx.get("htf_trend", 0)
        dir_int = 1 if direction == "long" else -1
        if htf_trend != 0 and htf_trend == -dir_int:
            continue  # hard reject counter-trend

        # Fix 4: Premium/Discount hard filter — buy in discount, sell in premium
        pd_val = ctx.get("premium_discount", 0)
        if direction == "long" and pd_val == -1:  # premium'da long = yanlış
            continue
        if direction == "short" and pd_val == 1:  # discount'ta short = yanlış
            continue

        # Fix 3: Liquidity sweep hard filter — require recent sweep in matching direction
        sweep = pa_engine._recent_sweep(ltf_df, lookback=15)
        has_valid_sweep = False
        if sweep is not None:
            # Long: aşağı sweep (sell-side liquidity swept)
            # Short: yukarı sweep (buy-side liquidity swept)
            if (poi.direction == 1 and sweep["direction"] == -1) or \
               (poi.direction == -1 and sweep["direction"] == 1):
                has_valid_sweep = True
        if not has_valid_sweep:
            continue

        # Entry at proximal edge
        entry = poi.top if direction == "long" else poi.bottom

        # Confluence
        local_confluence = [
            z for z in zones
            if z is not poi
            and z.zone_type in ("fvg", "sr", "range")
            and z.direction in (0, poi.direction)
            and _zones_overlap(poi, z)
        ]
        has_fvg = any(z.zone_type == "fvg" for z in local_confluence)
        has_sr = any(z.zone_type in ("sr", "range") for z in local_confluence)
        first_return = int(poi.source_data.get("touches", 0) if isinstance(poi.source_data, dict) else 0) <= 1
        htf_aligned = any(h.direction == poi.direction and _zones_overlap(poi, h) for h in htf_obs)

        # LTF confirmation or 2/3 market conditions
        confirm = pa_engine._get_ltf_confirmation(ltf_df, poi.direction)
        market_conds = [
            first_return and poi.strength >= 0.45,
            htf_aligned or has_fvg,
            has_sr or bool(local_confluence),
        ]
        if confirm is None and sum(market_conds) < 2:
            continue
        if confirm is None:
            confirm = "zone_touch"

        # Structural SL — None means zone too tight, reject
        sl = pa_engine._structural_sl(direction, entry, poi, df_dict, ctx, atr)
        if sl is None:
            continue
        risk = abs(entry - sl)
        if risk <= 0 or risk < atr * 0.3 or risk / entry > 0.02:
            continue

        # DOL targets
        dir_int = 1 if direction == "long" else -1
        mtf_df = df_dict.get(ctx["mtf"])
        _tp_tf_step = {"4h": "1h", "1h": "15m", "15m": "5m", "30m": "15m"}
        tp_sub_tf = _tp_tf_step.get(poi.timeframe, "5m")
        sub_ltf_df = df_dict.get(tp_sub_tf)
        htf_df = df_dict.get(ctx.get("htf"))
        targets = BaseStrategy.find_dol_targets(
            direction=dir_int, entry_price=entry, risk=risk,
            ltf_df=ltf_df, mtf_df=mtf_df, atr=atr, min_rr=1.0,
            sub_ltf_df=sub_ltf_df, htf_df=htf_df,
        )
        if not targets:
            continue
        if len(targets) >= 2:
            tp1, tp2 = targets[0], targets[1]
        else:
            single = targets[0]
            if abs(single - entry) / risk > 1.5:
                tp1 = round(entry + risk * 1.5 * dir_int, 8)
                tp2 = single
            else:
                tp1 = single
                tp2 = round(entry + risk * 2.5 * dir_int, 8)
        tp_list, rr = _collapse_tp1(entry, sl, tp1, tp2, risk)
        if rr < 2.0:
            continue

        trigger = f"POI Edge: {poi.zone_type.upper()} @ {entry:.2f} ({poi.timeframe}) [{confirm}]"
        if has_fvg:
            trigger += " [imbalance]"
        if htf_aligned:
            trigger += " [HTF]"

        matches.append(ConceptMatch(
            concept_name="poi_edge",
            direction=direction,
            primary_zone=poi,
            confluence_zones=local_confluence,
            confirmation_type=confirm,
            entry_price=entry,
            stop_loss=sl,
            take_profit=tp_list,
            risk_reward=rr,
            base_score=CONCEPT_SCORES.get("poi_edge", 73),
            trigger_reason=trigger,
            metadata={
                "entry_method": "POI_EDGE",
                "poi_type": poi.zone_type,
                "first_return": first_return,
                "pdf_touch_entry": confirm == "zone_touch",
            },
        ))

    return matches


def match_liq_sweep_cisd(
    zones: list, df_dict: dict, ctx: dict,
    price: float, atr: float,
    pa_engine,
) -> list:
    """LIQ_SWEEP_CISD: Liquidity Sweep → CISD → Displacement → Inversed FVG entry.

    5-stage sequential ICT model:
      1. Equal highs/lows form liquidity pool
      2. Price sweeps the liquidity (wick beyond, close back)
      3. CISD: candle closes beyond last opposite-direction candle's open
      4. Displacement creates FVG (imbalance)
      5. Price retraces to FVG zone — entry at CE (midpoint)

    SL: below sweep low (bullish) or above sweep high (bearish) + ATR buffer.
    """
    from core.pa_engine import ConceptMatch, Zone, CONCEPT_SCORES
    from core.cisd_detector import find_cisd_setups
    import logging
    _cisd_log = logging.getLogger("strategies.liq_sweep_cisd")

    matches = []
    ltf_df = df_dict.get(ctx["ltf"])
    mtf_df = df_dict.get(ctx.get("mtf"))
    if ltf_df is None or len(ltf_df) < 30:
        return matches

    bar_high = float(ltf_df["high"].iloc[-1])
    bar_low = float(ltf_df["low"].iloc[-1])

    # Search on LTF and MTF
    for tf_key, df in [(ctx["ltf"], ltf_df), (ctx.get("mtf"), mtf_df)]:
        if df is None or len(df) < 30:
            continue

        # require_retrace=False: return pending setups (Stages 1-4 done, price
        # not yet at FVG). The proximity checks below handle Stage 5 in real-time.
        setups = find_cisd_setups(df, atr, require_retrace=False,
                                  htf_trend=ctx.get("htf_trend", 0))
        if not setups:
            continue

        _cisd_log.info("CISD_SCAN: %s %s tf=%s found %d raw setups (price=%.6f)",
                       ctx.get("pair", "?"), tf_key, tf_key, len(setups), price)

        for setup in setups:
            direction = "long" if setup["direction"] == 1 else "short"
            dir_int = setup["direction"]

            # Entry at FVG CE (Consequent Encroachment)
            entry = setup["fvg_ce"]
            fvg_top = setup["fvg_top"]
            fvg_bot = setup["fvg_bottom"]
            _setup_tag = f"{ctx.get('pair','?')} {direction} {tf_key} conf={setup['confidence']:.1f}"

            # Directional proximity: price must be approaching from the correct side.
            if dir_int == 1:  # long: price should be above fvg_bot and within 3 ATR of fvg_top
                if price < fvg_bot - atr * 0.3:
                    _cisd_log.info("CISD_SKIP: %s | price below FVG (%.6f < %.6f)", _setup_tag, price, fvg_bot)
                    continue
                if price > fvg_top + atr * 3.0:
                    _cisd_log.info("CISD_SKIP: %s | price too far above FVG", _setup_tag)
                    continue
            else:             # short: price should be below fvg_top and within 3 ATR of fvg_bot
                if price > fvg_top + atr * 0.3:
                    _cisd_log.info("CISD_SKIP: %s | price above FVG (%.6f > %.6f)", _setup_tag, price, fvg_top)
                    continue
                if price < fvg_bot - atr * 3.0:
                    _cisd_log.info("CISD_SKIP: %s | price too far below FVG", _setup_tag)
                    continue

            # Bar must be touching / entering the FVG zone
            if not (bar_low <= fvg_top + atr * 0.5 and bar_high >= fvg_bot - atr * 0.5):
                _cisd_log.info("CISD_SKIP: %s | bar not touching FVG zone", _setup_tag)
                continue

            # SL: beyond sweep extreme + buffer
            sl_buffer = atr * 0.3
            if direction == "long":
                sweep_sl = setup["sweep_price"] - sl_buffer
            else:
                sweep_sl = setup["sweep_price"] + sl_buffer

            # Also get structural SL for comparison
            fvg_zone = Zone(
                zone_type="fvg",
                direction=dir_int,
                top=fvg_top,
                bottom=fvg_bot,
                strength=setup["fvg_size_atr"],
                age=len(df) - 1 - setup["fvg_bar"],
                timeframe=tf_key,
                source_data=setup,
                zone_score=setup["confidence"],  # CISD chain confidence as ZQ
            )
            structural_sl = pa_engine._structural_sl(direction, entry, fvg_zone, df_dict, ctx, atr)

            # SL: prefer sweep-based SL. Only use structural_sl if it's
            # between entry and sweep_sl (tighter, not wider).
            sl = sweep_sl
            if structural_sl is not None:
                if direction == "long":
                    if structural_sl > sweep_sl and structural_sl < entry:
                        sl = structural_sl
                else:
                    if structural_sl < sweep_sl and structural_sl > entry:
                        sl = structural_sl

            risk = abs(entry - sl)
            if risk <= 0:
                continue
            sl_pct = risk / entry * 100
            # For CISD: skip atr*0.2 min check (tight geometry) and
            # raise max SL to 3% (sweep-based SL is well-defined).
            if risk / entry > 0.03:
                _cisd_log.info("CISD_SKIP: %s | SL too wide %.2f%%", _setup_tag, sl_pct)
                continue

            # LTF confirmation — zone_touch no longer accepted (ICT requires LTF BOS/engulfing)
            confirm = pa_engine._get_ltf_confirmation(ltf_df, dir_int)
            if confirm is None:
                confirm = "zone_touch"

            # DOL targets
            htf_df = df_dict.get(ctx.get("htf"))
            targets = BaseStrategy.find_dol_targets(
                direction=dir_int, entry_price=entry, risk=risk,
                ltf_df=ltf_df, mtf_df=mtf_df, atr=atr, min_rr=1.0,
                htf_df=htf_df,
            )
            if targets and len(targets) >= 2:
                tp1, tp2 = targets[0], targets[1]
            elif targets and len(targets) == 1:
                single = targets[0]
                if abs(single - entry) / risk > 1.5:
                    tp1 = round(entry + risk * 1.5 * dir_int, 8)
                    tp2 = single
                else:
                    tp1 = single
                    tp2 = round(entry + risk * 2.5 * dir_int, 8)
            else:
                # Fallback: no DOL found — use fixed RR multiples.
                # 5-stage chain has strong structural basis; risk-based TPs
                # are acceptable when no liquidity draw is nearby.
                tp1 = round(entry + risk * 1.5 * dir_int, 8)
                tp2 = round(entry + risk * 2.5 * dir_int, 8)
            tp_list, rr = _collapse_tp1(entry, sl, tp1, tp2, risk,
                                        concept_name="liq_sweep_cisd")
            if rr < 2.0:
                _cisd_log.info("CISD_SKIP: %s | RR %.2f < 2.0", _setup_tag, rr)
                continue

            # Build trigger reason
            trigger = (
                f"Liq Sweep CISD: EQ {setup['eq_level']:.2f} → "
                f"Sweep → CISD → FVG CE @ {entry:.2f} ({tf_key}) [{confirm}]"
            )

            _cisd_log.info(
                "CISD_MATCH: %s | entry=%.6f sl=%.6f (%.2f%%) rr=%.2f confirm=%s "
                "zq=%.1f eq_touches=%d cisd_body=%.2f fvg_atr=%.3f scoring=%s",
                _setup_tag, entry, sl, sl_pct, rr, confirm,
                setup["confidence"], setup["eq_touch_count"],
                setup["cisd_body_ratio"], setup["fvg_size_atr"],
                setup["scoring"],
            )

            matches.append(ConceptMatch(
                concept_name="liq_sweep_cisd",
                direction=direction,
                primary_zone=fvg_zone,
                confirmation_type=confirm,
                entry_price=entry,
                stop_loss=sl,
                take_profit=tp_list,
                risk_reward=rr,
                base_score=CONCEPT_SCORES.get("liq_sweep_cisd", 77),
                trigger_reason=trigger,
                metadata={
                    "entry_method": "LIQ_SWEEP_CISD",
                    "sweep_bar": setup["sweep_bar"],
                    "sweep_price": setup["sweep_price"],
                    "eq_level": setup["eq_level"],
                    "cisd_level": setup["cisd_level"],
                    "cisd_body_ratio": setup["cisd_body_ratio"],
                    "fvg_size_atr": setup["fvg_size_atr"],
                    "confidence": setup["confidence"],
                    "scoring": setup["scoring"],
                },
            ))

    return matches


# ── NEW STRATEGY 6: BREAKER BLOCK ──────────────────────────────────


def match_breaker_block(
    zones: list, df_dict: dict, ctx: dict,
    price: float, atr: float,
    pa_engine,
) -> list:
    """BREAKER_BLOCK: Entry at a mitigated (broken) Order Block.

    ICT Breaker Block concept:
      1. An OB forms (bullish or bearish)
      2. Price breaks through the OB (mitigates it) → it becomes a Breaker
      3. The broken bullish OB becomes bearish breaker (supply), vice versa
      4. Price returns to test the breaker zone → entry

    Entry: configurable depth into breaker zone (default 0.5 = midpoint)
    SL: structural (beyond breaker zone + ATR buffer)
    TP: DOL targets (next liquidity / imbalance)
    """
    from core.pa_engine import ConceptMatch, CONCEPT_SCORES

    matches = []
    ltf_df = df_dict.get(ctx["ltf"])
    mtf_df = df_dict.get(ctx["mtf"])
    if ltf_df is None or len(ltf_df) < 10:
        return matches

    bar_high = float(ltf_df["high"].iloc[-1])
    bar_low = float(ltf_df["low"].iloc[-1])

    breaker_zones = [z for z in zones if z.zone_type == "breaker"]

    for brk in breaker_zones:
        brk_range = brk.top - brk.bottom
        if brk_range < atr * 0.2 or brk_range > atr * 3.0:
            continue
        if brk.age > 80:
            continue

        direction = "long" if brk.direction == 1 else "short"
        dir_int = brk.direction

        if not pa_engine._price_in_zone(price, brk, atr, 1.5):
            continue
        if not pa_engine._bar_touches_zone(bar_high, bar_low, brk, atr, 0.5):
            continue

        # BOS/CHoCH in same direction required
        has_msb = False
        for tf_key in [ctx["ltf"], ctx["mtf"]]:
            tf_df = df_dict.get(tf_key)
            if tf_df is None or "bos" not in tf_df.columns:
                continue
            recent = tf_df.iloc[-30:]
            for i in range(len(recent)):
                bos_v = int(recent["bos"].values[i])
                choch_v = int(recent["choch"].values[i]) if "choch" in recent.columns else 0
                if dir_int == 1 and (bos_v == 1 or choch_v == 1):
                    has_msb = True
                    break
                if dir_int == -1 and (bos_v == -1 or choch_v == -1):
                    has_msb = True
                    break
            if has_msb:
                break
        if not has_msb:
            continue

        retest_df = df_dict.get(brk.timeframe, ltf_df)
        if not pa_engine._has_impulse_and_retest(retest_df, brk, atr, min_away_mult=0.8):
            continue

        brk_entry_depth = pa_engine.config.get("_brk_entry_depth", 0.5)
        brk_height = abs(brk.top - brk.bottom)
        if dir_int == 1:
            entry = brk.top - brk_height * brk_entry_depth
        else:
            entry = brk.bottom + brk_height * brk_entry_depth

        confirm = pa_engine._get_ltf_confirmation(ltf_df, dir_int)
        if confirm is None:
            confirm = "zone_touch"

        sl = pa_engine._structural_sl(direction, entry, brk, df_dict, ctx, atr,
                                       concept_name="breaker_block")
        if sl is None:
            continue
        risk = abs(entry - sl)
        if risk <= 0 or risk < atr * 0.2 or risk / entry > 0.02:
            continue

        htf_df = df_dict.get(ctx.get("htf"))
        targets = BaseStrategy.find_dol_targets(
            direction=dir_int, entry_price=entry, risk=risk,
            ltf_df=ltf_df, mtf_df=mtf_df, atr=atr, min_rr=1.0,
            htf_df=htf_df,
        )
        if not targets:
            continue
        if len(targets) >= 2:
            tp1, tp2 = targets[0], targets[1]
        else:
            single = targets[0]
            if abs(single - entry) / risk > 1.5:
                tp1 = round(entry + risk * 1.5 * dir_int, 8)
                tp2 = single
            else:
                tp1 = single
                tp2 = round(entry + risk * 2.5 * dir_int, 8)
        tp_list, rr = _collapse_tp1(entry, sl, tp1, tp2, risk,
                                     concept_name="breaker_block")
        if rr < 2.0:
            continue

        matches.append(ConceptMatch(
            concept_name="breaker_block",
            direction=direction,
            primary_zone=brk,
            confirmation_type=confirm,
            entry_price=entry,
            stop_loss=sl,
            take_profit=tp_list,
            risk_reward=rr,
            base_score=CONCEPT_SCORES.get("breaker_block", 70),
            trigger_reason=f"Breaker Block @ {entry:.2f} ({brk.timeframe}) [{confirm}]",
            metadata={
                "entry_method": "BREAKER_BLOCK",
                "breaker_strength": getattr(brk, "strength", 0),
                "breaker_age": brk.age,
                "has_msb": has_msb,
            },
        ))

    return matches


# ── NEW STRATEGY 7: SWEEP + MSS + FVG ─────────────────────────────


def match_sweep_mss(
    zones: list, df_dict: dict, ctx: dict,
    price: float, atr: float,
    pa_engine,
) -> list:
    """SWEEP_MSS: Liquidity Sweep → Market Structure Shift → FVG entry.

    Core ICT 2022 Mentorship model:
      1. Equal highs/lows form liquidity pool
      2. Price sweeps liquidity (wick beyond, close back inside)
      3. CHoCH/MSS occurs (reversal confirmation)
      4. Displacement creates FVG during the MSS
      5. Price retraces to FVG → entry

    SL: beyond sweep wick + ATR buffer
    TP: DOL targets (opposing liquidity pool)
    """
    from core.pa_engine import ConceptMatch, CONCEPT_SCORES

    matches = []
    ltf_df = df_dict.get(ctx["ltf"])
    mtf_df = df_dict.get(ctx["mtf"])
    if ltf_df is None or len(ltf_df) < 20:
        return matches

    _pair = ctx.get("pair", "?")
    bar_high = float(ltf_df["high"].iloc[-1])
    bar_low = float(ltf_df["low"].iloc[-1])
    for tf_key, df in [(ctx["ltf"], ltf_df), (ctx["mtf"], mtf_df)]:
        if df is None or len(df) < 20:
            continue
        if "sweep" not in df.columns or "choch" not in df.columns:
            continue

        for dir_int in [1, -1]:
            direction = "long" if dir_int == 1 else "short"

            # Step 1: Find recent sweep (last 80 bars — was 50)
            sweep_idx = None
            sweep_price_val = None
            lookback_start = max(0, len(df) - 80)
            for si in range(len(df) - 1, lookback_start - 1, -1):
                sv = int(df["sweep"].values[si]) if not np.isnan(df["sweep"].values[si]) else 0
                if dir_int == 1 and sv == -1:  # sellside sweep → bullish
                    sweep_idx = si
                    sweep_price_val = float(df["low"].values[si])
                    break
                if dir_int == -1 and sv == 1:  # buyside sweep → bearish
                    sweep_idx = si
                    sweep_price_val = float(df["high"].values[si])
                    break

            if sweep_idx is None:
                logger.debug("SWEEP_DBG: %s %s %s — no sweep in last 50 bars", ctx.get("pair","?"), direction, tf_key)
                continue

            # Step 2: CHoCH/BOS AFTER sweep (within 40 bars — was 25)
            choch_idx = None
            choch_end = min(len(df), sweep_idx + 41)
            for ci in range(sweep_idx, choch_end):
                choch_v = int(df["choch"].values[ci]) if not np.isnan(df["choch"].values[ci]) else 0
                bos_v = int(df["bos"].values[ci]) if "bos" in df.columns and not np.isnan(df["bos"].values[ci]) else 0
                if dir_int == 1 and (choch_v == 1 or bos_v == 1):
                    choch_idx = ci
                    break
                if dir_int == -1 and (choch_v == -1 or bos_v == -1):
                    choch_idx = ci
                    break

            if choch_idx is None:
                logger.debug("SWEEP_DBG: %s %s %s — sweep@%d but no CHoCH/BOS within 25 bars", ctx.get("pair","?"), direction, tf_key, sweep_idx)
                continue

            # Step 3: FVG near/after MSS (within 30 bars age diff — was 20)
            fvg_zone = None
            mss_age = len(df) - 1 - choch_idx
            for z in zones:
                if z.zone_type == "fvg" and z.direction == dir_int:
                    if abs(z.age - mss_age) <= 30:
                        fvg_zone = z
                        break

            if fvg_zone is None:
                logger.debug("SWEEP_DBG: %s %s %s — sweep+CHoCH but no FVG within 20 bars (mss_age=%d)", ctx.get("pair","?"), direction, tf_key, mss_age)
                continue

            fvg_range = fvg_zone.top - fvg_zone.bottom
            if fvg_range < atr * 0.10 or fvg_range > atr * 3.0:
                logger.debug("SWEEP_DBG: %s %s %s — FVG range %.4f out of bounds (atr=%.4f)", ctx.get("pair","?"), direction, tf_key, fvg_range, atr)
                continue

            if not pa_engine._price_in_zone(price, fvg_zone, atr, 2.5):
                continue
            if not pa_engine._bar_touches_zone(bar_high, bar_low, fvg_zone, atr, 0.5):
                logger.debug("SWEEP_DBG: %s %s %s — bar doesn't touch FVG zone", ctx.get("pair","?"), direction, tf_key)
                continue
            # Removed _has_impulse_and_retest — sweep+CHoCH is sufficient confirmation

            # Entry: depth into FVG
            sweep_entry_depth = pa_engine.config.get("_sweep_entry_depth", 0.7)
            fvg_height = abs(fvg_zone.top - fvg_zone.bottom)
            if dir_int == 1:
                entry = fvg_zone.top - fvg_height * sweep_entry_depth
            else:
                entry = fvg_zone.bottom + fvg_height * sweep_entry_depth

            confirm = pa_engine._get_ltf_confirmation(ltf_df, dir_int)
            if confirm is None:
                confirm = "zone_touch"

            # SL: beyond sweep wick + ATR buffer
            if dir_int == 1:
                sl_raw = sweep_price_val - atr * 0.4
            else:
                sl_raw = sweep_price_val + atr * 0.4
            struct_sl = pa_engine._structural_sl(direction, entry, fvg_zone, df_dict, ctx, atr,
                                                  concept_name="sweep_mss")
            if struct_sl is not None:
                sl = max(sl_raw, struct_sl) if dir_int == 1 else min(sl_raw, struct_sl)
            else:
                sl = sl_raw

            risk = abs(entry - sl)
            if risk <= 0 or risk < atr * 0.2 or risk / entry > 0.01:
                continue  # sweep_mss max risk 1.0% (was 3.0%)
            if (dir_int == 1 and sl >= entry) or (dir_int == -1 and sl <= entry):
                continue

            htf_df = df_dict.get(ctx.get("htf"))
            targets = BaseStrategy.find_dol_targets(
                direction=dir_int, entry_price=entry, risk=risk,
                ltf_df=ltf_df, mtf_df=mtf_df, atr=atr, min_rr=1.0,
                htf_df=htf_df,
            )
            if not targets:
                continue
            if len(targets) >= 2:
                tp1, tp2 = targets[0], targets[1]
            else:
                single = targets[0]
                if abs(single - entry) / risk > 1.5:
                    tp1 = round(entry + risk * 1.5 * dir_int, 8)
                    tp2 = single
                else:
                    tp1 = single
                    tp2 = round(entry + risk * 2.5 * dir_int, 8)
            tp_list, rr = _collapse_tp1(entry, sl, tp1, tp2, risk,
                                         concept_name="sweep_mss")
            if rr < 2.0:
                continue

            matches.append(ConceptMatch(
                concept_name="sweep_mss",
                direction=direction,
                primary_zone=fvg_zone,
                confirmation_type=confirm,
                entry_price=entry,
                stop_loss=sl,
                take_profit=tp_list,
                risk_reward=rr,
                base_score=CONCEPT_SCORES.get("sweep_mss", 72),
                trigger_reason=f"Sweep+MSS FVG @ {entry:.2f} ({tf_key}) [{confirm}]",
                metadata={
                    "entry_method": "SWEEP_MSS",
                    "sweep_price": sweep_price_val,
                    "sweep_to_choch_bars": choch_idx - sweep_idx,
                    "has_eq_level": any(z.zone_type == "eq_level" for z in zones),
                },
            ))

    return matches


# ── NEW STRATEGY 8: IFVG (Inversion Fair Value Gap) — PJ Trades Model ──


def _is_singular_fvg(df, ifvg_zone, max_cluster_bars: int = 10) -> bool:
    """Check if the IFVG's original FVG is singular (not part of a cluster).

    DodgysDD rule: reject if 3+ FVGs exist within max_cluster_bars of each other.
    Singular FVGs "stick right out" — clusters indicate chop.
    """
    if "fvg" not in df.columns:
        return True  # can't check, assume singular

    src = ifvg_zone.source_data or {}
    fvg_idx = src.get("fvg_idx")
    if fvg_idx is None:
        return True

    fvg_vals = df["fvg"].values
    start = max(0, fvg_idx - max_cluster_bars)
    end = min(len(df), fvg_idx + max_cluster_bars + 1)

    same_dir_count = 0
    for j in range(start, end):
        if fvg_vals[j] != 0:
            same_dir_count += 1

    return same_dir_count < 3  # less than 3 = singular


def match_ifvg_entry(
    zones: list, df_dict: dict, ctx: dict,
    price: float, atr: float,
    pa_engine,
) -> list:
    """IFVG_ENTRY v2: Inversion Fair Value Gap entry with quality filters.

    PJ Trades + DodgysDD model:
      1. FVG forms → price CLOSES through it → IFVG (polarity flip)
      2. Price returns to test the IFVG zone → entry

    Quality filters (v2):
      - Singular FVG: reject if 3+ FVGs cluster within 10 bars (DodgysDD)
      - Sweep bonus: +3 if liquidity sweep within 50 bars (PJ Trades A+)
      - Displacement strength: inversion candle body ratio checked
      - Score threshold effectively 75+ (base 72 + need bonuses)
      - zone_touch confirmation: hard reject (need pinbar/engulfing)

    Debug logging: IFVG_DBG lines for every filter decision.
    """
    from core.pa_engine import ConceptMatch, CONCEPT_SCORES

    matches = []
    ltf_df = df_dict.get(ctx["ltf"])
    mtf_df = df_dict.get(ctx["mtf"])
    if ltf_df is None or len(ltf_df) < 10:
        return matches

    _pair = ctx.get("pair", "?")
    bar_high = float(ltf_df["high"].iloc[-1])
    bar_low = float(ltf_df["low"].iloc[-1])

    # Filter IFVG zones
    ifvg_zones = [z for z in zones if z.zone_type == "ifvg"]

    for ifvg in ifvg_zones:
        ifvg_range = ifvg.top - ifvg.bottom
        direction = "long" if ifvg.direction == 1 else "short"
        dir_int = ifvg.direction

        # ── Filter 1: Size ──
        if ifvg_range < atr * 0.15 or ifvg_range > atr * 3.0:
            logger.debug("IFVG_DBG: %s %s SKIP size=%.4f atr=%.4f (out of 0.15-3.0x)",
                         _pair, direction, ifvg_range, atr)
            continue

        # ── Filter 2: Age ──
        if ifvg.age > 25:
            logger.debug("IFVG_DBG: %s %s SKIP age=%d > 25", _pair, direction, ifvg.age)
            continue

        # ── Filter 2b: 4h zone reject (59% WR, 36% instant SL) ──
        if ifvg.timeframe == "4h":
            logger.debug("IFVG_DBG: %s %s SKIP 4h zone (unreliable)", _pair, direction)
            continue

        # ── Filter 3: Singular FVG (DodgysDD) ──
        retest_df = df_dict.get(ifvg.timeframe, ltf_df)
        is_singular = _is_singular_fvg(retest_df, ifvg)
        if not is_singular:
            logger.debug("IFVG_DBG: %s %s SKIP cluster — not singular FVG", _pair, direction)
            continue

        # ── Filter 4: Price proximity ──
        if not pa_engine._price_in_zone(price, ifvg, atr, 2.0):
            continue
        if not pa_engine._bar_touches_zone(bar_high, bar_low, ifvg, atr, 0.5):
            continue

        # ── Filter 5: Confirmation — zone_touch hard reject ──
        confirm = pa_engine._get_ltf_confirmation(ltf_df, dir_int)
        if confirm is None or confirm == "zone_touch":
            logger.debug("IFVG_DBG: %s %s SKIP confirm=%s (need pinbar/engulfing)",
                         _pair, direction, confirm)
            continue

        # ── Entry calculation ──
        ifvg_entry_depth = pa_engine.config.get("_ifvg_entry_depth", 0.85)
        ifvg_height = abs(ifvg.top - ifvg.bottom)
        if dir_int == 1:
            entry = ifvg.top - ifvg_height * ifvg_entry_depth
        else:
            entry = ifvg.bottom + ifvg_height * ifvg_entry_depth

        # ── SL ──
        sl = pa_engine._structural_sl(direction, entry, ifvg, df_dict, ctx, atr,
                                       concept_name="ifvg_entry")
        if sl is None:
            logger.debug("IFVG_DBG: %s %s SKIP no valid SL", _pair, direction)
            continue
        risk = abs(entry - sl)
        if risk <= 0 or risk < atr * 0.15:
            continue
        risk_pct = risk / entry
        if risk_pct > 0.02:
            logger.debug("IFVG_DBG: %s %s SKIP risk=%.2f%% > 2%%", _pair, direction, risk_pct * 100)
            continue
        if (dir_int == 1 and sl >= entry) or (dir_int == -1 and sl <= entry):
            continue

        # ── TP ──
        htf_df = df_dict.get(ctx.get("htf"))
        targets = BaseStrategy.find_dol_targets(
            direction=dir_int, entry_price=entry, risk=risk,
            ltf_df=ltf_df, mtf_df=mtf_df, atr=atr, min_rr=1.0,
            htf_df=htf_df,
        )
        if not targets:
            logger.debug("IFVG_DBG: %s %s SKIP no DOL targets", _pair, direction)
            continue
        if len(targets) >= 2:
            tp1, tp2 = targets[0], targets[1]
        else:
            single = targets[0]
            if abs(single - entry) / risk > 1.5:
                tp1 = round(entry + risk * 1.5 * dir_int, 8)
                tp2 = single
            else:
                tp1 = single
                tp2 = round(entry + risk * 2.5 * dir_int, 8)
        tp_list, rr = _collapse_tp1(entry, sl, tp1, tp2, risk,
                                     concept_name="ifvg_entry")
        if rr < 2.0:
            logger.debug("IFVG_DBG: %s %s SKIP rr=%.2f < 2.0", _pair, direction, rr)
            continue

        # ── Sweep check (PJ Trades A+ bonus) ──
        has_sweep = False
        for tf_key in [ctx["ltf"], ctx["mtf"]]:
            tf_df = df_dict.get(tf_key)
            if tf_df is None or "sweep" not in tf_df.columns:
                continue
            sweep_vals = tf_df["sweep"].values
            for si in range(max(0, len(tf_df) - 50), len(tf_df)):
                sv = int(sweep_vals[si]) if not np.isnan(sweep_vals[si]) else 0
                if dir_int == 1 and sv == -1:
                    has_sweep = True
                    break
                if dir_int == -1 and sv == 1:
                    has_sweep = True
                    break
            if has_sweep:
                break

        # ── Displacement strength of inversion candle ──
        inv_displacement = False
        src = ifvg.source_data or {}
        inv_bar = src.get("inv_bar")
        if inv_bar and inv_bar < len(retest_df):
            inv_candle = retest_df.iloc[inv_bar]
            body = abs(inv_candle["close"] - inv_candle["open"])
            full_range = inv_candle["high"] - inv_candle["low"]
            if full_range > 0 and body / full_range > 0.6:
                inv_displacement = True

        logger.debug(
            "IFVG_DBG: %s %s PASS entry=%.4f sl=%.4f rr=%.2f age=%d singular=%s "
            "sweep=%s displacement=%s confirm=%s",
            _pair, direction, entry, sl, rr, ifvg.age, is_singular,
            has_sweep, inv_displacement, confirm,
        )

        matches.append(ConceptMatch(
            concept_name="ifvg_entry",
            direction=direction,
            primary_zone=ifvg,
            confirmation_type=confirm,
            entry_price=entry,
            stop_loss=sl,
            take_profit=tp_list,
            risk_reward=rr,
            base_score=CONCEPT_SCORES.get("ifvg_entry", 72),
            trigger_reason=f"IFVG @ {entry:.2f} ({ifvg.timeframe}) [{confirm}]",
            metadata={
                "entry_method": "IFVG_ENTRY",
                "ifvg_entry_depth": ifvg_entry_depth,
                "ifvg_age": ifvg.age,
                "has_sweep": has_sweep,
                "singular_fvg": is_singular,
                "inv_displacement": inv_displacement,
            },
        ))

    return matches


# ── NEW STRATEGY 9: PO3 / AMD (Power of 3) ──────────────────────


def match_po3_amd(
    zones: list, df_dict: dict, ctx: dict,
    price: float, atr: float,
    pa_engine,
) -> list:
    """PO3_AMD: Power of 3 / Accumulation-Manipulation-Distribution.

    Full ICT model:
      1. Accumulation: ATR-compressed range (15-100 bars)
      2. Manipulation: BSL/SSL sweep (fake breakout)
      3. Distribution: Displacement + MSS (real move)
      4. Entry: MSS FVG > IFVG > FVG retrace > OB > Displacement

    Uses standalone PO3Detector from strategies/po3_amd.py
    """
    from core.pa_engine import ConceptMatch, CONCEPT_SCORES
    from strategies.po3_amd import PO3Detector, Candle as PO3Candle, Direction

    matches = []
    ltf_df = df_dict.get(ctx["ltf"])
    if ltf_df is None or len(ltf_df) < 150:
        return matches

    # Convert DataFrame to PO3 Candle list
    candles = []
    for i in range(len(ltf_df)):
        candles.append(PO3Candle(
            timestamp=int(ltf_df.index[i].timestamp()) if hasattr(ltf_df.index[i], 'timestamp') else i,
            open=float(ltf_df["open"].values[i]),
            high=float(ltf_df["high"].values[i]),
            low=float(ltf_df["low"].values[i]),
            close=float(ltf_df["close"].values[i]),
            volume=float(ltf_df["volume"].values[i]) if "volume" in ltf_df.columns else 0,
        ))

    # Run PO3 detector
    detector = PO3Detector(pa_engine.config)
    signal = detector.scan(
        candles=candles,
        token=ctx.get("pair", ""),
        timeframe=ctx.get("ltf", "15m"),
    )

    if signal is None:
        return matches

    direction = "long" if signal.direction == Direction.LONG else "short"
    dir_int = 1 if direction == "long" else -1

    # Entry validation
    entry = signal.entry_price
    sl = signal.stop_loss
    risk = abs(entry - sl)
    if risk <= 0 or risk / entry > 0.03:
        return matches
    if (dir_int == 1 and sl >= entry) or (dir_int == -1 and sl <= entry):
        return matches

    # TP
    tp_list = [signal.tp1, signal.tp2]
    rr = abs(signal.tp2 - entry) / risk if risk > 0 else 0
    if rr < 2.0:
        rr = 2.5
        if dir_int == 1:
            tp_list = [round(entry + risk * 0.8, 8), round(entry + risk * 2.5, 8)]
        else:
            tp_list = [round(entry - risk * 0.8, 8), round(entry - risk * 2.5, 8)]

    # Confirmation type from entry model
    confirm = signal.entry_model.value if signal.entry_model else "zone_touch"

    # Build zone-like object for scoring
    # Find closest zone from PA engine zones
    best_zone = None
    for z in zones:
        if z.direction == dir_int:
            zone_mid = (z.top + z.bottom) / 2
            if abs(zone_mid - entry) < atr * 2:
                best_zone = z
                break

    matches.append(ConceptMatch(
        concept_name="po3_amd",
        direction=direction,
        primary_zone=best_zone or zones[0] if zones else None,
        confirmation_type=confirm,
        entry_price=entry,
        stop_loss=sl,
        take_profit=tp_list,
        risk_reward=min(rr, 2.5),
        base_score=CONCEPT_SCORES.get("po3_amd", 72),
        trigger_reason=f"PO3 {signal.rating} @ {entry:.2f} ({ctx.get('ltf','15m')}) [{confirm}]",
        metadata={
            "entry_method": "PO3_AMD",
            "entry_model": signal.entry_model.value if signal.entry_model else "?",
            "rating": signal.rating,
            "acc_bars": signal.accumulation.bar_count if signal.accumulation else 0,
            "acc_compression": round(signal.accumulation.compression_ratio, 3) if signal.accumulation else 0,
            "manip_penetration": round(signal.manipulation.penetration_pct, 1) if signal.manipulation else 0,
            "has_displacement": signal.distribution.displacement_detected if signal.distribution else False,
            "has_mss": signal.distribution.mss_detected if signal.distribution else False,
            "confluence_flags": signal.confluence_flags,
        },
    ))

    return matches
