"""
Strategy 1: Liquidity Sweep + MSS (Market Structure Shift) + FVG Entry

ICT's most fundamental and tested model.
Liquidity hunt → structure shift → FVG pullback entry.

LONG:
1. HTF(4H) bullish trend (last BOS bullish OR CHoCH bearish→bullish)
2. MTF(1H) sellside liquidity sweep: wick below prev swing low, close above
3. After sweep: MTF MSS/CHoCH — price breaks nearest swing high
4. LTF(15M) bullish FVG forms during MSS move
5. Entry: price pulls back to FVG zone (midpoint or upper half)
6. SL: below sweep low - ATR*0.1 buffer
7. TP1: nearest MTF swing high (1R), TP2: buyside liquidity (2R), TP3: HTF FVG/OB (3R)

SHORT: exact inverse.
"""

from typing import Optional
import numpy as np
import pandas as pd

from strategies.base_strategy import BaseStrategy, EntrySetup, calc_atr
from core.utils import get_logger
from core import fvg_detector, order_block, market_structure
from core.risk_manager import calculate_rr

logger = get_logger(__name__)

BASE_CONFIDENCE = 75


class SweepMssFvg(BaseStrategy):
    name = "SweepMssFvg"
    version = "2.0.0"
    required_timeframes = ["15m", "1h", "4h"]

    def get_config(self) -> dict:
        return {
            "min_rr": 2.0,
            "fvg_min_gap_pct": 0.02,
            "sweep_min_wick_pct": 0.05,
            "sweep_lookback": 25,
            "mss_lookback": 20,
            "fvg_lookback": 30,
        }

    def analyze(
        self, df_dict: dict[str, pd.DataFrame], config: dict
    ) -> Optional[dict]:
        tf = config.get("timeframes", {})
        htf_key = tf.get("htf", "4h")
        mtf_key = tf.get("mtf", "1h")
        ltf_key = tf.get("ltf", "15m")

        htf_df = df_dict.get(htf_key)
        mtf_df = df_dict.get(mtf_key)
        ltf_df = df_dict.get(ltf_key)
        if htf_df is None or mtf_df is None or ltf_df is None:
            return None

        # 1. HTF trend (with fallbacks)
        htf_trend = int(htf_df["trend"].iloc[-1]) if "trend" in htf_df.columns else 0
        if htf_trend == 0:
            # Fallback 1: Check CHoCH for transition
            if "choch" in htf_df.columns:
                choch_mask = htf_df["choch"] != 0
                if choch_mask.any():
                    last_choch = int(htf_df.loc[choch_mask, "choch"].iloc[-1])
                    htf_trend = last_choch
        if htf_trend == 0:
            # Fallback 2: Use MTF trend if HTF is ranging
            mtf_trend = int(mtf_df["trend"].iloc[-1]) if "trend" in mtf_df.columns else 0
            if mtf_trend != 0:
                htf_trend = mtf_trend
        if htf_trend == 0:
            # Fallback 3: Use last BOS direction on HTF
            if "bos" in htf_df.columns:
                bos_mask = htf_df["bos"] != 0
                if bos_mask.any():
                    htf_trend = int(htf_df.loc[bos_mask, "bos"].iloc[-1])
        if htf_trend == 0:
            return self._no_setup("HTF ranging (no trend/choch/bos)")

        # 2. MTF sellside/buyside sweep
        cfg = self.get_config()
        lookback = cfg["sweep_lookback"]
        mtf_recent = mtf_df.iloc[-lookback:]
        current_price = float(ltf_df["close"].iloc[-1])

        sweep_found = False
        sweep_level = 0.0
        sweep_idx = -1

        if "sweep" in mtf_recent.columns:
            # For LONG: need sellside sweep (-1)
            # For SHORT: need buyside sweep (1)
            target_sweep = -1 if htf_trend == 1 else 1
            sweep_vals = mtf_recent["sweep"].values
            mask_arr = sweep_vals == target_sweep
            if mask_arr.any():
                # Use positional indexing to avoid duplicate DatetimeIndex crashes
                rel_pos = int(np.where(mask_arr)[0][-1])
                sweep_price_vals = mtf_recent["sweep_price"].values
                sweep_level = float(sweep_price_vals[rel_pos])
                sweep_wick_vals = mtf_recent["sweep_wick_pct"].values if "sweep_wick_pct" in mtf_recent.columns else None
                sweep_wick = float(sweep_wick_vals[rel_pos]) if sweep_wick_vals is not None else 0.5
                if sweep_wick >= cfg["sweep_min_wick_pct"]:
                    sweep_found = True
                    sweep_idx = len(mtf_df) - lookback + rel_pos

        if not sweep_found:
            return self._no_setup("No qualifying sweep on MTF")

        # 3. MSS after sweep — BOS or CHoCH in trend direction
        mss_lookback = cfg["mss_lookback"]
        mtf_after = mtf_df.iloc[sweep_idx + 1:sweep_idx + 1 + mss_lookback]

        mss_found = False
        mss_level = 0.0
        if "bos" in mtf_after.columns:
            bos_vals = mtf_after["bos"].values
            bos_mask = bos_vals == htf_trend
            if bos_mask.any():
                mss_found = True
                pos = int(np.where(bos_mask)[0][-1])
                mss_level = float(mtf_after["close"].values[pos])
        if not mss_found and "choch" in mtf_after.columns:
            choch_vals = mtf_after["choch"].values
            choch_mask = choch_vals == htf_trend
            if choch_mask.any():
                mss_found = True
                pos = int(np.where(choch_mask)[0][-1])
                mss_level = float(mtf_after["close"].values[pos])

        if not mss_found:
            return self._no_setup("No MSS after sweep")

        # 4. LTF FVG in direction
        fvg_lookback = cfg["fvg_lookback"]
        active_fvgs = fvg_detector.get_active_fvgs(ltf_df, lookback=fvg_lookback)
        aligned_fvgs = [f for f in active_fvgs if f["direction"] == htf_trend]

        if not aligned_fvgs:
            return self._no_setup("No aligned FVG on LTF")

        # Check FVG min gap
        best_fvg = None
        for fvg in aligned_fvgs:
            gap = fvg.get("gap_pct", 0)
            if gap >= cfg["fvg_min_gap_pct"]:
                best_fvg = fvg
                break

        if best_fvg is None:
            return self._no_setup("FVG too small")

        # 5. Check price proximity to FVG
        fvg_mid = best_fvg["midpoint"]
        fvg_top = best_fvg["top"]
        fvg_bot = best_fvg["bottom"]

        # Price should be near or in the FVG zone for entry
        if htf_trend == 1:
            # For LONG: price should be near FVG from above (pulling back)
            in_zone = current_price <= fvg_top * 1.005 and current_price >= fvg_bot * 0.995
        else:
            # For SHORT: price should be near FVG from below
            in_zone = current_price >= fvg_bot * 0.995 and current_price <= fvg_top * 1.005

        # Also allow if price is close to the zone
        dist_pct = abs(fvg_mid - current_price) / current_price * 100
        near_zone = dist_pct <= 1.5

        if not in_zone and not near_zone:
            return self._no_setup("Price not near FVG zone")

        # Kill zone check
        in_kz = bool(ltf_df["in_kill_zone"].iloc[-1]) if "in_kill_zone" in ltf_df.columns else False
        kz_name = str(ltf_df["kill_zone"].iloc[-1]) if "kill_zone" in ltf_df.columns else ""

        # HTF OB confluence check
        htf_obs = order_block.get_active_obs(htf_df, lookback=100)
        htf_ob_confluence = any(
            ob["direction"] == htf_trend and ob["bottom"] <= fvg_top and ob["top"] >= fvg_bot
            for ob in htf_obs
        )

        return {
            "setup_valid": True,
            "setup_direction": htf_trend,
            "htf_trend": htf_trend,
            "sweep_level": sweep_level,
            "mss_level": mss_level,
            "best_fvg": best_fvg,
            "in_kill_zone": in_kz,
            "kill_zone_name": kz_name,
            "htf_ob_confluence": htf_ob_confluence,
        }

    def get_entry(
        self, df_dict: dict[str, pd.DataFrame], analysis: dict
    ) -> Optional[EntrySetup]:
        if not analysis or not analysis.get("setup_valid"):
            return None

        direction = analysis["setup_direction"]
        sweep_level = analysis["sweep_level"]
        fvg = analysis["best_fvg"]
        fvg_mid = fvg["midpoint"]

        # Entry at FVG midpoint
        entry_price = fvg_mid

        ltf_df = self._get_tf_by_role(df_dict, "ltf")
        mtf_df = self._get_tf_by_role(df_dict, "mtf")
        if mtf_df is None:
            mtf_df = ltf_df
        atr = calc_atr(ltf_df)

        result = self.calc_structural_sl_tp(direction, entry_price, sweep_level, ltf_df, mtf_df, atr)
        if result is None:
            return None
        stop_loss, tp1, tp2 = result

        rr = calculate_rr(entry_price, stop_loss, tp1)
        if rr < self.get_config()["min_rr"]:
            return None

        dir_str = "long" if direction == 1 else "short"
        reason = f"Sweep @ ${sweep_level:,.2f} + MSS + FVG entry @ ${entry_price:,.2f}"

        return EntrySetup(
            direction=dir_str,
            entry_price=round(entry_price, 8),
            entry_type="limit",
            stop_loss=round(stop_loss, 8),
            take_profit=[round(tp1, 8), round(tp2, 8)],
            trigger_reason=reason,
            metadata={
                "strategy": "sweep_mss_fvg",
                "base_confidence": BASE_CONFIDENCE,
                "skip_bonuses": ["recent_sweep"],
                "in_kill_zone": analysis.get("in_kill_zone", False),
                "kill_zone_name": analysis.get("kill_zone_name", ""),
                "htf_ob_confluence": analysis.get("htf_ob_confluence", False),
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
        """Return human-readable status for /analyze display."""
        result = self.analyze(df_dict, config)
        if result and result.get("setup_valid"):
            d = "LONG" if result["setup_direction"] == 1 else "SHORT"
            return f"✅ {d} setup aktif — Sweep+MSS+FVG"
        if result and result.get("_status"):
            return f"⏳ {result['_status']}"
        # Provide more context
        tf = config.get("timeframes", {})
        htf_df = df_dict.get(tf.get("htf", "4h"))
        mtf_df = df_dict.get(tf.get("mtf", "1h"))
        if htf_df is not None and "trend" in htf_df.columns:
            t = int(htf_df["trend"].iloc[-1])
            if t == 0:
                return "⏳ HTF ranging — trend bekleniyor"
        if mtf_df is not None and "sweep" in mtf_df.columns:
            recent = mtf_df["sweep"].iloc[-20:]
            if (recent != 0).any():
                return "⏳ Sweep var — MSS bekleniyor"
        return "⏳ Sweep bekleniyor"

    def _no_setup(self, status: str) -> Optional[dict]:
        """Return None but save status for get_status."""
        return {"setup_valid": False, "_status": status}
