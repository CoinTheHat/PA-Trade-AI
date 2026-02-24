"""
Strategy 6: Trend Pullback — Fallback Strategy

Simple trend-continuation fallback. Activates when all 5 primary ICT strategies
fail to produce a signal. Requires:
- 2/3 TF trend alignment (HTF + at least one other)
- Price near active OB OR FVG (either one, not both required)
- R:R >= 1.5

Lower confidence (base 45) but higher frequency.

LONG:
1. 2/3 TF bullish (HTF must be bullish)
2. Active bullish OB or FVG on LTF/MTF within 3% of price
3. Entry: OB/FVG midpoint or edge
4. SL: below OB/FVG + ATR buffer
5. TP1: nearest swing high (1R+), TP2: 2R, TP3: 3R

SHORT: inverse.
"""

from typing import Optional
import numpy as np
import pandas as pd

from strategies.base_strategy import BaseStrategy, EntrySetup, calc_atr
from core.utils import get_logger
from core import fvg_detector, order_block, market_structure

logger = get_logger(__name__)

BASE_CONFIDENCE = 45


class TrendPullback(BaseStrategy):
    name = "TrendPullback"
    version = "1.0.0"
    required_timeframes = ["15m", "1h", "4h"]

    def get_config(self) -> dict:
        return {
            "min_rr": 2.5,
            "proximity_pct": 1.5,
            "ob_lookback": 80,
            "fvg_lookback": 40,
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

        # 1. HTF trend must exist (required)
        htf_trend = int(htf_df["trend"].iloc[-1]) if "trend" in htf_df.columns else 0
        if htf_trend == 0:
            # Fallback: check last BOS
            if "bos" in htf_df.columns:
                bos_mask = htf_df["bos"] != 0
                if bos_mask.any():
                    htf_trend = int(htf_df.loc[bos_mask, "bos"].iloc[-1])
        if htf_trend == 0:
            return self._no_setup("HTF trend yok")

        # 2. At least 1 more TF aligned (2/3 minimum)
        mtf_trend = int(mtf_df["trend"].iloc[-1]) if "trend" in mtf_df.columns else 0
        ltf_trend = int(ltf_df["trend"].iloc[-1]) if "trend" in ltf_df.columns else 0

        aligned_count = 1  # HTF already aligned
        if mtf_trend == htf_trend:
            aligned_count += 1
        if ltf_trend == htf_trend:
            aligned_count += 1

        # Require at least 2 active TFs aligned (ranging/neutral doesn't count)
        if aligned_count < 2:
            return self._no_setup(f"TF alignment yetersiz ({aligned_count}/3 aktif hizali)")

        direction = htf_trend
        cfg = self.get_config()
        current_price = float(ltf_df["close"].iloc[-1])

        # 3. Find nearest OB or FVG (either one sufficient)
        entry_zone = None
        entry_source = None

        # Check LTF OBs first
        active_obs = order_block.get_active_obs(ltf_df, lookback=cfg["ob_lookback"])
        aligned_obs = [ob for ob in active_obs if ob["direction"] == direction]

        for ob in aligned_obs:
            mid = (ob["top"] + ob["bottom"]) / 2
            dist_pct = abs(mid - current_price) / current_price * 100
            if dist_pct <= cfg["proximity_pct"]:
                entry_zone = {
                    "top": ob["top"],
                    "bottom": ob["bottom"],
                    "midpoint": mid,
                    "source": "OB",
                    "strength": ob.get("strength", 0.5),
                }
                entry_source = "OB"
                break

        # Check MTF OBs if no LTF OB found
        if entry_zone is None:
            mtf_obs = order_block.get_active_obs(mtf_df, lookback=cfg["ob_lookback"])
            aligned_mtf_obs = [ob for ob in mtf_obs if ob["direction"] == direction]
            for ob in aligned_mtf_obs:
                mid = (ob["top"] + ob["bottom"]) / 2
                dist_pct = abs(mid - current_price) / current_price * 100
                if dist_pct <= cfg["proximity_pct"]:
                    entry_zone = {
                        "top": ob["top"],
                        "bottom": ob["bottom"],
                        "midpoint": mid,
                        "source": "OB (MTF)",
                        "strength": ob.get("strength", 0.5),
                    }
                    entry_source = "OB"
                    break

        # Check FVGs if no OB found
        if entry_zone is None:
            active_fvgs = fvg_detector.get_active_fvgs(ltf_df, lookback=cfg["fvg_lookback"])
            aligned_fvgs = [f for f in active_fvgs if f["direction"] == direction]

            for fvg in aligned_fvgs:
                dist_pct = abs(fvg["midpoint"] - current_price) / current_price * 100
                if dist_pct <= cfg["proximity_pct"]:
                    entry_zone = {
                        "top": fvg["top"],
                        "bottom": fvg["bottom"],
                        "midpoint": fvg["midpoint"],
                        "source": "FVG",
                        "strength": 0.5,
                    }
                    entry_source = "FVG"
                    break

        if entry_zone is None:
            return self._no_setup("Yakin OB/FVG yok")

        # --- NEW PULLBACK & TRIGGER LOGIC ---
        ltf_confirmed = False
        conf_reason = ""

        # 1. Require LTF structure shift (CHoCH/BOS) to confirm the pullback ended
        for col in ("choch", "bos"):
            if col in ltf_df.columns and (ltf_df[col].iloc[-8:] == direction).any():
                ltf_confirmed = True
                conf_reason = f"LTF {col.upper()}"
                break
                
        # 2. Or require a liquidity sweep rejection candle at the POI
        if not ltf_confirmed and "sweep" in ltf_df.columns:
            if (ltf_df["sweep"].iloc[-4:] == direction).any():
                ltf_confirmed = True
                conf_reason = "LTF Sweep Rejection"

        if not ltf_confirmed:
            return self._no_setup(f"POI temas var ({entry_source}) ama LTF donus onayi yok (Bicak tutulmaz)")

        in_kz = bool(ltf_df["in_kill_zone"].iloc[-1]) if "in_kill_zone" in ltf_df.columns else False
        kz_name = str(ltf_df["kill_zone"].iloc[-1]) if "kill_zone" in ltf_df.columns else ""

        return {
            "setup_valid": True,
            "setup_direction": direction,
            "htf_trend": htf_trend,
            "mtf_trend": mtf_trend,
            "ltf_trend": ltf_trend,
            "aligned_count": aligned_count,
            "entry_zone": entry_zone,
            "entry_source": entry_source,
            "confirmation": conf_reason,
            "in_kill_zone": in_kz,
            "kill_zone_name": kz_name,
        }

    def get_entry(
        self, df_dict: dict[str, pd.DataFrame], analysis: dict
    ) -> Optional[EntrySetup]:
        if not analysis or not analysis.get("setup_valid"):
            return None

        direction = analysis["setup_direction"]
        zone = analysis["entry_zone"]
        cfg = self.get_config()

        entry_price = zone["midpoint"]
        ltf_df = self._get_tf_by_role(df_dict, "ltf")
        mtf_df = self._get_tf_by_role(df_dict, "mtf")
        if mtf_df is None:
            mtf_df = ltf_df
        atr = calc_atr(ltf_df)

        # Min zone size check — reject tiny zones
        zone_size_pct = (zone["top"] - zone["bottom"]) / entry_price * 100
        if zone_size_pct < 0.1:
            return None

        # --- INTELLIGENT STOP LOSS LOGIC ---
        # Instead of placing SL tightly under the OB, place it under the actual swing low of the pullback
        swings = market_structure.get_swing_levels(ltf_df, lookback=30)
        lows = swings.get("swing_lows", [])
        highs = swings.get("swing_highs", [])
        
        if direction == 1 and lows:
            ref_level = float(lows[-1][1])
            # Ensure SL is not placed artificially high if the zone bottom is deeper
            ref_level = min(ref_level, float(zone["bottom"])) 
        elif direction == -1 and highs:
            ref_level = float(highs[-1][1])
            # Ensure SL is not placed artificially low if the zone top is higher
            ref_level = max(ref_level, float(zone["top"]))
        else:
            ref_level = zone["bottom"] if direction == 1 else zone["top"]

        result = self.calc_structural_sl_tp(direction, entry_price, ref_level, ltf_df, mtf_df, atr)
        if result is None:
            return None
        stop_loss, tp1, tp2 = result

        from core.risk_manager import calculate_rr
        rr = calculate_rr(entry_price, stop_loss, tp1)
        if rr < cfg["min_rr"]:
            return None

        dir_str = "long" if direction == 1 else "short"
        return EntrySetup(
            direction=dir_str,
            entry_price=round(entry_price, 8),
            entry_type="market", # Enter at market since LTF confirmation just printed
            stop_loss=round(stop_loss, 8),
            take_profit=[round(tp1, 8), round(tp2, 8)],
            trigger_reason=f"Trend Pullback: {analysis['entry_source']} + {analysis['confirmation']} @ ${entry_price:,.2f} ({analysis['aligned_count']}/3 TF)",
            metadata={
                "strategy": "trend_pullback",
                "base_confidence": BASE_CONFIDENCE,
                "entry_source": analysis["entry_source"],
                "aligned_count": analysis["aligned_count"],
                "in_kill_zone": analysis.get("in_kill_zone", False),
                "kill_zone_name": analysis.get("kill_zone_name", ""),
            },
        )

    def get_exit(self, df_dict, position, analysis) -> Optional[dict]:
        htf_df = self._get_tf_by_role(df_dict, "htf")
        if htf_df is None:
            return None
        direction = position.get("direction", "long")
        dir_int = 1 if direction == "long" else -1

        # Exit if HTF trend reverses
        htf_trend = int(htf_df["trend"].iloc[-1]) if "trend" in htf_df.columns else 0
        if htf_trend != 0 and htf_trend != dir_int:
            return {"action": "close", "reason": "HTF trend tersine dondu"}
        return None

    def get_status(self, df_dict: dict, config: dict) -> str:
        result = self.analyze(df_dict, config)
        if result and result.get("setup_valid"):
            d = "LONG" if result["setup_direction"] == 1 else "SHORT"
            src = result.get("entry_source", "?")
            conf = result.get("confirmation", "")
            return f"✅ {d} Trend Pullback ({src} + {conf}, {result['aligned_count']}/3 TF)"
        if result and result.get("_status"):
            return f"⏳ {result['_status']}"
        return "⏳ Trend alignment bekleniyor"

    def _no_setup(self, status: str) -> Optional[dict]:
        return {"setup_valid": False, "_status": status}
