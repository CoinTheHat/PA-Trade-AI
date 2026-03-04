"""
PA Strategy: Pullback + Confirmation Candle

PA-first trend continuation model:
- HTF trend defines direction
- Price pulls back into nearby zone (OB/FVG/swing)
- LTF confirmation candle (pin bar / engulfing) triggers entry
"""

from typing import Optional

import pandas as pd

from strategies.base_strategy import BaseStrategy, EntrySetup, calc_atr
from core import fvg_detector, order_block, market_structure
from core.utils import get_logger

logger = get_logger(__name__)

BASE_CONFIDENCE = 70


def _pinbar_direction(row: pd.Series) -> int:
    body = abs(float(row["close"]) - float(row["open"]))
    high = float(row["high"])
    low = float(row["low"])
    total = max(1e-12, high - low)
    upper_wick = high - max(float(row["open"]), float(row["close"]))
    lower_wick = min(float(row["open"]), float(row["close"])) - low

    # Directional pin bar with meaningful wick/body structure
    if lower_wick / total >= 0.45 and lower_wick > body * 1.8:
        return 1
    if upper_wick / total >= 0.45 and upper_wick > body * 1.8:
        return -1
    return 0


def _engulfing_direction(prev_row: pd.Series, row: pd.Series) -> int:
    po, pc = float(prev_row["open"]), float(prev_row["close"])
    o, c = float(row["open"]), float(row["close"])
    prev_body_low, prev_body_high = min(po, pc), max(po, pc)
    body_low, body_high = min(o, c), max(o, c)

    # Bullish engulfing
    if c > o and pc < po and body_low <= prev_body_low and body_high >= prev_body_high:
        return 1
    # Bearish engulfing
    if c < o and pc > po and body_low <= prev_body_low and body_high >= prev_body_high:
        return -1
    return 0


