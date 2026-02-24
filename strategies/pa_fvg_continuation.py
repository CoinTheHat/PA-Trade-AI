"""
PA Strategy: Trend FVG Continuation

Trend continuation setup based on impulsive move + FVG fill + confirmation.
Distinct from sweep/fakey models: no mandatory liquidity sweep reversal.
"""

from typing import Optional

import pandas as pd

from strategies.base_strategy import BaseStrategy, EntrySetup, calc_atr
from core import fvg_detector, order_block
from core.utils import get_logger

logger = get_logger(__name__)

BASE_CONFIDENCE = 73


def _confirm_trend_candle(df: pd.DataFrame) -> tuple[int, str]:
    if len(df) < 2:
        return 0, ""
    last = df.iloc[-1]
    prev = df.iloc[-2]
    o, c = float(last["open"]), float(last["close"])
    po, pc = float(prev["open"]), float(prev["close"])
    if c > o and c >= max(po, pc):
        return 1, "bull-close"
    if c < o and c <= min(po, pc):
        return -1, "bear-close"
    return 0, ""


class PaFvgContinuation(BaseStrategy):
    name = "PaFvgContinuation"
    version = "1.0.0"
    required_timeframes = ["15m", "1h", "4h"]

    def get_config(self) -> dict:
        return {
            "min_rr": 1.9,
            "min_rr_tp1": 1.0,
            "fvg_lookback": 40,
            "min_gap_pct": 0.015,
            "max_fvg_age": 18,
            "near_zone_pct": 2.5,
            "near_zone_atr": 1.5,
            "require_mtf_support": False,
        }

    def analyze(self, df_dict: dict[str, pd.DataFrame], config: dict) -> Optional[dict]:
        tf = config.get("timeframes", {})
        htf_df = df_dict.get(tf.get("htf", "4h"))
        mtf_df = df_dict.get(tf.get("mtf", "1h"))
        ltf_df = df_dict.get(tf.get("ltf", "15m"))
        if htf_df is None or mtf_df is None or ltf_df is None or len(ltf_df) < 10:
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
        if mtf_trend != 0 and mtf_trend != effective_trend and self.get_config()["require_mtf_support"]:
            return self._no_setup("MTF trend ters")

        cfg = self.get_config()
        current_price = float(ltf_df["close"].iloc[-1])
        atr = calc_atr(ltf_df)
        max_dist_pct = max(cfg["near_zone_pct"], (atr / current_price * 100) * cfg["near_zone_atr"] if atr > 0 else 0)

        active_fvgs = fvg_detector.get_active_fvgs(ltf_df, lookback=cfg["fvg_lookback"])
        aligned_fvgs = [
            f for f in active_fvgs
            if f["direction"] == effective_trend
            and f.get("gap_pct", 0.0) >= cfg["min_gap_pct"]
            and f.get("age", 999) <= cfg["max_fvg_age"]
        ]
        if not aligned_fvgs:
            return self._no_setup("Uygun trend FVG yok")

        best_fvg = None
        best_score = -1e9
        htf_obs = []
        try:
            htf_obs = order_block.get_active_obs(htf_df, lookback=100)
        except Exception:
            htf_obs = []

        for fvg in aligned_fvgs:
            fvg_mid = float(fvg["midpoint"])
            dist_pct = abs(fvg_mid - current_price) / max(current_price, 1e-12) * 100
            if dist_pct > max_dist_pct:
                continue
            # In/near zone is preferred for pullback continuation
            in_zone = float(fvg["bottom"]) <= current_price <= float(fvg["top"])
            score = 60
            score += min(20, float(fvg.get("gap_pct", 0.0)) * 140)
            score -= min(20, dist_pct * 4)
            score -= min(10, float(fvg.get("age", 0)) * 0.4)
            if in_zone:
                score += 8
            has_htf_ob_overlap = any(
                ob["direction"] == effective_trend and ob["bottom"] <= float(fvg["top"]) and ob["top"] >= float(fvg["bottom"])
                for ob in htf_obs
            )
            if has_htf_ob_overlap:
                score += 6
            if score > best_score:
                best_score = score
                best_fvg = dict(fvg)
                best_fvg["score"] = score
                best_fvg["dist_pct"] = dist_pct
                best_fvg["htf_ob_overlap"] = has_htf_ob_overlap

        if best_fvg is None:
            return self._no_setup("Trend FVG uzak")

        conf_dir, conf_type = _confirm_trend_candle(ltf_df.iloc[-2:])
        if conf_dir != effective_trend:
            has_struct = False
            for col in ("bos", "choch"):
                if col in ltf_df.columns and (ltf_df[col].iloc[-4:] == effective_trend).any():
                    has_struct = True
                    conf_type = col
                    break
            if not has_struct:
                return self._no_setup("Trend continuation confirmation yok")

        in_kz = bool(ltf_df["in_kill_zone"].iloc[-1]) if "in_kill_zone" in ltf_df.columns else False
        kz_name = str(ltf_df["kill_zone"].iloc[-1]) if "kill_zone" in ltf_df.columns else ""

        return {
            "setup_valid": True,
            "setup_direction": effective_trend,
            "htf_trend": effective_trend,
            "mtf_trend": mtf_trend,
            "ltf_trend": ltf_trend,
            "best_fvg": best_fvg,
            "confirmation_type": conf_type,
            "in_kill_zone": in_kz,
            "kill_zone_name": kz_name,
        }

    def get_entry(self, df_dict: dict[str, pd.DataFrame], analysis: dict) -> Optional[EntrySetup]:
        if not analysis or not analysis.get("setup_valid"):
            return None
        direction = int(analysis["setup_direction"])
        fvg = analysis["best_fvg"]
        ltf_df = self._get_tf_by_role(df_dict, "ltf")
        mtf_df = self._get_tf_by_role(df_dict, "mtf")
        if ltf_df is None:
            return None
        if mtf_df is None:
            mtf_df = ltf_df
        current_price = float(ltf_df["close"].iloc[-1])

        # Midpoint entry by default, but if already inside gap use market for better capture.
        entry_price = float(fvg["midpoint"])
        if float(fvg["bottom"]) <= current_price <= float(fvg["top"]):
            entry_type = "market"
            entry_price = current_price
        else:
            entry_type = "limit"

        atr = calc_atr(ltf_df)
        ref_level = float(fvg["bottom"] if direction == 1 else fvg["top"])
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
            trigger_reason=f"Trend FVG Continuation ({analysis['confirmation_type']})",
            metadata={
                "strategy": "pa_fvg_continuation",
                "base_confidence": BASE_CONFIDENCE,
                "fvg_gap_pct": round(float(fvg.get("gap_pct", 0.0)), 4),
                "fvg_age": int(fvg.get("age", 0)),
                "htf_ob_confluence": bool(fvg.get("htf_ob_overlap", False)),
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
            if col in mtf_df.columns and any(int(v) == -dir_int for v in mtf_df[col].iloc[-4:].values if int(v) != 0):
                return {"action": "close", "reason": f"MTF ters {col.upper()}"}
        return None

    def get_status(self, df_dict: dict, config: dict) -> str:
        result = self.analyze(df_dict, config)
        if result and result.get("setup_valid"):
            d = "LONG" if result["setup_direction"] == 1 else "SHORT"
            return f"✅ {d} Trend FVG Continuation"
        if result and result.get("_status"):
            return f"⏳ {result['_status']}"
        return "⏳ Trend FVG continuation aranıyor"

    def _no_setup(self, status: str) -> dict:
        return {"setup_valid": False, "_status": status}
