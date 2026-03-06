"""
PA Strategy: Fakey (False Breakout Reversal)

Range breakout failure / liquidity sweep style PA setup:
- Build recent MTF range
- Detect false breakout on LTF (wick outside, close back in range)
- Confirm reversal candle
- Enter back into range direction (prefer HTF alignment)
"""

from typing import Optional

import pandas as pd

from strategies.base_strategy import BaseStrategy, EntrySetup, calc_atr
from core import fvg_detector, market_structure
from core.utils import get_logger

logger = get_logger(__name__)

BASE_CONFIDENCE = 74


def _bullish_bearish_confirmation(df: pd.DataFrame) -> tuple[int, str]:
    if len(df) < 3:
        return 0, ""
    last = df.iloc[-1]
    prev = df.iloc[-2]

    o, c = float(last["open"]), float(last["close"])
    po, pc = float(prev["open"]), float(prev["close"])
    h, l = float(last["high"]), float(last["low"])
    body = abs(c - o)
    total = max(1e-12, h - l)
    upper_wick = h - max(o, c)
    lower_wick = min(o, c) - l

    if c > o:
        if pc < po and min(o, c) <= min(po, pc) and max(o, c) >= max(po, pc):
            return 1, "engulfing"
        if lower_wick / total >= 0.45 and lower_wick > body * 1.6:
            return 1, "pinbar"
    if c < o:
        if pc > po and min(o, c) <= min(po, pc) and max(o, c) >= max(po, pc):
            return -1, "engulfing"
        if upper_wick / total >= 0.45 and upper_wick > body * 1.6:
            return -1, "pinbar"
    return 0, ""


