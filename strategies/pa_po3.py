"""
PA Strategy: PO3 (Accumulation -> Manipulation -> Distribution)

Session/faz bazli PO3 modeli:
- Asian range = accumulation
- London/NY sweep = manipulation
- LTF structure/FVG = distribution continuation
"""

from typing import Optional

import numpy as np
import pandas as pd

from strategies.base_strategy import BaseStrategy, EntrySetup, calc_atr
from core import fvg_detector
from core.utils import get_logger

logger = get_logger(__name__)

BASE_CONFIDENCE = 75


class PaPo3(BaseStrategy):
    name = "PaPo3"
    version = "1.0.0"
    required_timeframes = ["15m", "1h", "4h"]

    def get_config(self) -> dict:
        return {
            "min_rr": 1.9,
            "min_rr_tp1": 1.0,
            "asian_range_min_pct": 0.2,
            "asian_range_max_pct": 5.0,
            "manip_lookback": 16,      # ~4h on 15m
            "fvg_lookback": 20,
            "require_kz_for_forex": True,
        }

    def analyze(self, df_dict: dict[str, pd.DataFrame], config: dict) -> Optional[dict]:
        tf = config.get("timeframes", {})
        htf_df = df_dict.get(tf.get("htf", "4h"))
        ltf_df = df_dict.get(tf.get("ltf", "15m"))
        mtf_df = df_dict.get(tf.get("mtf", "1h"))
        if htf_df is None or ltf_df is None or mtf_df is None or len(ltf_df) < 20:
            return None

        htf_trend = int(htf_df["trend"].iloc[-1]) if "trend" in htf_df.columns else 0
        if htf_trend == 0:
            return self._no_setup("HTF trend yok")

        cfg = self.get_config()
        current_price = float(ltf_df["close"].iloc[-1])

        # Accumulation reference: today's Asian range from precomputed session columns
        asian_high = float(ltf_df["asian_high"].iloc[-1]) if "asian_high" in ltf_df.columns and not pd.isna(ltf_df["asian_high"].iloc[-1]) else np.nan
        asian_low = float(ltf_df["asian_low"].iloc[-1]) if "asian_low" in ltf_df.columns and not pd.isna(ltf_df["asian_low"].iloc[-1]) else np.nan
        if np.isnan(asian_high) or np.isnan(asian_low) or asian_high <= asian_low:
            return self._no_setup("Asian range yok")

        asian_range_pct = (asian_high - asian_low) / max(current_price, 1e-12) * 100
        if asian_range_pct < cfg["asian_range_min_pct"] or asian_range_pct > cfg["asian_range_max_pct"]:
            return self._no_setup(f"Asian range uygun degil ({asian_range_pct:.2f}%)")

        market_type = config.get("market_type", "crypto")
        kz_name = str(ltf_df["kill_zone"].iloc[-1]) if "kill_zone" in ltf_df.columns else ""
        in_kz = bool(ltf_df["in_kill_zone"].iloc[-1]) if "in_kill_zone" in ltf_df.columns else False
        if market_type == "forex" and cfg["require_kz_for_forex"] and kz_name not in ("london", "new_york", "london_close"):
            return self._no_setup("PO3 icin London/NY kill zone bekleniyor")

        # Manipulation: sweep of Asian range boundary, close back inside
        recent = ltf_df.iloc[-cfg["manip_lookback"]:]
        manipulation = None
        for _, row in recent.iterrows():
            low = float(row["low"])
            high = float(row["high"])
            close = float(row["close"])

            # Bullish PO3: sweep Asian low then close back inside
            if low < asian_low and close >= asian_low:
                manipulation = {"direction": 1, "sweep_price": low, "side": "sellside_sweep"}
            # Bearish PO3: sweep Asian high then close back inside
            if high > asian_high and close <= asian_high:
                manipulation = {"direction": -1, "sweep_price": high, "side": "buyside_sweep"}

        if manipulation is None:
            return self._no_setup("Manipulation yok (Asian sweep bekleniyor)")

        direction = int(manipulation["direction"])
        if direction != htf_trend:
            return self._no_setup(f"Manipulation var ama HTF ters (manip={direction}, htf={htf_trend})")

        # Displacement check — manipulation sonrası güçlü mum olmalı
        from core.signal_engine import _has_displacement
        if not _has_displacement(ltf_df, direction, lookback=8):
            return self._no_setup("Manipulation var ama displacement yok")

        # Distribution confirmation: LTF BOS/CHOCH in direction OR price beyond asian midpoint
        asian_mid = (asian_high + asian_low) / 2
        has_distribution = False
        conf_type = ""
        for col in ("choch", "bos"):
            if col in ltf_df.columns and (ltf_df[col].iloc[-6:] == direction).any():
                has_distribution = True
                conf_type = col
                break

        if not has_distribution:
            if direction == 1 and current_price > asian_mid:
                has_distribution = True
                conf_type = "mid_reclaim"
            elif direction == -1 and current_price < asian_mid:
                has_distribution = True
                conf_type = "mid_reject"

        if not has_distribution:
            return self._no_setup("Distribution confirmation yok")

        # FVG refinement (optional but preferred)
        best_fvg = None
        try:
            fvgs = fvg_detector.get_active_fvgs(ltf_df, lookback=cfg["fvg_lookback"])
            aligned = [f for f in fvgs if f["direction"] == direction]
            if aligned:
                best_fvg = aligned[0]
        except Exception:
            pass

        return {
            "setup_valid": True,
            "setup_direction": direction,
            "htf_trend": htf_trend,
            "asian_high": asian_high,
            "asian_low": asian_low,
            "asian_mid": asian_mid,
            "asian_range_pct": asian_range_pct,
            "manipulation": manipulation,
            "distribution_confirm": conf_type,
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
            # Enter on Asian midpoint reclaim/reject continuation if no FVG
            entry_price = float(analysis["asian_mid"])
            entry_type = "limit" if abs(entry_price - current_price) / max(current_price, 1e-12) * 100 < 1.0 else "market"

        atr = calc_atr(ltf_df)
        ref_level = float(analysis["manipulation"]["sweep_price"])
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
            trigger_reason=f"PO3 ({analysis['manipulation']['side']} + {analysis['distribution_confirm']})",
            metadata={
                "strategy": "pa_po3",
                "base_confidence": BASE_CONFIDENCE,
                "asian_range_pct": round(float(analysis.get("asian_range_pct", 0.0)), 2),
                "distribution_confirm": analysis.get("distribution_confirm", ""),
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
        for col in ("bos", "choch"):
            if col in ltf_df.columns and any(int(v) == -dir_int for v in ltf_df[col].iloc[-5:].values if int(v) != 0):
                return {"action": "close", "reason": f"Ters {col.upper()}"}
        return None

    def get_status(self, df_dict: dict, config: dict) -> str:
        result = self.analyze(df_dict, config)
        if result and result.get("setup_valid"):
            d = "LONG" if result["setup_direction"] == 1 else "SHORT"
            return f"✅ {d} PO3 ({result.get('distribution_confirm', '')})"
        if result and result.get("_status"):
            return f"⏳ {result['_status']}"
        return "⏳ PO3 aranıyor"

    def _no_setup(self, status: str) -> dict:
        return {"setup_valid": False, "_status": status}
