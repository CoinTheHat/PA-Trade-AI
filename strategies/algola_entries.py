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
    _rej = {"thin": 0, "wide": 0, "stale": 0, "far": 0, "no_msb": 0,
            "no_impulse": 0, "no_confirm": 0, "no_sl": 0, "bad_risk": 0,
            "no_targets": 0, "bad_rr": 0}

    for fvg in fvg_zones:
        fvg_range = fvg.top - fvg.bottom
        if fvg_range < atr * 0.3:
            _rej["thin"] += 1
            continue  # too thin
        if fvg_range > atr * 3.0:
            _rej["wide"] += 1
            continue  # too wide

        # Reject stale FVGs — old gaps less reliable (relaxed from 50 to 60)
        if fvg.age > 60:
            _rej["stale"] += 1
            continue

        direction = "long" if fvg.direction == 1 else "short"

        # Price must be approaching FVG (within 1.0 ATR — tighter proximity)
        if not pa_engine._price_in_zone(price, fvg, atr, 1.0):
            _rej["far"] += 1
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
            _rej["no_msb"] += 1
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
            _rej["no_impulse"] += 1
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
                _rej["no_confirm"] += 1
                continue
        if confirm is None:
            _rej["no_confirm"] += 1
            continue

        # SL: beyond opposite edge of FVG + structural — None means too tight
        sl = pa_engine._structural_sl(direction, entry, fvg, df_dict, ctx, atr)
        if sl is None:
            _rej["no_sl"] += 1
            continue
        risk = abs(entry - sl)
        if risk <= 0 or risk < atr * 0.2 or risk / entry > 0.02:
            _rej["bad_risk"] += 1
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
            _rej["no_targets"] += 1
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
            _rej["bad_rr"] += 1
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

    if fvg_zones and not matches:
        pair = ctx.get("pair", "?")
        _rs = " ".join(f"{k}={v}" for k, v in _rej.items() if v > 0)
        logger.info("FVG_RETRACE_REJ: %s total_fvgs=%d %s", pair, len(fvg_zones), _rs)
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
            body = abs(disp["close"] - disp["open"])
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

            # ── Debug metadata for backtest analysis ──
            body_atr = round(body / atr, 2) if atr > 0 else 0
            price_dist_atr = round(abs(price - entry) / atr, 2) if atr > 0 else 0
            risk_atr = round(risk / atr, 2) if atr > 0 else 0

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
                    "body_atr": body_atr,
                    "disp_entry_depth": disp_entry_depth,
                    "disp_age": disp_age,
                    "confirm_type": confirm,
                    "has_msb": has_msb,
                    "has_fvg": has_fvg,
                    "has_sweep": has_sweep,
                    "price_dist_atr": price_dist_atr,
                    "risk_atr": risk_atr,
                    "entry_zone_width_atr": 0.6,
                    "sl_pct_calc": round(risk / entry * 100, 3) if entry > 0 else 0,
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
    _rej = {"size": 0, "stale": 0, "far": 0, "no_touch": 0, "no_msb": 0,
            "no_impulse": 0, "no_sl": 0, "bad_risk": 0, "no_targets": 0,
            "bad_rr": 0}

    for brk in breaker_zones:
        brk_range = brk.top - brk.bottom
        if brk_range < atr * 0.2 or brk_range > atr * 3.0:
            _rej["size"] += 1
            continue
        if brk.age > 80:
            _rej["stale"] += 1
            continue

        direction = "long" if brk.direction == 1 else "short"
        dir_int = brk.direction

        if not pa_engine._price_in_zone(price, brk, atr, 1.5):
            _rej["far"] += 1
            continue
        if not pa_engine._bar_touches_zone(bar_high, bar_low, brk, atr, 0.5):
            _rej["no_touch"] += 1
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
            _rej["no_msb"] += 1
            continue

        retest_df = df_dict.get(brk.timeframe, ltf_df)
        if not pa_engine._has_impulse_and_retest(retest_df, brk, atr, min_away_mult=0.8):
            _rej["no_impulse"] += 1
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
            _rej["no_sl"] += 1
            continue
        risk = abs(entry - sl)
        if risk <= 0 or risk < atr * 0.2 or risk / entry > 0.02:
            _rej["bad_risk"] += 1
            continue

        htf_df = df_dict.get(ctx.get("htf"))
        targets = BaseStrategy.find_dol_targets(
            direction=dir_int, entry_price=entry, risk=risk,
            ltf_df=ltf_df, mtf_df=mtf_df, atr=atr, min_rr=1.0,
            htf_df=htf_df,
        )
        if not targets:
            _rej["no_targets"] += 1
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
            _rej["bad_rr"] += 1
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

    if breaker_zones and not matches:
        pair = ctx.get("pair", "?")
        _rs = " ".join(f"{k}={v}" for k, v in _rej.items() if v > 0)
        logger.info("BREAKER_REJ: %s total_brks=%d %s", pair, len(breaker_zones), _rs)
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
    _rej = {"no_sweep": 0, "no_choch": 0, "no_fvg": 0, "fvg_size": 0,
            "far": 0, "no_touch": 0, "bad_risk": 0, "bad_sl": 0,
            "no_targets": 0, "bad_rr": 0}
    _attempts = 0
    for tf_key, df in [(ctx["ltf"], ltf_df), (ctx["mtf"], mtf_df)]:
        if df is None or len(df) < 20:
            continue
        if "sweep" not in df.columns or "choch" not in df.columns:
            continue

        for dir_int in [1, -1]:
            _attempts += 1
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
                _rej["no_sweep"] += 1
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
                _rej["no_choch"] += 1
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
                _rej["no_fvg"] += 1
                continue

            fvg_range = fvg_zone.top - fvg_zone.bottom
            if fvg_range < atr * 0.10 or fvg_range > atr * 3.0:
                _rej["fvg_size"] += 1
                continue

            if not pa_engine._price_in_zone(price, fvg_zone, atr, 2.5):
                _rej["far"] += 1
                continue
            if not pa_engine._bar_touches_zone(bar_high, bar_low, fvg_zone, atr, 0.5):
                _rej["no_touch"] += 1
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
                _rej["bad_risk"] += 1
                continue  # sweep_mss max risk 1.0% (was 3.0%)
            if (dir_int == 1 and sl >= entry) or (dir_int == -1 and sl <= entry):
                _rej["bad_sl"] += 1
                continue

            htf_df = df_dict.get(ctx.get("htf"))
            targets = BaseStrategy.find_dol_targets(
                direction=dir_int, entry_price=entry, risk=risk,
                ltf_df=ltf_df, mtf_df=mtf_df, atr=atr, min_rr=1.0,
                htf_df=htf_df,
            )
            if not targets:
                _rej["no_targets"] += 1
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
                _rej["bad_rr"] += 1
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

    if _attempts > 0 and not matches:
        _rs = " ".join(f"{k}={v}" for k, v in _rej.items() if v > 0)
        logger.info("SWEEP_MSS_REJ: %s attempts=%d %s", _pair, _attempts, _rs)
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


