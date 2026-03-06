"""
Strategy 4: Silver Bullet — Time-Based FVG Scalp (Forex Only)

ICT's time-based scalp strategy. Uses specific session windows for FVG entries.

LONG:
1. HTF(4H) bullish bias
2. Active time window (London/NY sessions)
3. Before window: identify nearby sellside liquidity on 15M
4. During window: sellside sweep → MSS (CHoCH) on 15M → bullish FVG forms
5. Entry: FVG pullback
6. SL: below sweep low
7. TP1: buyside liquidity, TP2: pre-window range high

SHORT: inverse.
"""

from typing import Optional
import numpy as np
import pandas as pd

from strategies.base_strategy import BaseStrategy, EntrySetup, calc_atr
from core.utils import get_logger
from core import fvg_detector, market_structure
from core.risk_manager import calculate_rr

logger = get_logger(__name__)

BASE_CONFIDENCE = 68

# ICT Silver Bullet windows (UTC) — narrower, real SB windows
# Note: these are UTC hours. During US DST (Mar-Nov), NY is UTC-4; otherwise UTC-5.
SB_WINDOWS = [
    ("London SB", 9, 10),        # London 10:00-11:00 GMT (ICT London SB)
    ("NY AM SB", 14, 15),        # NY 10:00-11:00 ET (UTC during EST)
    ("NY PM SB", 19, 20),        # NY 3:00-4:00 PM ET (UTC during EST)
]