class PaFakey(BaseStrategy):
    name = "PaFakey"
    version = "1.0.0"
    required_timeframes = ["15m", "1h", "4h"]

    def get_config(self) -> dict:
        return {
            "min_rr": 1.8,
            "min_rr_tp1": 1.0,
            "range_lookback": 24,
            "range_min_pct": 0.35,
            "range_max_pct": 6.0,
            "fakey_lookback": 10,
            "fvg_lookback": 20,
            "breakout_buffer_atr": 0.20,   # breakout should exceed range by at least 0.2 ATR
        }

    def analyze(self, df_dict: dict[str, pd.DataFrame], config: dict) -> Optional[dict]:
        tf = config.get("timeframes", {})
        htf_df = df_dict.get(tf.get("htf", "4h"))
        mtf_df = df_dict.get(tf.get("mtf", "1h"))
        ltf_df = df_dict.get(tf.get("ltf", "15m"))
        if htf_df is None or mtf_df is None or ltf_df is None or len(mtf_df) < 30 or len(ltf_df) < 10:
            return None

        htf_trend = int(htf_df["trend"].iloc[-1]) if "trend" in htf_df.columns else 0
        mtf_trend = int(mtf_df["trend"].iloc[-1]) if "trend" in mtf_df.columns else 0
        # HTF trend yoksa MTF trend'e bak — her TF kendi içinde değerlendirilir
        effective_trend = htf_trend if htf_trend != 0 else mtf_trend
        if effective_trend == 0:
            return self._no_setup("HTF ve MTF trend yok")

        cfg = self.get_config()
        current_price = float(ltf_df["close"].iloc[-1])
        atr = calc_atr(ltf_df)
        buffer = atr * cfg["breakout_buffer_atr"] if atr > 0 else current_price * 0.001

        # Build recent MTF range from last completed bars (exclude the latest bar for cleaner breakout context)
        range_window = mtf_df.iloc[-cfg["range_lookback"]:-1]
        if len(range_window) < 8:
            return self._no_setup("Range icin veri az")

        range_high = float(range_window["high"].max())
        range_low = float(range_window["low"].min())
        range_width = range_high - range_low
        if range_width <= 0:
            return self._no_setup("Gecersiz range")

        range_pct = range_width / max(current_price, 1e-12) * 100
        if range_pct < cfg["range_min_pct"] or range_pct > cfg["range_max_pct"]:
            return self._no_setup(f"Range % uygun degil ({range_pct:.2f}%)")

        # Detect false breakout on LTF (recent candles)
        recent = ltf_df.iloc[-cfg["fakey_lookback"]:]
        fakey_event = None
        for i in range(len(recent)):
            row = recent.iloc[i]
            low, high, close = float(row["low"]), float(row["high"]), float(row["close"])
            # Long fakey: downside sweep, close back inside range
            if low < (range_low - buffer) and close >= range_low:
                fakey_event = {"direction": 1, "sweep_price": low, "event_idx": i}
                break
            # Short fakey: upside sweep, close back inside range
            elif high > (range_high + buffer) and close <= range_high:
                fakey_event = {"direction": -1, "sweep_price": high, "event_idx": i}
                break

        if fakey_event is None:
            return self._no_setup("Fakey sweep yok")

        direction = int(fakey_event["direction"])
        if direction != effective_trend:
            return self._no_setup(f"Fakey var ama trend ters (fakey={direction}, trend={effective_trend})")

        # Displacement check — sweep sonrası güçlü mum olmalı
        from core.signal_engine import has_displacement
        if not has_displacement(ltf_df, direction, lookback=6):
            return self._no_setup("Fakey var ama displacement yok")

        # Require confirmation candle on last bars
        conf_dir, conf_type = _bullish_bearish_confirmation(ltf_df.iloc[-3:])
        if conf_dir != direction:
            # Accept BOS/CHOCH confirmation as fallback
            has_struct = False
            for col in ("choch", "bos"):
                if col in ltf_df.columns and (ltf_df[col].iloc[-4:] == direction).any():
                    has_struct = True
                    conf_type = col
                    break
            if not has_struct:
                return self._no_setup("Fakey var ama confirmation yok")

        # Optional FVG refinement for better entry
        best_fvg = None
        try:
            fvgs = fvg_detector.get_active_fvgs(ltf_df, lookback=cfg["fvg_lookback"])
            aligned = [f for f in fvgs if f["direction"] == direction]
            if aligned:
                best_fvg = aligned[0]  # core detector already sorts by proximity
        except Exception:
            pass

        in_kz = bool(ltf_df["in_kill_zone"].iloc[-1]) if "in_kill_zone" in ltf_df.columns else False
        kz_name = str(ltf_df["kill_zone"].iloc[-1]) if "kill_zone" in ltf_df.columns else ""

        return {
            "setup_valid": True,
            "setup_direction": direction,
            "htf_trend": htf_trend,
            "range_high": range_high,
            "range_low": range_low,
            "range_pct": range_pct,
            "range_mid": (range_high + range_low) / 2,
            "fakey_event": fakey_event,
            "confirmation_type": conf_type,
            "best_fvg": best_fvg,
            "in_kill_zone": in_kz,
            "kill_zone_name": kz_name,
        }

    def get_entry(self, df_dict: dict[str, pd.DataFrame], analysis: dict) -> Optional[EntrySetup]:
        if not analysis or not analysis.get("setup_valid"):
            return None

        direction = int(analysis["setup_direction"])
        event = analysis["fakey_event"]
        fvg = analysis.get("best_fvg")
        cfg = self.get_config()

        ltf_df = self._get_tf_by_role(df_dict, "ltf")
        mtf_df = self._get_tf_by_role(df_dict, "mtf")
        if ltf_df is None:
            return None
        if mtf_df is None:
            mtf_df = ltf_df
        current_price = float(ltf_df["close"].iloc[-1])
        atr = calc_atr(ltf_df)

        # Prefer FVG midpoint, else current price (market) or retest of range edge
        if fvg is not None:
            entry_price = float(fvg["midpoint"])
            entry_type = "limit"
        else:
            edge = float(analysis["range_low"] if direction == 1 else analysis["range_high"])
            entry_price = edge if abs(edge - current_price) / max(current_price, 1e-12) * 100 < 1.0 else current_price
            entry_type = "limit" if entry_price != current_price else "market"

        ref_level = float(event["sweep_price"])
        result = self.calc_structural_sl_tp(direction, entry_price, ref_level, ltf_df, mtf_df, atr)
        if result is None:
            return None
        stop_loss, tp1, tp2 = result

        from core.risk_manager import calculate_rr
        rr_tp1 = calculate_rr(entry_price, stop_loss, tp1)
        rr_final = calculate_rr(entry_price, stop_loss, tp2)
        if rr_tp1 < cfg["min_rr_tp1"] or rr_final < cfg["min_rr"]:
            return None

        # Encourage range rotation target at minimum if structural TP1 is too conservative
        range_mid = float(analysis["range_mid"])
        if direction == 1 and tp1 < range_mid and range_mid > entry_price:
            tp1 = range_mid
        elif direction == -1 and tp1 > range_mid and range_mid < entry_price:
            tp1 = range_mid

        # Re-validate RR after TP override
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
            trigger_reason=f"PA Fakey ({analysis['confirmation_type']}) range failure reversal",
            metadata={
                "strategy": "pa_fakey",
                "base_confidence": BASE_CONFIDENCE,
                "range_pct": round(analysis.get("range_pct", 0.0), 2),
                "confirmation_type": analysis.get("confirmation_type", ""),
                "rr_tp1": round(rr_tp1, 2),
                "rr_final": round(rr_final, 2),
                "fvg_refined_entry": bool(fvg is not None),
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
            if col in ltf_df.columns:
                recent = ltf_df[col].iloc[-4:]
                if any(int(v) == -dir_int for v in recent.values if int(v) != 0):
                    return {"action": "close", "reason": f"Ters {col.upper()}"}
        return None

    def get_status(self, df_dict: dict, config: dict) -> str:
        result = self.analyze(df_dict, config)
        if result and result.get("setup_valid"):
            d = "LONG" if result["setup_direction"] == 1 else "SHORT"
            return f"✅ {d} PA Fakey ({result.get('confirmation_type', 'confirm')})"
        if result and result.get("_status"):
            return f"⏳ {result['_status']}"
        return "⏳ PA fakey aranıyor"

    def _no_setup(self, status: str) -> dict:
        return {"setup_valid": False, "_status": status}
