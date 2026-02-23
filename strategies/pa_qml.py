"""
PA Strategy: QML (Quasimodo Level)

Approximate Quasimodo structure:
- Bearish: swing highs form head (HH) then lower high, price retests left-shoulder zone
- Bullish: swing lows form head (LL) then higher low, price retests left-shoulder zone
"""

from typing import Optional

import pandas as pd

from strategies.base_strategy import BaseStrategy, EntrySetup, calc_atr
from core import fvg_detector, market_structure
from core.utils import get_logger

logger = get_logger(__name__)

BASE_CONFIDENCE = 76


class PaQml(BaseStrategy):
    name = "PaQml"
    version = "1.0.0"
    required_timeframes = ["15m", "1h", "4h"]

    def get_config(self) -> dict:
        return {
            "min_rr": 2.0,
            "min_rr_tp1": 1.0,
            "swing_lookback": 120,
            "qml_proximity_pct": 2.0,
            "qml_proximity_atr": 1.6,
            "fvg_lookback": 30,
        }

    def analyze(self, df_dict: dict[str, pd.DataFrame], config: dict) -> Optional[dict]:
        tf = config.get("timeframes", {})
        htf_df = df_dict.get(tf.get("htf", "4h"))
        mtf_df = df_dict.get(tf.get("mtf", "1h"))
        ltf_df = df_dict.get(tf.get("ltf", "15m"))
        if htf_df is None or mtf_df is None or ltf_df is None:
            return None

        htf_trend = int(htf_df["trend"].iloc[-1]) if "trend" in htf_df.columns else 0
        # QML is a reversal pattern — HTF trend does NOT need to match direction.
        # We only need *some* directional context to know which side is being reversed.

        cfg = self.get_config()
        swings = market_structure.get_swing_levels(mtf_df, lookback=cfg["swing_lookback"])
        highs = swings.get("swing_highs", [])
        lows = swings.get("swing_lows", [])
        if len(highs) < 3 and len(lows) < 3:
            return self._no_setup("QML icin swing az")

        current_price = float(ltf_df["close"].iloc[-1])
        atr = calc_atr(ltf_df)
        max_dist_pct = max(
            cfg["qml_proximity_pct"],
            (atr / current_price * 100) * cfg["qml_proximity_atr"] if atr > 0 else 0.0,
        )

        candidate = None

        # Bearish QML: h1 < h2 and h3 < h2 ; retest around h1 (left shoulder)
        if len(highs) >= 3:
            (_, h1), (_, h2), (_, h3) = highs[-3], highs[-2], highs[-1]
            if h2 > h1 and h3 < h2:
                qml_level = float(h1)
                dist_pct = abs(qml_level - current_price) / max(current_price, 1e-12) * 100
                if dist_pct <= max_dist_pct:
                    candidate = {
                        "direction": -1,
                        "qml_level": qml_level,
                        "head_level": float(h2),
                        "confirmation_swing": float(h3),
                        "dist_pct": dist_pct,
                        "pattern": "bearish_qml",
                    }

        # Bullish QML: l1 > l2 and l3 > l2 ; retest around l1
        if candidate is None and len(lows) >= 3:
            (_, l1), (_, l2), (_, l3) = lows[-3], lows[-2], lows[-1]
            if l2 < l1 and l3 > l2:
                qml_level = float(l1)
                dist_pct = abs(qml_level - current_price) / max(current_price, 1e-12) * 100
                if dist_pct <= max_dist_pct:
                    candidate = {
                        "direction": 1,
                        "qml_level": qml_level,
                        "head_level": float(l2),
                        "confirmation_swing": float(l3),
                        "dist_pct": dist_pct,
                        "pattern": "bullish_qml",
                    }

        if candidate is None:
            return self._no_setup("QML pattern/proximity yok")

        # QML is a reversal — HTF trend can be opposite (that's what we're reversing).
        # Require at least MTF or LTF structural shift (CHoCH/BOS) as evidence of reversal.
        mtf_trend = int(mtf_df["trend"].iloc[-1]) if "trend" in mtf_df.columns else 0
        ltf_trend = int(ltf_df["trend"].iloc[-1]) if "trend" in ltf_df.columns else 0

        # Structural confirmation: need CHoCH or BOS on MTF *or* LTF
        mtf_confirmed = False
        ltf_confirmed = False
        conf_type = ""
        for col in ("choch", "bos"):
            if col in mtf_df.columns and (mtf_df[col].iloc[-6:] == candidate["direction"]).any():
                mtf_confirmed = True
                conf_type = f"mtf_{col}"
            if col in ltf_df.columns and (ltf_df[col].iloc[-6:] == candidate["direction"]).any():
                ltf_confirmed = True
                if not conf_type:
                    conf_type = f"ltf_{col}"

        if not mtf_confirmed and not ltf_confirmed:
            return self._no_setup("QML var ama MTF/LTF structure confirm yok")

        # Extra safety: if HTF trend is against AND MTF hasn't shifted, skip
        if htf_trend == -candidate["direction"] and not mtf_confirmed:
            return self._no_setup("QML var ama HTF ters ve MTF shift yok")

        # Optional FVG refinement near QML level
        best_fvg = None
        try:
            fvgs = fvg_detector.get_active_fvgs(ltf_df, lookback=cfg["fvg_lookback"])
            aligned = [f for f in fvgs if f["direction"] == candidate["direction"]]
            if aligned:
                aligned.sort(key=lambda f: abs(float(f["midpoint"]) - candidate["qml_level"]))
                near = aligned[0]
                if abs(float(near["midpoint"]) - candidate["qml_level"]) / max(current_price, 1e-12) * 100 <= max_dist_pct:
                    best_fvg = near
        except Exception:
            pass

        in_kz = bool(ltf_df["in_kill_zone"].iloc[-1]) if "in_kill_zone" in ltf_df.columns else False
        kz_name = str(ltf_df["kill_zone"].iloc[-1]) if "kill_zone" in ltf_df.columns else ""

        return {
            "setup_valid": True,
            "setup_direction": candidate["direction"],
            "pattern": candidate["pattern"],
            "qml_level": candidate["qml_level"],
            "head_level": candidate["head_level"],
            "dist_pct": candidate["dist_pct"],
            "mtf_trend": mtf_trend,
            "ltf_trend": ltf_trend,
            "confirmation_type": conf_type,
            "best_fvg": best_fvg,
            "in_kill_zone": in_kz,
            "kill_zone_name": kz_name,
        }

    def get_entry(self, df_dict: dict[str, pd.DataFrame], analysis: dict) -> Optional[EntrySetup]:
        if not analysis or not analysis.get("setup_valid"):
            return None
        direction = int(analysis["setup_direction"])
        ltf_df = self._get_tf_by_role(df_dict, "ltf")
        mtf_df = self._get_tf_by_role(df_dict, "mtf")
        if ltf_df is None:
            return None
        if mtf_df is None:
            mtf_df = ltf_df
        current_price = float(ltf_df["close"].iloc[-1])

        fvg = analysis.get("best_fvg")
        if fvg:
            entry_price = float(fvg["midpoint"])
            entry_type = "limit"
        else:
            entry_price = float(analysis["qml_level"])
            entry_type = "limit" if abs(entry_price - current_price) / max(current_price, 1e-12) * 100 < 1.0 else "market"

        atr = calc_atr(ltf_df)
        # Head is invalidation anchor for QML
        ref_level = float(analysis["head_level"])
        result = self.calc_structural_sl_tp(direction, entry_price, ref_level, ltf_df, mtf_df, atr)
        if result is None:
            return None
        stop_loss, tp1, tp2 = result

        from core.risk_manager import calculate_rr
        cfg = self.get_config()
        rr_tp1 = calculate_rr(entry_price, stop_loss, tp1)
        rr_final = calculate_rr(entry_price, stop_loss, tp2)
        if rr_tp1 < cfg["min_rr_tp1"] or rr_final < cfg["min_rr"]:
            return None

        dir_str = "long" if direction == 1 else "short"
        return EntrySetup(
            direction=dir_str,
            entry_price=round(entry_price, 8),
            entry_type=entry_type,
            stop_loss=round(stop_loss, 8),
            take_profit=[round(tp1, 8), round(tp2, 8)],
            trigger_reason=f"PA QML ({analysis['pattern']}, {analysis['confirmation_type']})",
            metadata={
                "strategy": "pa_qml",
                "base_confidence": BASE_CONFIDENCE,
                "pattern": analysis["pattern"],
                "qml_dist_pct": round(float(analysis.get("dist_pct", 0.0)), 2),
                "fvg_refined_entry": bool(fvg),
                "rr_tp1": round(rr_tp1, 2),
                "rr_final": round(rr_final, 2),
                "in_kill_zone": analysis.get("in_kill_zone", False),
                "kill_zone_name": analysis.get("kill_zone_name", ""),
            },
        )

    def get_exit(self, df_dict, position, analysis) -> Optional[dict]:
        ltf_df = self._get_tf_by_role(df_dict, "ltf")
        if ltf_df is None:
            return None
        direction = position.get("direction", "long")
        dir_int = 1 if direction == "long" else -1
        for col in ("choch", "bos"):
            if col in ltf_df.columns and any(int(v) == -dir_int for v in ltf_df[col].iloc[-5:].values if int(v) != 0):
                return {"action": "close", "reason": f"Ters {col.upper()}"}
        return None

    def get_status(self, df_dict: dict, config: dict) -> str:
        result = self.analyze(df_dict, config)
        if result and result.get("setup_valid"):
            d = "LONG" if result["setup_direction"] == 1 else "SHORT"
            return f"✅ {d} QML ({result.get('pattern', '')})"
        if result and result.get("_status"):
            return f"⏳ {result['_status']}"
        return "⏳ QML aranıyor"

    def _no_setup(self, status: str) -> dict:
        return {"setup_valid": False, "_status": status}
