"""
PA Strategy: Breakout + Retest

Horizontal range breakout followed by retest and continuation confirmation.
"""

from typing import Optional

import pandas as pd

from strategies.base_strategy import BaseStrategy, EntrySetup, calc_atr
from core import fvg_detector
from core.utils import get_logger

logger = get_logger(__name__)

BASE_CONFIDENCE = 72


def _confirm_dir(df: pd.DataFrame) -> tuple[int, str]:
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


class PaBreakoutRetest(BaseStrategy):
    name = "PaBreakoutRetest"
    version = "1.0.0"
    required_timeframes = ["15m", "1h", "4h"]

    def get_config(self) -> dict:
        return {
            "min_rr": 1.8,
            "min_rr_tp1": 1.0,
            "range_lookback": 30,
            "range_min_pct": 0.4,
            "range_max_pct": 8.0,
            "breakout_lookback": 10,
            "retest_tol_atr": 0.35,
            "retest_tol_pct": 0.35,
            "fvg_lookback": 20,
        }

    def analyze(self, df_dict: dict[str, pd.DataFrame], config: dict) -> Optional[dict]:
        tf = config.get("timeframes", {})
        htf_df = df_dict.get(tf.get("htf", "4h"))
        mtf_df = df_dict.get(tf.get("mtf", "1h"))
        ltf_df = df_dict.get(tf.get("ltf", "15m"))
        if htf_df is None or mtf_df is None or ltf_df is None or len(mtf_df) < 40 or len(ltf_df) < 12:
            return None

        htf_trend = int(htf_df["trend"].iloc[-1]) if "trend" in htf_df.columns else 0
        mtf_trend = int(mtf_df["trend"].iloc[-1]) if "trend" in mtf_df.columns else 0
        current_price = float(ltf_df["close"].iloc[-1])

        cfg = self.get_config()
        box = mtf_df.iloc[-cfg["range_lookback"]:-1]
        if len(box) < 10:
            return self._no_setup("Range icin veri az")
        range_high = float(box["high"].max())
        range_low = float(box["low"].min())
        range_width = range_high - range_low
        if range_width <= 0:
            return self._no_setup("Gecersiz range")
        range_pct = range_width / max(current_price, 1e-12) * 100
        if range_pct < cfg["range_min_pct"] or range_pct > cfg["range_max_pct"]:
            return self._no_setup(f"Range % uygun degil ({range_pct:.2f})")

        atr = calc_atr(ltf_df)
        tol = max(current_price * (cfg["retest_tol_pct"] / 100), atr * cfg["retest_tol_atr"])
        recent = ltf_df.iloc[-cfg["breakout_lookback"]:]

        breakout = None
        for i in range(len(recent)):
            row = recent.iloc[i]
            close = float(row["close"])
            if close > range_high + tol * 0.5:
                breakout = {"direction": 1, "level": range_high, "idx": i}
            elif close < range_low - tol * 0.5:
                breakout = {"direction": -1, "level": range_low, "idx": i}

        if breakout is None:
            return self._no_setup("Breakout yok")

        direction = breakout["direction"]
        if htf_trend != 0 and htf_trend != direction:
            return self._no_setup(f"HTF trend ters (htf={htf_trend}, breakout={direction})")
        if mtf_trend != 0 and mtf_trend != direction:
            return self._no_setup(f"MTF trend ters (mtf={mtf_trend}, breakout={direction})")

        # Displacement check — breakout mumunda güçlü hareket olmalı
        from core.signal_engine import _has_displacement
        if not _has_displacement(ltf_df, direction, lookback=cfg["breakout_lookback"]):
            return self._no_setup("Breakout var ama displacement yok")

        # Retest after breakout: touch broken level and close back on breakout side
        post = recent.iloc[breakout["idx"]:]
        retest_found = False
        retest_price = breakout["level"]
        for _, row in post.iterrows():
            low = float(row["low"])
            high = float(row["high"])
            close = float(row["close"])
            if direction == 1:
                touched = low <= breakout["level"] + tol and high >= breakout["level"] - tol
                valid_close = close >= breakout["level"]
                if touched and valid_close:
                    retest_found = True
                    retest_price = breakout["level"]
            else:
                touched = high >= breakout["level"] - tol and low <= breakout["level"] + tol
                valid_close = close <= breakout["level"]
                if touched and valid_close:
                    retest_found = True
                    retest_price = breakout["level"]

        if not retest_found:
            return self._no_setup("Retest yok")

        conf_dir, conf_type = _confirm_dir(ltf_df.iloc[-2:])
        if conf_dir != direction:
            # fallback structure confirmation
            has_struct = False
            for col in ("bos", "choch"):
                if col in ltf_df.columns and (ltf_df[col].iloc[-4:] == direction).any():
                    has_struct = True
                    conf_type = col
                    break
            if not has_struct:
                return self._no_setup("Retest var ama confirmation yok")

        best_fvg = None
        try:
            fvgs = fvg_detector.get_active_fvgs(ltf_df, lookback=cfg["fvg_lookback"])
            aligned = [f for f in fvgs if f["direction"] == direction]
            if aligned:
                best_fvg = aligned[0]
        except Exception:
            pass

        in_kz = bool(ltf_df["in_kill_zone"].iloc[-1]) if "in_kill_zone" in ltf_df.columns else False
        kz_name = str(ltf_df["kill_zone"].iloc[-1]) if "kill_zone" in ltf_df.columns else ""

        return {
            "setup_valid": True,
            "setup_direction": direction,
            "htf_trend": htf_trend,
            "mtf_trend": mtf_trend,
            "range_high": range_high,
            "range_low": range_low,
            "range_pct": range_pct,
            "breakout": breakout,
            "retest_level": retest_price,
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
            entry_price = float(analysis["retest_level"])
            entry_type = "limit" if abs(entry_price - current_price) / max(current_price, 1e-12) * 100 < 1.0 else "market"

        atr = calc_atr(ltf_df)
        breakout = analysis["breakout"]
        # Use broken level as structural invalidation anchor (with fallback to range opposite edge if needed)
        ref_level = float(breakout["level"])
        result = self.calc_structural_sl_tp(direction, entry_price, ref_level, ltf_df, mtf_df, atr)
        if result is None:
            # fallback: opposite range edge often gives cleaner breakout invalidation
            ref_level = float(analysis["range_low"] if direction == 1 else analysis["range_high"])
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
            trigger_reason=f"PA Breakout Retest ({analysis['confirmation_type']})",
            metadata={
                "strategy": "pa_breakout_retest",
                "base_confidence": BASE_CONFIDENCE,
                "range_pct": round(analysis.get("range_pct", 0.0), 2),
                "fvg_refined_entry": bool(fvg),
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
            if col in ltf_df.columns and any(int(v) == -dir_int for v in ltf_df[col].iloc[-4:].values if int(v) != 0):
                return {"action": "close", "reason": f"Ters {col.upper()}"}
        return None

    def get_status(self, df_dict: dict, config: dict) -> str:
        result = self.analyze(df_dict, config)
        if result and result.get("setup_valid"):
            d = "LONG" if result["setup_direction"] == 1 else "SHORT"
            return f"✅ {d} Breakout Retest"
        if result and result.get("_status"):
            return f"⏳ {result['_status']}"
        return "⏳ Breakout retest aranıyor"

    def _no_setup(self, status: str) -> dict:
        return {"setup_valid": False, "_status": status}