class PaPullbackConfirmation(BaseStrategy):
    name = "PaPullbackConfirmation"
    version = "1.0.0"
    required_timeframes = ["15m", "1h", "4h"]

    def get_config(self) -> dict:
        return {
            "min_rr": 1.8,          # final TP threshold
            "min_rr_tp1": 1.0,      # first TP must at least pay 1R
            "max_zone_dist_pct": 2.5,
            "max_zone_dist_atr": 1.6,
            "ob_lookback": 80,
            "fvg_lookback": 40,
            "swing_lookback": 50,
        }

    def analyze(self, df_dict: dict[str, pd.DataFrame], config: dict) -> Optional[dict]:
        tf = config.get("timeframes", {})
        htf_df = df_dict.get(tf.get("htf", "4h"))
        mtf_df = df_dict.get(tf.get("mtf", "1h"))
        ltf_df = df_dict.get(tf.get("ltf", "15m"))
        if htf_df is None or mtf_df is None or ltf_df is None or len(ltf_df) < 5:
            return None

        htf_trend = int(htf_df["trend"].iloc[-1]) if "trend" in htf_df.columns else 0
        if htf_trend == 0:
            if "bos" in htf_df.columns:
                bos_mask = htf_df["bos"] != 0
                if bos_mask.any():
                    htf_trend = int(htf_df.loc[bos_mask, "bos"].iloc[-1])
        if htf_trend == 0:
            return self._no_setup("HTF net yon vermiyor (range/belirsiz)")
            
        effective_trend = htf_trend
        mtf_trend = int(mtf_df["trend"].iloc[-1]) if "trend" in mtf_df.columns else 0
        ltf_trend = int(ltf_df["trend"].iloc[-1]) if "trend" in ltf_df.columns else 0

        # Reject only if both lower TFs are actively opposite (allow one to range)
        if mtf_trend == -effective_trend and ltf_trend == -effective_trend:
            return self._no_setup("MTF+LTF ters trend")

        current_price = float(ltf_df["close"].iloc[-1])
        atr = calc_atr(ltf_df)
        cfg = self.get_config()
        atr_pct = (atr / current_price * 100) if atr > 0 and current_price > 0 else 0.0
        max_dist_pct = max(cfg["max_zone_dist_pct"], atr_pct * cfg["max_zone_dist_atr"])

        candidates: list[dict] = []

        # OB candidates (LTF + MTF)
        for tf_name, source_df, source_label in (
            ("ltf", ltf_df, "OB-LTF"),
            ("mtf", mtf_df, "OB-MTF"),
        ):
            try:
                obs = order_block.get_active_obs(source_df, lookback=cfg["ob_lookback"])
            except Exception:
                obs = []
            for ob in obs:
                if ob["direction"] != effective_trend:
                    continue
                mid = (ob["top"] + ob["bottom"]) / 2
                dist_pct = abs(mid - current_price) / max(current_price, 1e-12) * 100
                if dist_pct > max_dist_pct:
                    continue
                score = 55 + ob.get("strength", 0.0) * 25 - min(20, dist_pct * 4) - min(10, ob.get("age", 0) * 0.2)
                candidates.append({
                    "type": "ob",
                    "source": source_label,
                    "tf": tf_name,
                    "top": float(ob["top"]),
                    "bottom": float(ob["bottom"]),
                    "midpoint": float(mid),
                    "distance_pct": dist_pct,
                    "score": score,
                    "strength": float(ob.get("strength", 0.0)),
                })

        # FVG candidates (LTF primary)
        try:
            fvgs = fvg_detector.get_active_fvgs(ltf_df, lookback=cfg["fvg_lookback"])
        except Exception:
            fvgs = []
        for fvg in fvgs:
            if fvg["direction"] != effective_trend:
                continue
            dist_pct = abs(fvg["midpoint"] - current_price) / max(current_price, 1e-12) * 100
            if dist_pct > max_dist_pct:
                continue
            score = 50 + min(18, fvg.get("gap_pct", 0.0) * 120) - min(20, dist_pct * 4) - min(8, fvg.get("age", 0) * 0.2)
            candidates.append({
                "type": "fvg",
                "source": "FVG-LTF",
                "tf": "ltf",
                "top": float(fvg["top"]),
                "bottom": float(fvg["bottom"]),
                "midpoint": float(fvg["midpoint"]),
                "distance_pct": dist_pct,
                "score": score,
                "strength": float(fvg.get("gap_pct", 0.0)),
            })

        # Swing pullback candidate (fallback)
        swings = market_structure.get_swing_levels(mtf_df, lookback=cfg["swing_lookback"])
        if effective_trend == 1:
            swing_candidates = [p for _, p in swings.get("swing_lows", []) if p < current_price]
            if swing_candidates:
                level = max(swing_candidates)
                dist_pct = abs(level - current_price) / max(current_price, 1e-12) * 100
                if dist_pct <= max_dist_pct:
                    candidates.append({
                        "type": "swing",
                        "source": "Swing-MTF",
                        "tf": "mtf",
                        "top": float(level),
                        "bottom": float(level),
                        "midpoint": float(level),
                        "distance_pct": dist_pct,
                        "score": 42 - min(18, dist_pct * 5),
                        "strength": 0.4,
                    })
        else:
            swing_candidates = [p for _, p in swings.get("swing_highs", []) if p > current_price]
            if swing_candidates:
                level = min(swing_candidates)
                dist_pct = abs(level - current_price) / max(current_price, 1e-12) * 100
                if dist_pct <= max_dist_pct:
                    candidates.append({
                        "type": "swing",
                        "source": "Swing-MTF",
                        "tf": "mtf",
                        "top": float(level),
                        "bottom": float(level),
                        "midpoint": float(level),
                        "distance_pct": dist_pct,
                        "score": 42 - min(18, dist_pct * 5),
                        "strength": 0.4,
                    })

        if not candidates:
            return self._no_setup("Yakin PA zone yok")

        # LTF confirmation (last candle or last 2-candle pattern)
        last = ltf_df.iloc[-1]
        prev = ltf_df.iloc[-2]
        pin_dir = _pinbar_direction(last)
        engulf_dir = _engulfing_direction(prev, last)
        conf_dir = pin_dir if pin_dir != 0 else engulf_dir
        conf_type = "pinbar" if pin_dir != 0 else ("engulfing" if engulf_dir != 0 else "")
        if conf_dir != effective_trend:
            return self._no_setup("LTF confirmation candle yok")

        # Reward confluence and sort
        for c in candidates:
            if (mtf_trend == effective_trend):
                c["score"] += 5
            if (ltf_trend == effective_trend):
                c["score"] += 4
            if c["distance_pct"] <= max(0.35, atr_pct * 0.8):
                c["score"] += 4
        candidates.sort(key=lambda x: x["score"], reverse=True)
        best = candidates[0]

        in_kz = bool(ltf_df["in_kill_zone"].iloc[-1]) if "in_kill_zone" in ltf_df.columns else False
        kz_name = str(ltf_df["kill_zone"].iloc[-1]) if "kill_zone" in ltf_df.columns else ""

        return {
            "setup_valid": True,
            "setup_direction": effective_trend,
            "htf_trend": effective_trend,
            "mtf_trend": mtf_trend,
            "ltf_trend": ltf_trend,
            "zone": best,
            "zone_candidates": len(candidates),
            "confirmation_type": conf_type,
            "confirmation_candle": {
                "close": float(last["close"]),
                "high": float(last["high"]),
                "low": float(last["low"]),
            },
            "atr": atr,
            "in_kill_zone": in_kz,
            "kill_zone_name": kz_name,
        }

    def get_entry(self, df_dict: dict[str, pd.DataFrame], analysis: dict) -> Optional[EntrySetup]:
        if not analysis or not analysis.get("setup_valid"):
            return None

        direction = analysis["setup_direction"]
        zone = analysis["zone"]
        cfg = self.get_config()
        candle = analysis["confirmation_candle"]

        ltf_df = self._get_tf_by_role(df_dict, "ltf")
        mtf_df = self._get_tf_by_role(df_dict, "mtf")
        if ltf_df is None:
            return None
        if mtf_df is None:
            mtf_df = ltf_df
        atr = calc_atr(ltf_df)
        if atr <= 0:
            return None
        buf = atr * 0.15

        # ── Entry: onay mumu close fiyatı, market order ──
        entry_price = candle["close"]

        # ── SL: zone sınırı vs onay mumu extremi — hangisi daha koruyucuysa ──
        if direction == 1:
            # Long: SL = min(zone_bottom, candle_low) - buffer
            invalidation = min(float(zone["bottom"]), candle["low"])
            stop_loss = invalidation - buf
        else:
            # Short: SL = max(zone_top, candle_high) + buffer
            invalidation = max(float(zone["top"]), candle["high"])
            stop_loss = invalidation + buf

        risk = abs(entry_price - stop_loss)
        if risk <= 0 or risk / entry_price > 0.08:
            return None

        # ── TP: DOL-based targets (ICT/SMC) ──
        from core.risk_manager import calculate_rr
        targets = self.find_dol_targets(
            direction=direction,
            entry_price=entry_price,
            risk=risk,
            ltf_df=ltf_df,
            mtf_df=mtf_df,
            atr=atr,
            min_rr=cfg["min_rr_tp1"],
        )
        tp1 = targets[0]
        tp2 = targets[1] if len(targets) > 1 else (
            entry_price + risk * 3.0 if direction == 1 else entry_price - risk * 3.0
        )

        rr_tp1 = calculate_rr(entry_price, stop_loss, tp1)
        rr_final = calculate_rr(entry_price, stop_loss, tp2)
        if rr_tp1 < cfg["min_rr_tp1"] or rr_final < cfg["min_rr"]:
            return None

        dir_str = "long" if direction == 1 else "short"
        return EntrySetup(
            direction=dir_str,
            entry_price=round(entry_price, 8),
            entry_type="market",
            stop_loss=round(stop_loss, 8),
            take_profit=[round(tp1, 8), round(tp2, 8)],
            trigger_reason=f"PA Pullback ({zone['source']} + {analysis['confirmation_type']})",
            metadata={
                "strategy": "pa_pullback_confirmation",
                "base_confidence": BASE_CONFIDENCE,
                "entry_source": zone["source"],
                "zone_score": round(zone["score"], 1),
                "zone_candidates": analysis.get("zone_candidates", 1),
                "rr_tp1": round(rr_tp1, 2),
                "rr_final": round(rr_final, 2),
                "in_kill_zone": analysis.get("in_kill_zone", False),
                "kill_zone_name": analysis.get("kill_zone_name", ""),
            },
        )

    def get_exit(self, df_dict, position, analysis) -> Optional[dict]:
        mtf_df = self._get_tf_by_role(df_dict, "mtf")
        if mtf_df is None:
            return None
        direction = position.get("direction", "long")
        dir_int = 1 if direction == "long" else -1
        for col in ("bos", "choch"):
            if col in mtf_df.columns:
                recent = mtf_df[col].iloc[-5:]
                if any(int(v) == -dir_int for v in recent.values if int(v) != 0):
                    return {"action": "close", "reason": f"Ters {col.upper()} on MTF"}
        return None

    def get_status(self, df_dict: dict, config: dict) -> str:
        result = self.analyze(df_dict, config)
        if result and result.get("setup_valid"):
            d = "LONG" if result["setup_direction"] == 1 else "SHORT"
            z = result["zone"]["source"]
            c = result.get("confirmation_type", "confirm")
            return f"✅ {d} PA Pullback ({z}, {c})"
        if result and result.get("_status"):
            return f"⏳ {result['_status']}"
        return "⏳ PA pullback aranıyor"

    def _no_setup(self, status: str) -> dict:
        return {"setup_valid": False, "_status": status}