class SilverBullet(BaseStrategy):
    name = "SilverBullet"
    version = "1.0.0"
    required_timeframes = ["15m", "1h", "4h"]

    def get_config(self) -> dict:
        return {
            "min_rr": 2.0,
            "min_target_pct": 0.2,  # minimum target distance %
            "fvg_max_age": 8,  # FVG must be fresh (within window)
        }

    def analyze(
        self, df_dict: dict[str, pd.DataFrame], config: dict
    ) -> Optional[dict]:
        # Silver Bullet is forex-only (time-based sessions don't apply to crypto)
        market_type = config.get("market_type", "crypto")
        if market_type == "crypto":
            return self._no_setup("Silver Bullet sadece forex icin aktif")

        tf = config.get("timeframes", {})
        htf_key = tf.get("htf", "4h")
        ltf_key = tf.get("ltf", "15m")

        htf_df = df_dict.get(htf_key)
        ltf_df = df_dict.get(ltf_key)
        if htf_df is None or ltf_df is None:
            return None

        # 1. HTF bias
        htf_trend = int(htf_df["trend"].iloc[-1]) if "trend" in htf_df.columns else 0
        if htf_trend == 0:
            return self._no_setup("HTF trend ranging")

        # 2. Check time window (requires DatetimeIndex for hour extraction)
        if not isinstance(ltf_df.index, pd.DatetimeIndex):
            return self._no_setup("LTF index DatetimeIndex degil")
        last_time = ltf_df.index[-1]
        current_hour = last_time.hour
        current_minute = last_time.minute

        active_window = None
        for name, start_h, end_h in SB_WINDOWS:
            if start_h <= current_hour < end_h:
                active_window = name
                break

        if active_window is None:
            # Find next window
            next_window = None
            for name, start_h, end_h in SB_WINDOWS:
                if start_h > current_hour:
                    diff = start_h - current_hour
                    mins_until = diff * 60 - current_minute
                    next_window = f"{name} {mins_until}dk sonra"
                    break
            if next_window is None:
                next_window = f"{SB_WINDOWS[0][0]} (yarin)"
            return self._no_setup(f"Sonraki pencere: {next_window}")

        cfg = self.get_config()
        current_price = float(ltf_df["close"].iloc[-1])

        # 3. Check for sweep within the window
        sweep_found = False
        sweep_level = 0.0

        if "sweep" in ltf_df.columns:
            target_sweep = -1 if htf_trend == 1 else 1
            recent = ltf_df.iloc[-8:]  # last 2 hours
            sweep_vals = recent["sweep"].values
            mask_arr = sweep_vals == target_sweep
            if mask_arr.any():
                pos = int(np.where(mask_arr)[0][-1])
                sweep_level = float(recent["sweep_price"].values[pos])
                sweep_found = True

        # Also check manually for recent swing low/high break
        if not sweep_found:
            swings = market_structure.get_swing_levels(ltf_df, lookback=20)
            if htf_trend == 1:
                # Look for sellside sweep: price went below swing low then recovered
                for idx, price in swings["swing_lows"]:
                    recent = ltf_df.iloc[-8:]
                    for i in range(len(recent)):
                        if float(recent["low"].iloc[i]) < price and float(recent["close"].iloc[i]) >= price:
                            sweep_found = True
                            sweep_level = float(recent["low"].iloc[i])
                            break
                    if sweep_found:
                        break
            else:
                for idx, price in swings["swing_highs"]:
                    recent = ltf_df.iloc[-8:]
                    for i in range(len(recent)):
                        if float(recent["high"].iloc[i]) > price and float(recent["close"].iloc[i]) <= price:
                            sweep_found = True
                            sweep_level = float(recent["high"].iloc[i])
                            break
                    if sweep_found:
                        break

        if not sweep_found:
            return self._no_setup(f"{active_window} aktif — sweep bekleniyor")

        # 4. Check for MSS (CHoCH) after sweep
        mss_found = False
        if "choch" in ltf_df.columns:
            recent = ltf_df.iloc[-6:]
            mask = recent["choch"] == htf_trend
            if mask.any():
                mss_found = True
        if not mss_found and "bos" in ltf_df.columns:
            recent = ltf_df.iloc[-6:]
            mask = recent["bos"] == htf_trend
            if mask.any():
                mss_found = True

        if not mss_found:
            return self._no_setup(f"{active_window} — sweep var, MSS bekleniyor")

        # 5. Find fresh FVG (formed within window)
        active_fvgs = fvg_detector.get_active_fvgs(ltf_df, lookback=cfg["fvg_max_age"])
        aligned_fvgs = [f for f in active_fvgs if f["direction"] == htf_trend and f["age"] <= cfg["fvg_max_age"]]

        if not aligned_fvgs:
            return self._no_setup(f"{active_window} — sweep+MSS var, FVG bekleniyor")

        best_fvg = aligned_fvgs[0]

        in_kz = bool(ltf_df["in_kill_zone"].iloc[-1]) if "in_kill_zone" in ltf_df.columns else False
        kz_name = str(ltf_df["kill_zone"].iloc[-1]) if "kill_zone" in ltf_df.columns else ""

        return {
            "setup_valid": True,
            "setup_direction": htf_trend,
            "htf_trend": htf_trend,
            "active_window": active_window,
            "sweep_level": sweep_level,
            "best_fvg": best_fvg,
            "in_kill_zone": in_kz,
            "kill_zone_name": kz_name,
        }

    def get_entry(
        self, df_dict: dict[str, pd.DataFrame], analysis: dict
    ) -> Optional[EntrySetup]:
        if not analysis or not analysis.get("setup_valid"):
            return None

        direction = analysis["setup_direction"]
        sweep_level = analysis["sweep_level"]
        fvg = analysis["best_fvg"]
        cfg = self.get_config()

        entry_price = fvg["midpoint"]

        ltf_df = self._get_tf_by_role(df_dict, "ltf")
        mtf_df = self._get_tf_by_role(df_dict, "mtf")
        if mtf_df is None:
            mtf_df = ltf_df
        atr = calc_atr(ltf_df)

        result = self.calc_structural_sl_tp(direction, entry_price, sweep_level, ltf_df, mtf_df, atr)
        if result is None:
            return None
        stop_loss, tp1, tp2 = result

        # Min target check
        target_dist = abs(tp1 - entry_price) / entry_price * 100
        if target_dist < cfg["min_target_pct"]:
            return None

        rr = calculate_rr(entry_price, stop_loss, tp1)
        if rr < cfg["min_rr"]:
            return None

        dir_str = "long" if direction == 1 else "short"
        return EntrySetup(
            direction=dir_str,
            entry_price=round(entry_price, 8),
            entry_type="limit",
            stop_loss=round(stop_loss, 8),
            take_profit=[round(tp1, 8), round(tp2, 8)],
            trigger_reason=f"Silver Bullet ({analysis['active_window']}): sweep + MSS + FVG",
            metadata={
                "strategy": "silver_bullet",
                "base_confidence": BASE_CONFIDENCE,
                "window": analysis["active_window"],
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
            if col in ltf_df.columns:
                recent = ltf_df[col].iloc[-5:]
                if any(int(v) == -dir_int for v in recent.values if int(v) != 0):
                    return {"action": "close", "reason": f"Ters {col.upper()} on LTF"}
        return None

    def get_status(self, df_dict: dict, config: dict) -> str:
        result = self.analyze(df_dict, config)
        if result and result.get("setup_valid"):
            d = "LONG" if result["setup_direction"] == 1 else "SHORT"
            return f"✅ {d} Silver Bullet ({result['active_window']})"
        if result and result.get("_status"):
            return f"⏳ {result['_status']}"
        return "⏳ Zaman penceresi bekleniyor"

    def _no_setup(self, status: str) -> Optional[dict]:
        return {"setup_valid": False, "_status": status}