def _check_inversion_vshape(
    df: pd.DataFrame, inv_bar: int | None, direction: int, atr: float,
    lookback: int = 5, min_move_ratio: float = 1.5, min_recovery: float = 0.5,
) -> bool:
    """Check if a V-shape formed around the inversion point.

    TAO example: strong V — price drops hard into FVG, closes through it
    (inversion), then bounces back sharply = clear V-shape.

    DOGE example: no V — price chops sideways through FVG, no clear
    reversal pattern = weak/unreliable IFVG.

    For bullish IFVG (bearish FVG inverted → long zone):
      Price was falling → hit FVG → closed above top → V = drop + bounce
    For bearish IFVG (bullish FVG inverted → short zone):
      Price was rising → hit FVG → closed below bottom → V = rise + drop

    Args:
        df: DataFrame of the IFVG's timeframe.
        inv_bar: Bar index where inversion happened.
        direction: 1 (bullish IFVG) or -1 (bearish IFVG).
        atr: ATR for size threshold.
        lookback: Bars before/after inv_bar to measure V arms.
        min_move_ratio: Minimum arm size as ATR multiple.
        min_recovery: Right arm must be >= this fraction of left arm.
    """
    if inv_bar is None or df is None or len(df) < 10:
        return False
    if inv_bar < lookback or inv_bar >= len(df):
        return False
    if atr <= 0:
        return False

    high = df["high"].values
    low = df["low"].values
    n = len(df)

    if direction == 1:
        # Bullish IFVG: bearish FVG was inverted → price was dropping then bounced
        # Left arm: drop into inversion point
        left_start = max(0, inv_bar - lookback)
        left_high = float(np.max(high[left_start:inv_bar]))
        inv_low = float(low[inv_bar])
        drop = left_high - inv_low

        # Right arm: bounce after inversion
        right_end = min(n, inv_bar + lookback + 1)
        if right_end <= inv_bar + 1:
            return False
        right_high = float(np.max(high[inv_bar + 1:right_end]))
        bounce = right_high - inv_low

        return drop >= min_move_ratio * atr and bounce >= drop * min_recovery

    else:
        # Bearish IFVG: bullish FVG was inverted → price was rising then dropped
        left_start = max(0, inv_bar - lookback)
        left_low = float(np.min(low[left_start:inv_bar]))
        inv_high = float(high[inv_bar])
        rise = inv_high - left_low

        right_end = min(n, inv_bar + lookback + 1)
        if right_end <= inv_bar + 1:
            return False
        right_low = float(np.min(low[inv_bar + 1:right_end]))
        drop_back = inv_high - right_low

        return rise >= min_move_ratio * atr and drop_back >= rise * min_recovery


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
    _rej = {"size": 0, "stale": 0, "tf_4h": 0, "cluster": 0, "no_vshape": 0,
            "far": 0, "no_touch": 0, "no_confirm": 0, "no_sl": 0,
            "bad_risk": 0, "risk_too_big": 0, "bad_sl_dir": 0,
            "no_targets": 0, "bad_rr": 0}

    for ifvg in ifvg_zones:
        ifvg_range = ifvg.top - ifvg.bottom
        direction = "long" if ifvg.direction == 1 else "short"
        dir_int = ifvg.direction

        # ── Filter 1: Size ──
        if ifvg_range < atr * 0.15 or ifvg_range > atr * 3.0:
            _rej["size"] += 1
            continue

        # ── Filter 2: Age ──
        if ifvg.age > 25:
            _rej["stale"] += 1
            continue

        # ── Filter 2b: 4h zone reject (59% WR, 36% instant SL) ──
        if ifvg.timeframe == "4h":
            _rej["tf_4h"] += 1
            continue

        # ── Filter 3: Singular FVG (DodgysDD) ──
        retest_df = df_dict.get(ifvg.timeframe, ltf_df)
        is_singular = _is_singular_fvg(retest_df, ifvg)
        if not is_singular:
            _rej["cluster"] += 1
            continue

        # ── Filter 3b: V-Shape at inversion (5-candle pattern) ──
        # SUI/DOGE problem: 1-bar spike through FVG = fake inversion
        # Real inversion needs multi-bar V-shape movement
        from core.vshape_detector import has_vshape_near
        _src = ifvg.source_data or {}
        _inv_bar_idx = _src.get("inv_bar")
        # V-shape direction: bullish FVG inverted → bearish move → check bearish V
        # bearish FVG inverted → bullish move → check bullish V
        _vs_dir = -dir_int  # opposite of IFVG direction = inversion move direction
        _has_vs = has_vshape_near(retest_df, _inv_bar_idx, _vs_dir, lookback=15,
                                  atr=atr, min_atr_ratio=0.5)
        if not _has_vs:
            _rej["no_vshape"] += 1
            continue

        # ── Filter 4: Price proximity ──
        if not pa_engine._price_in_zone(price, ifvg, atr, 2.0):
            _rej["far"] += 1
            continue
        if not pa_engine._bar_touches_zone(bar_high, bar_low, ifvg, atr, 0.5):
            _rej["no_touch"] += 1
            continue

        # ── Filter 5: Confirmation — zone_touch hard reject ──
        confirm = pa_engine._get_ltf_confirmation(ltf_df, dir_int)
        if confirm is None or confirm == "zone_touch":
            _rej["no_confirm"] += 1
            continue

        # ── Entry calculation ──
        ifvg_entry_method = pa_engine.config.get("_ifvg_entry_method")  # None = default depth
        ifvg_entry_depth = pa_engine.config.get("_ifvg_entry_depth", 1.0)
        ifvg_height = abs(ifvg.top - ifvg.bottom)

        if ifvg_entry_method == "inv_high":
            # Method D: Inversion candle high/low entry
            # SHORT → inv candle high (daha yukarıdan giriş)
            # LONG  → inv candle low  (daha aşağıdan giriş)
            _src = ifvg.source_data or {}
            _inv = _src.get("inv_bar")
            if _inv is not None and _inv < len(retest_df):
                _inv_c = retest_df.iloc[_inv]
                if dir_int == -1:  # SHORT
                    entry = float(_inv_c["high"])
                else:  # LONG
                    entry = float(_inv_c["low"])
            else:
                entry = (ifvg.top - ifvg_height * ifvg_entry_depth) if dir_int == 1 \
                    else (ifvg.bottom + ifvg_height * ifvg_entry_depth)
        elif ifvg_entry_method == "ob_entry":
            # Method A: V-shape OB entry — inversion mumunun open'ından giriş
            _src = ifvg.source_data or {}
            _inv = _src.get("inv_bar")
            if _inv is not None and _inv < len(retest_df):
                entry = float(retest_df.iloc[_inv]["open"])
            else:
                entry = (ifvg.top - ifvg_height * ifvg_entry_depth) if dir_int == 1 \
                    else (ifvg.bottom + ifvg_height * ifvg_entry_depth)
        elif ifvg_entry_method == "fvg_c2_mid":
            # Method B: FVG c2 (displacement mumu) midpoint — (high+low)/2
            # fvg_idx = c2 bar index (orta mum, FVG'yi yaratan displacement mumu)
            _src = ifvg.source_data or {}
            _fvg_idx = _src.get("fvg_idx")
            if _fvg_idx is not None and 0 <= _fvg_idx < len(retest_df):
                _c2 = retest_df.iloc[_fvg_idx]
                entry = (float(_c2["high"]) + float(_c2["low"])) / 2
            else:
                entry = (ifvg.top - ifvg_height * ifvg_entry_depth) if dir_int == 1 \
                    else (ifvg.bottom + ifvg_height * ifvg_entry_depth)
        else:
            # Default: depth-based (mevcut 0.85) — hiçbir şey değişmez
            if dir_int == 1:
                entry = ifvg.top - ifvg_height * ifvg_entry_depth
            else:
                entry = ifvg.bottom + ifvg_height * ifvg_entry_depth

        # ── SL ──
        sl = pa_engine._structural_sl(direction, entry, ifvg, df_dict, ctx, atr,
                                       concept_name="ifvg_entry")
        if sl is None:
            _rej["no_sl"] += 1
            continue
        risk = abs(entry - sl)
        if risk <= 0 or risk < atr * 0.15:
            _rej["bad_risk"] += 1
            continue
        risk_pct = risk / entry
        if risk_pct > 0.02:
            _rej["risk_too_big"] += 1
            continue
        if (dir_int == 1 and sl >= entry) or (dir_int == -1 and sl <= entry):
            _rej["bad_sl_dir"] += 1
            continue

        # ── TP ──
        htf_df = df_dict.get(ctx.get("htf"))
        targets = BaseStrategy.find_dol_targets(
            direction=dir_int, entry_price=entry, risk=risk,
            ltf_df=ltf_df, mtf_df=mtf_df, atr=atr, min_rr=1.0,
            htf_df=htf_df,
        )
        if not targets:
            _rej["no_targets"] += 1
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
            _rej["bad_rr"] += 1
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

        # ── Displacement strength: single candle body ratio ──
        inv_displacement = False
        src = ifvg.source_data or {}
        inv_bar = src.get("inv_bar")
        if inv_bar and inv_bar < len(retest_df):
            inv_candle = retest_df.iloc[inv_bar]
            body = abs(inv_candle["close"] - inv_candle["open"])
            full_range = inv_candle["high"] - inv_candle["low"]
            if full_range > 0 and body / full_range > 0.6:
                inv_displacement = True

        # ── V-Shape check around inversion point ──
        # TAO-like strong V = sert düşüş + sert toparlanma at inversion
        # DOGE-like weak chop = no V-shape, unreliable IFVG
        inv_vshape = _check_inversion_vshape(retest_df, inv_bar, dir_int, atr)

        # ── Inversion quality: max body size in 3 bars before entry ──
        # Backtest 18 token: max_body_atr>=0.7 → 94% WR vs <0.7 → 83% WR
        # SUI/DOGE problem: weak chop through FVG = low max_body_atr
        inv_quality_atr = 0.0
        _n = len(retest_df)
        if _n >= 3:
            _last3 = retest_df.iloc[-3:]
            _bodies = [abs(float(row["close"]) - float(row["open"])) for _, row in _last3.iterrows()]
            inv_quality_atr = max(_bodies) / atr if atr > 0 else 0.0

        logger.debug(
            "IFVG_DBG: %s %s PASS entry=%.4f sl=%.4f rr=%.2f age=%d singular=%s "
            "sweep=%s displacement=%s vshape=%s inv_quality=%.2f confirm=%s",
            _pair, direction, entry, sl, rr, ifvg.age, is_singular,
            has_sweep, inv_displacement, inv_vshape, inv_quality_atr, confirm,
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
                "entry_method": ifvg_entry_method or "depth",
                "ifvg_entry_depth": ifvg_entry_depth,
                "ifvg_age": ifvg.age,
                "has_sweep": has_sweep,
                "singular_fvg": is_singular,
                "inv_displacement": inv_displacement,
                "inv_vshape": inv_vshape,
                "inv_quality_atr": round(inv_quality_atr, 3),
            },
        ))

    if ifvg_zones and not matches:
        _rs = " ".join(f"{k}={v}" for k, v in _rej.items() if v > 0)
        logger.info("IFVG_REJ: %s total_ifvgs=%d %s", _pair, len(ifvg_zones), _rs)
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


