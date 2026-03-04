"""
PA Strategy: QML (Quasimodo Level)

Bearish QML: L -> H -> HL -> HH -> LL -> LH  (entry SHORT at LH)
Bullish QML: H -> L -> H -> LL -> HH -> HL   (entry LONG at HL)
"""

from typing import Optional

import pandas as pd

from strategies.base_strategy import BaseStrategy, EntrySetup, calc_atr
from core import fvg_detector, market_structure, structure_patterns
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

        cfg = self.get_config()
        current_price = float(ltf_df["close"].iloc[-1])
        atr = calc_atr(ltf_df)
        max_dist_pct = max(
            cfg["qml_proximity_pct"],
            (atr / current_price * 100) * cfg["qml_proximity_atr"] if atr > 0 else 0.0,
        )

        # 1. Detect True QML using the new structural algorithm (MTF first, then LTF fallback)
        active_qmls = structure_patterns.get_active_qml(mtf_df, lookback=cfg["swing_lookback"])
        if not active_qmls:
            active_qmls = structure_patterns.get_active_qml(ltf_df, lookback=cfg["swing_lookback"])
            if not active_qmls:
                return self._no_setup("Aktif QML formasyonu bulunamadi")

        # Get the most recent valid QML (sorted by age)
        qml = active_qmls[0]
        qml_level = float(qml["level"])
        
        # 2. Check proximity (Price must be pulling back to the Left Shoulder)
        dist_pct = abs(qml_level - current_price) / max(current_price, 1e-12) * 100
        if dist_pct > max_dist_pct:
            return self._no_setup("QML mevcut ama fiyattan cok uzak")

        candidate = {
            "direction": qml["direction"],
            "qml_level": qml_level,
            "head_level": float(qml["head"]),
            "confirmation_swing": float(qml["msb"]),
            "dist_pct": dist_pct,
            "pattern": ("bullish_qml" if qml["direction"] == 1 else "bearish_qml"),
        }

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
            "msb_level": candidate["confirmation_swing"],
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
        head_level = float(analysis["head_level"])
        buf = atr * 0.2

        # QML SL: direkt head seviyesinde
        # Bearish → h1 (HH) üstüne,  Bullish → l1 (LL) altına
        if direction == 1:
            stop_loss = head_level - buf
        else:
            stop_loss = head_level + buf

        risk = abs(entry_price - stop_loss)
        if risk <= 0 or risk / entry_price > 0.08:
            return None

        # TP1 = MSB seviyesi (Bullish → HH, Bearish → LL)
        msb_level = float(analysis["msb_level"])
        tp1 = msb_level

        # TP2 = DOL hedefi (TP1 ötesindeki en güçlü likidite hedefi)
        all_targets = self.find_dol_targets(
            direction=direction,
            entry_price=entry_price,
            risk=risk,
            ltf_df=ltf_df,
            mtf_df=mtf_df,
            atr=atr,
            min_rr=1.5,
        )
        if direction == 1:
            tp2_candidates = [t for t in all_targets if t > tp1]
        else:
            tp2_candidates = [t for t in all_targets if t < tp1]
        tp2 = tp2_candidates[0] if tp2_candidates else (
            entry_price + risk * 3.0 if direction == 1 else entry_price - risk * 3.0
        )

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