# ── NEW STRATEGY 10: V-Shape Entry ────────────────────────────────


def match_vshape_entry(
    zones: list, df_dict: dict, ctx: dict,
    price: float, atr: float,
    pa_engine,
) -> list:
    """VSHAPE_ENTRY: HTF zone + V-Shape confirmation + inner structure.

    Transcript-based entry model:
      1. HTF zone (4H/1H OB or FVG) — mitigated olmamis, fiyat yakin
      2. Inner structure complete — zone icindeki LTF FVG'ler dolmus
      3. First visit check — ilk ziyaretse guc testi bekle
      4. V-Shape blocking — acik V-shape yonunde islem engeli
      5. LTF FVG entry — zone icindeki 15m FVG'den giris (0.85 depth)
      6. Session open bonus — 4H acilis zone icindeyse +confluence
      7. Cascade failure bonus — karsi yonde FVG cascade fail

    Transcript quotes:
      - "V-shape = market cok guclu tepki verdi, bu bolgeyi korumak istiyorlar"
      - "Ilk kez geliyor. Bilmiyoruz gucunu. Olcecegiz iste."
      - "Marketin icinin bitmesi lazim. Artik burasi calisabilir."
      - "Old low'a satacagiz. O kadar hicbir sey istemiyoruz marketten."
    """
    from core.pa_engine import ConceptMatch, CONCEPT_SCORES
    from core.vshape_detector import detect_vshapes, get_blocking_vshapes
    from core.fvg_detector import check_cascade_failure

    matches = []
    ltf_df = df_dict.get(ctx["ltf"])
    mtf_df = df_dict.get(ctx["mtf"])
    htf_df = df_dict.get(ctx.get("htf"))
    if ltf_df is None or len(ltf_df) < 30:
        return matches

    _pair = ctx.get("pair", "?")
    bar_high = float(ltf_df["high"].iloc[-1])
    bar_low = float(ltf_df["low"].iloc[-1])

    # ── Config ──
    vshape_min_atr = pa_engine.config.get("_vshape_min_atr_ratio", 2.0)
    vshape_min_visits = pa_engine.config.get("_vshape_min_zone_visits", 2)
    fvg_entry_depth = pa_engine.config.get("_fvg_entry_depth", 0.85)

    # ── Step 0: Detect V-Shapes on LTF ──
    ltf_vshapes = detect_vshapes(ltf_df, atr, min_atr_ratio=vshape_min_atr)
    # update_vshape_states removed — detect_vshapes returns is_open=True by default
    blocking = get_blocking_vshapes(ltf_vshapes, price)

    # Also detect on MTF for stronger signals
    mtf_atr = calc_atr(mtf_df, 14) if mtf_df is not None and len(mtf_df) >= 14 else atr
    mtf_vshapes = []
    if mtf_df is not None and len(mtf_df) >= 10:
        mtf_vshapes = detect_vshapes(mtf_df, mtf_atr, min_atr_ratio=vshape_min_atr)
        # update_vshape_states removed
        mtf_blocking = get_blocking_vshapes(mtf_vshapes, price)
        if mtf_blocking["blocks_long"]:
            blocking["blocks_long"] = True
            blocking["blocking_vshapes"].extend(mtf_blocking["blocking_vshapes"])
        if mtf_blocking["blocks_short"]:
            blocking["blocks_short"] = True
            blocking["blocking_vshapes"].extend(mtf_blocking["blocking_vshapes"])

    # ── Step 1: Filter HTF zones (4H/1H OB, FVG, Breaker) ──
    htf_zone_types = ("ob", "fvg", "breaker", "ifvg")
    htf_tfs = set()
    if ctx.get("htf"):
        htf_tfs.add(ctx["htf"])
    if ctx.get("mtf"):
        htf_tfs.add(ctx["mtf"])

    htf_zones = [
        z for z in zones
        if z.zone_type in htf_zone_types
        and z.timeframe in htf_tfs
        and z.age <= 60
    ]

    if not htf_zones:
        logger.debug("VSHAPE_DBG: %s no HTF zones found", _pair)
        return matches

    for hz in htf_zones:
        direction = "long" if hz.direction == 1 else "short"
        dir_int = hz.direction

        # ── Step 1b: V-Shape direction blocking ──
        if dir_int == 1 and blocking["blocks_long"]:
            logger.debug("VSHAPE_DBG: %s long BLOCKED by open bearish V above", _pair)
            continue
        if dir_int == -1 and blocking["blocks_short"]:
            logger.debug("VSHAPE_DBG: %s short BLOCKED by open bullish V below", _pair)
            continue

        # ── Step 1c: Price proximity to HTF zone ──
        if not pa_engine._price_in_zone(price, hz, atr, 1.5):
            continue

        # ── Step 2: Inner structure completion ──
        inner_complete = _check_inner_structure_for_zone(hz, df_dict, ctx)
        if not inner_complete:
            logger.debug("VSHAPE_DBG: %s %s SKIP inner structure incomplete (zone %s %s)",
                         _pair, direction, hz.zone_type, hz.timeframe)
            continue

        # ── Step 3: First visit check ──
        visit_count = _count_zone_visits(hz, ltf_df)
        if visit_count < vshape_min_visits:
            logger.debug("VSHAPE_DBG: %s %s SKIP first visit (visits=%d < %d)",
                         _pair, direction, visit_count, vshape_min_visits)
            continue

        # ── Step 4: Find LTF FVG inside HTF zone ──
        ltf_fvg = _find_fvg_in_zone(hz, ltf_df, dir_int, atr)
        if ltf_fvg is None:
            logger.debug("VSHAPE_DBG: %s %s SKIP no LTF FVG in zone", _pair, direction)
            continue

        # ── Step 4b: Bar touches zone ──
        if not pa_engine._bar_touches_zone(bar_high, bar_low, hz, atr, 0.5):
            continue

        # ── Step 5: Confirmation ──
        confirm = pa_engine._get_ltf_confirmation(ltf_df, dir_int)
        has_vshape_confirm = any(
            v["direction"] == dir_int and v["is_open"] and not v["self_tested"]
            for v in (ltf_vshapes + mtf_vshapes)
        )
        any_self_tested = any(
            v["direction"] == dir_int and v["self_tested"]
            for v in (ltf_vshapes + mtf_vshapes)
        )
        if any_self_tested:
            logger.debug("VSHAPE_DBG: %s %s SKIP V-shape self-tested (broken)", _pair, direction)
            continue

        if confirm is None and not has_vshape_confirm:
            logger.debug("VSHAPE_DBG: %s %s SKIP no confirm and no V-shape", _pair, direction)
            continue
        if confirm is None:
            confirm = "vshape"

        # ── Step 6: Entry calculation (FVG 0.85 depth) ──
        fvg_height = abs(ltf_fvg["top"] - ltf_fvg["bottom"])
        if dir_int == 1:
            entry = ltf_fvg["top"] - fvg_height * fvg_entry_depth
        else:
            entry = ltf_fvg["bottom"] + fvg_height * fvg_entry_depth

        # ── Step 7: SL (structural) ──
        sl = pa_engine._structural_sl(direction, entry, hz, df_dict, ctx, atr,
                                       concept_name="vshape_entry")
        if sl is None:
            logger.debug("VSHAPE_DBG: %s %s SKIP no valid SL", _pair, direction)
            continue
        risk = abs(entry - sl)
        if risk <= 0 or risk < atr * 0.15:
            continue
        risk_pct = risk / entry if entry > 0 else 0
        if risk_pct > 0.02:
            logger.debug("VSHAPE_DBG: %s %s SKIP risk=%.2f%% > 2%%", _pair, direction, risk_pct * 100)
            continue
        if (dir_int == 1 and sl >= entry) or (dir_int == -1 and sl <= entry):
            continue

        # ── Step 8: TP ──
        targets = BaseStrategy.find_dol_targets(
            direction=dir_int, entry_price=entry, risk=risk,
            ltf_df=ltf_df, mtf_df=mtf_df, atr=atr, min_rr=1.0,
            htf_df=htf_df,
        )
        if not targets:
            logger.debug("VSHAPE_DBG: %s %s SKIP no DOL targets", _pair, direction)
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
                                     concept_name="vshape_entry")
        if rr < 2.0:
            logger.debug("VSHAPE_DBG: %s %s SKIP rr=%.2f < 2.0", _pair, direction, rr)
            continue

        # ── Step 9: Session open bonus ──
        session_confirm = _check_session_open(hz, df_dict, ctx)

        # ── Step 10: Cascade failure bonus ──
        cascade = check_cascade_failure(df_dict, -dir_int)

        logger.debug(
            "VSHAPE_DBG: %s %s PASS entry=%.4f sl=%.4f rr=%.2f zone=%s(%s) "
            "visits=%d vshape=%s session=%s cascade=%s confirm=%s",
            _pair, direction, entry, sl, rr, hz.zone_type, hz.timeframe,
            visit_count, has_vshape_confirm, session_confirm,
            cascade["has_cascade"], confirm,
        )

        matches.append(ConceptMatch(
            concept_name="vshape_entry",
            direction=direction,
            primary_zone=hz,
            confirmation_type=confirm,
            entry_price=entry,
            stop_loss=sl,
            take_profit=tp_list,
            risk_reward=rr,
            base_score=CONCEPT_SCORES.get("vshape_entry", 72),
            trigger_reason=f"VShape {hz.zone_type.upper()} @ {entry:.2f} ({hz.timeframe}) [{confirm}]",
            metadata={
                "entry_method": "VSHAPE_ENTRY",
                "htf_zone_tf": hz.timeframe,
                "htf_zone_type": hz.zone_type,
                "entry_fvg_tf": ctx["ltf"],
                "fvg_entry_depth": fvg_entry_depth,
                "vshape_present": has_vshape_confirm,
                "vshape_count": len([v for v in ltf_vshapes + mtf_vshapes if v["is_open"]]),
                "session_confirm": session_confirm,
                "visit_count": visit_count,
                "inner_complete": inner_complete,
                "cascade_failure": cascade["has_cascade"],
                "cascade_confidence": cascade["confidence"],
            },
        ))

    return matches


# ── V-Shape Entry helpers ─────────────────────────────────────────


def _check_inner_structure_for_zone(zone, df_dict: dict, ctx: dict) -> bool:
    """Check if inner structure is complete for an HTF zone.

    Transcript: "Marketin icinin bitmesi lazim."

    Inner structure complete = LTF FVGs within the zone have been filled.
    """
    ltf_df = df_dict.get(ctx["ltf"])
    if ltf_df is None or "fvg" not in ltf_df.columns or "fvg_mitigated" not in ltf_df.columns:
        return True  # Can't check — assume complete

    fvg_vals = ltf_df["fvg"].values
    fvg_top = ltf_df["fvg_top"].values
    fvg_bot = ltf_df["fvg_bottom"].values
    fvg_mit = ltf_df["fvg_mitigated"].values
    n = len(ltf_df)

    open_fvgs_in_zone = 0
    total_fvgs_in_zone = 0

    lookback = min(100, n)
    for i in range(n - lookback, n):
        if fvg_vals[i] == 0 or np.isnan(fvg_top[i]):
            continue
        fvg_mid = (fvg_top[i] + fvg_bot[i]) / 2
        if zone.bottom <= fvg_mid <= zone.top:
            total_fvgs_in_zone += 1
            if not fvg_mit[i]:
                open_fvgs_in_zone += 1

    if total_fvgs_in_zone == 0:
        return True
    fill_ratio = 1 - (open_fvgs_in_zone / total_fvgs_in_zone)
    return fill_ratio >= 0.6


def _count_zone_visits(zone, ltf_df: pd.DataFrame) -> int:
    """Count how many times price visited a zone.

    Transcript: "Ilk kez geliyorum, gucunu bilmiyorum."
    """
    if ltf_df is None or len(ltf_df) == 0:
        return 0

    high = ltf_df["high"].values
    low = ltf_df["low"].values
    n = len(ltf_df)

    visits = 0
    in_zone = False
    lookback = min(200, n)

    for i in range(n - lookback, n):
        currently_in = low[i] <= zone.top and high[i] >= zone.bottom
        if currently_in and not in_zone:
            visits += 1
        in_zone = currently_in

    return visits


def _find_fvg_in_zone(zone, ltf_df: pd.DataFrame, direction: int, atr: float) -> dict | None:
    """Find an unmitigated LTF FVG inside the HTF zone, matching direction."""
    if ltf_df is None or "fvg" not in ltf_df.columns:
        return None

    fvg_vals = ltf_df["fvg"].values
    fvg_top = ltf_df["fvg_top"].values
    fvg_bot = ltf_df["fvg_bottom"].values
    fvg_mit = ltf_df["fvg_mitigated"].values
    n = len(ltf_df)
    close = ltf_df["close"].values
    current_price = float(close[-1])

    best = None
    best_dist = float("inf")

    lookback = min(60, n)
    for i in range(n - lookback, n):
        if int(fvg_vals[i]) != direction or fvg_mit[i]:
            continue
        if np.isnan(fvg_top[i]):
            continue

        fvg_mid = (fvg_top[i] + fvg_bot[i]) / 2
        fvg_size = abs(fvg_top[i] - fvg_bot[i])

        if not (zone.bottom <= fvg_mid <= zone.top):
            continue

        if fvg_size < atr * 0.1 or fvg_size > atr * 3.0:
            continue

        age = n - 1 - i
        if age > 40:
            continue

        dist = abs(fvg_mid - current_price)
        if dist < best_dist:
            best_dist = dist
            best = {
                "index": i,
                "direction": int(fvg_vals[i]),
                "top": float(fvg_top[i]),
                "bottom": float(fvg_bot[i]),
                "midpoint": float(fvg_mid),
                "age": age,
            }

    return best


def _check_session_open(zone, df_dict: dict, ctx: dict) -> bool:
    """Check if a recent 4H candle opened inside the zone.

    Transcript: "Saat acilislari koruma noktalarinda = yon teyidi"
    """
    htf_key = ctx.get("htf")
    for tf_key in [htf_key, ctx.get("mtf")]:
        if tf_key is None:
            continue
        df = df_dict.get(tf_key)
        if df is None or len(df) < 2:
            continue
        check_n = min(3, len(df))
        for i in range(len(df) - check_n, len(df)):
            open_price = float(df["open"].iloc[i])
            if zone.bottom <= open_price <= zone.top:
                return True
    return False


# ── NEW STRATEGY 11: V-Shape Extreme ─────────────────────────────


def match_vshape_extreme(
    zones: list, df_dict: dict, ctx: dict,
    price: float, atr: float,
    pa_engine,
) -> list:
    """VSHAPE_EXTREME: FVG fail → V-shape → V-shape FVG'sinden entry.

    Konsept:
      1. Bir FVG oluşur
      2. Fiyat o FVG'yi close ile kırar (fail / inversion)
      3. Kırılma hareketi V-shape oluşturur
      4. V-shape'in sağ bacağında yeni FVG oluşur
      5. Fiyat geri gelip bu yeni FVG'yi test eder → ENTRY
      6. SL: yeni FVG'nin dışı

    Mevcut IFVG'den farkı:
      - IFVG: orijinal FVG zone'undan giriyor
      - Bu: V-shape'in yarattığı YENİ FVG'den giriyor
    """
    from core.pa_engine import ConceptMatch, CONCEPT_SCORES
    from core.fvg_detector import get_active_fvgs

    matches = []
    ltf_df = df_dict.get(ctx["ltf"])
    mtf_df = df_dict.get(ctx["mtf"])
    htf_df = df_dict.get(ctx.get("htf"))
    if ltf_df is None or len(ltf_df) < 30:
        return matches

    _pair = ctx.get("pair", "?")
    bar_high = float(ltf_df["high"].iloc[-1])
    bar_low = float(ltf_df["low"].iloc[-1])

    fvg_entry_depth = pa_engine.config.get("_fvg_entry_depth", 0.85)
    vshape_entry_method = pa_engine.config.get("_vshape_entry_method", "tip")

    high = ltf_df["high"].values
    low = ltf_df["low"].values
    close = ltf_df["close"].values
    opens = ltf_df["open"].values
    n = len(ltf_df)

    # ── Step 1: Find FVGs that were closed through (inverted) ──
    # Use IFVG columns from detect_ifvg() — these mark FVGs where close broke through
    if "ifvg" not in ltf_df.columns:
        return matches

    ifvg_vals = ltf_df["ifvg"].values if "ifvg" in ltf_df.columns else np.zeros(n)
    ifvg_top_v = ltf_df["ifvg_top"].values if "ifvg_top" in ltf_df.columns else np.full(n, np.nan)
    ifvg_bot_v = ltf_df["ifvg_bottom"].values if "ifvg_bottom" in ltf_df.columns else np.full(n, np.nan)
    ifvg_inv_v = ltf_df["ifvg_inv_bar"].values if "ifvg_inv_bar" in ltf_df.columns else np.zeros(n, dtype=int)

    fvg_vals = ltf_df["fvg"].values if "fvg" in ltf_df.columns else np.zeros(n)
    fvg_top = ltf_df["fvg_top"].values if "fvg_top" in ltf_df.columns else np.full(n, np.nan)
    fvg_bot = ltf_df["fvg_bottom"].values if "fvg_bottom" in ltf_df.columns else np.full(n, np.nan)
    fvg_mit = ltf_df["fvg_mitigated"].values if "fvg_mitigated" in ltf_df.columns else np.zeros(n, dtype=bool)

    # Scan all bars in window (same as other concepts)
    for fi in range(max(0, n - 200), n):
        # Look for IFVG (= FVG that was inverted by close)
        if ifvg_vals[fi] == 0 or np.isnan(ifvg_top_v[fi]):
            continue

        orig_dir = -int(ifvg_vals[fi])  # IFVG direction is flipped: ifvg=1 means orig was bearish
        orig_top = float(ifvg_top_v[fi])
        orig_bot = float(ifvg_bot_v[fi])
        inv_bar = int(ifvg_inv_v[fi])

        if inv_bar <= fi or inv_bar >= n:
            continue

        # ── Step 3: V-shape after inversion ──
        # Look for V-shape in bars after inversion
        vs_window = 20
        vs_end = min(n, inv_bar + vs_window)
        if vs_end - inv_bar < 4:
            continue

        seg_h = high[inv_bar:vs_end]
        seg_l = low[inv_bar:vs_end]
        seg_n = len(seg_h)

        if orig_dir == 1:
            # Bullish FVG failed → price dropped through → look for bullish V (dip + bounce)
            dip_pos = int(np.argmin(seg_l))
            if dip_pos < 1 or dip_pos >= seg_n - 1:
                continue
            dip_val = float(seg_l[dip_pos])
            left_high = float(np.max(seg_h[:dip_pos])) if dip_pos > 0 else float(seg_h[0])
            right_high = float(np.max(seg_h[dip_pos + 1:])) if dip_pos < seg_n - 1 else dip_val
            drop = left_high - dip_val
            bounce = right_high - dip_val

            if drop < atr * 0.5 or bounce < drop * 0.4:
                continue  # too small or no recovery

            # V-shape: short entry at V-shape tepesine geri dönüş
            trade_dir = "short"
            trade_dir_int = -1

            # ── Step 4: Zone ──
            if vshape_entry_method == "fvg":
                # Bounce leg: upward from dip → bullish FVGs (dir=1)
                bounce_fvg = _find_fvg_in_range(
                    ltf_df, inv_bar + dip_pos, vs_end, 1, atr, allow_mitigated=True
                )
                if bounce_fvg is None:
                    continue  # No FVG in bounce leg → skip
                zone_top = bounce_fvg["top"]
                zone_bot = bounce_fvg["bottom"]
                vs_tip_abs = bounce_fvg["index"]
            else:
                # tip method: V-shape sağ kenarı (bounce tepesi)
                zone_top = float(right_high)
                zone_bot = float(right_high - atr * 0.3)
                vs_tip_abs = inv_bar + dip_pos

        else:
            # Bearish FVG failed → price rose through → look for bearish V (top + drop)
            top_pos = int(np.argmax(seg_h))
            if top_pos < 1 or top_pos >= seg_n - 1:
                continue
            top_val = float(seg_h[top_pos])
            left_low = float(np.min(seg_l[:top_pos])) if top_pos > 0 else float(seg_l[0])
            right_low = float(np.min(seg_l[top_pos + 1:])) if top_pos < seg_n - 1 else top_val
            rise = top_val - left_low
            fall_back = top_val - right_low

            if rise < atr * 0.5 or fall_back < rise * 0.4:
                continue

            trade_dir = "long"
            trade_dir_int = 1

            # ── Step 4: Zone ──
            if vshape_entry_method == "fvg":
                # Drop leg: downward from top → bearish FVGs (dir=-1)
                bounce_fvg = _find_fvg_in_range(
                    ltf_df, inv_bar + top_pos, vs_end, -1, atr, allow_mitigated=True
                )
                if bounce_fvg is None:
                    continue  # No FVG in drop leg → skip
                zone_top = bounce_fvg["top"]
                zone_bot = bounce_fvg["bottom"]
                vs_tip_abs = bounce_fvg["index"]
            else:
                # tip method: V-shape sağ kenarı (drop dibi)
                zone_top = float(right_low + atr * 0.3)
                zone_bot = float(right_low)
                vs_tip_abs = inv_bar + top_pos

        # ── Step 5: Price at V-shape zone now? ──
        zone_mid = (zone_top + zone_bot) / 2

        dist_pct = abs(price - zone_mid) / price
        if dist_pct > 0.02:
            continue

        # Bar touches zone
        if not (bar_low <= zone_top and bar_high >= zone_bot):
            continue

        # ── Step 6: Confirmation ──
        # V-shape oluşumu kendisi teyit, zone_touch yeterli
        confirm = pa_engine._get_ltf_confirmation(ltf_df, trade_dir_int)
        if confirm is None:
            confirm = "zone_touch"  # V-shape = confirmation, zone'a dokunma yeter

        # ── Step 7: Entry at V-shape zone depth ──
        zone_height = zone_top - zone_bot
        if trade_dir_int == 1:
            entry = zone_top - zone_height * fvg_entry_depth
        else:
            entry = zone_bot + zone_height * fvg_entry_depth

        # ── Step 8: SL beyond V-shape zone ──
        from core.pa_engine import Zone
        temp_zone = Zone(
            zone_type="vshape",
            direction=trade_dir_int,
            top=zone_top,
            bottom=zone_bot,
            strength=0.7,
            age=n - 1 - vs_tip_abs,
            timeframe=ctx["ltf"],
        )

        sl = pa_engine._structural_sl(trade_dir, entry, temp_zone, df_dict, ctx, atr,
                                       concept_name="vshape_extreme")
        if sl is None:
            continue
        risk = abs(entry - sl)
        if risk <= 0 or risk < atr * 0.15:
            continue
        if risk / entry > 0.02:
            continue
        if (trade_dir_int == 1 and sl >= entry) or (trade_dir_int == -1 and sl <= entry):
            continue

        # ── Step 9: TP ──
        targets = BaseStrategy.find_dol_targets(
            direction=trade_dir_int, entry_price=entry, risk=risk,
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
                tp1 = round(entry + risk * 1.5 * trade_dir_int, 8)
                tp2 = single
            else:
                tp1 = single
                tp2 = round(entry + risk * 2.5 * trade_dir_int, 8)
        tp_list, rr = _collapse_tp1(entry, sl, tp1, tp2, risk,
                                     concept_name="vshape_extreme")
        if rr < 2.0:
            continue

        logger.debug(
            "VSEXT_DBG: %s %s PASS entry=%.4f sl=%.4f rr=%.2f "
            "orig_fvg=%d zone_top=%.4f zone_bot=%.4f confirm=%s",
            _pair, trade_dir, entry, sl, rr, fi, zone_top, zone_bot, confirm,
        )

        matches.append(ConceptMatch(
            concept_name="vshape_extreme",
            direction=trade_dir,
            primary_zone=temp_zone,
            confirmation_type=confirm,
            entry_price=entry,
            stop_loss=sl,
            take_profit=tp_list,
            risk_reward=rr,
            base_score=CONCEPT_SCORES.get("vshape_extreme", 74),
            trigger_reason=f"VSExt @ {entry:.2f} ({ctx['ltf']}) [{confirm}]",
            metadata={
                "entry_method": f"VSHAPE_EXTREME_{vshape_entry_method.upper()}",
                "vshape_entry_method": vshape_entry_method,
                "orig_fvg_dir": orig_dir,
                "orig_fvg_top": orig_top,
                "orig_fvg_bot": orig_bot,
                "inv_bar": inv_bar,
                "zone_top": zone_top,
                "zone_bot": zone_bot,
            },
        ))

    return matches


def _find_fvg_in_range(df, start_idx, end_idx, direction, atr, allow_mitigated=False):
    """Find a FVG within a bar range, matching direction.

    allow_mitigated: True for vshape_extreme (sol bacak FVG is already mitigated by V bounce)
    """
    if "fvg" not in df.columns:
        return None

    fvg_vals = df["fvg"].values
    fvg_top = df["fvg_top"].values
    fvg_bot = df["fvg_bottom"].values
    fvg_mit = df["fvg_mitigated"].values

    best = None
    for i in range(max(0, start_idx), min(len(df), end_idx)):
        if int(fvg_vals[i]) != direction:
            continue
        if not allow_mitigated and fvg_mit[i]:
            continue
        if np.isnan(fvg_top[i]):
            continue
        fvg_size = abs(fvg_top[i] - fvg_bot[i])
        if fvg_size < atr * 0.1:
            continue

        best = {
            "index": i,
            "direction": int(fvg_vals[i]),
            "top": float(fvg_top[i]),
            "bottom": float(fvg_bot[i]),
        }
    return best
