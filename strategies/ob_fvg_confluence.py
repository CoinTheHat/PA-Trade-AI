"""
Strategy 5: OB + FVG Confluence Trend Continuation

Trend continuation model. Entry where OB and FVG overlap in the direction of all timeframes.
Simplest and most frequent signal generator, but requires strict trend alignment.

LONG:
1. ALL timeframes bullish: HTF(4H) + MTF(1H) + LTF(15M) = 3/3 alignment
2. MTF(1H) last BOS is bullish (trend continuing)
3. LTF(15M) active (unmitigated) bullish OB
4. Same zone has active bullish FVG overlapping with OB
5. Premium/Discount: entry zone in discount (below 50% of dealing range)
6. Entry: price pulls back to OB+FVG overlap zone
7. SL: below OB bottom
8. TP1: last swing high (1R), TP2: dealing range high / premium zone (2R+)

SHORT: inverse (all TF bearish, OB+FVG overlap in premium zone).
"""

from typing import Optional
import pandas as pd

from strategies.base_strategy import BaseStrategy, EntrySetup, calc_atr
from core.utils import get_logger
from core import fvg_detector, order_block, market_structure
from core.risk_manager import calculate_rr

logger = get_logger(__name__)

BASE_CONFIDENCE = 70


class ObFvgConfluence(BaseStrategy):
    name = "ObFvgConfluence"
    version = "1.0.0"
    required_timeframes = ["15m", "1h", "4h"]

    def get_config(self) -> dict:
        return {
            "min_rr": 2.0,
            "ob_max_age": 50,
            "fvg_max_age": 30,
            "ob_min_strength": 0.3,  # above average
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

        # 1. TF alignment check (2/3 sufficient, majority vote)
        htf_trend = int(htf_df["trend"].iloc[-1]) if "trend" in htf_df.columns else 0
        mtf_trend = int(mtf_df["trend"].iloc[-1]) if "trend" in mtf_df.columns else 0
        ltf_trend = int(ltf_df["trend"].iloc[-1]) if "trend" in ltf_df.columns else 0

        trends = [htf_trend, mtf_trend, ltf_trend]
        nonzero = [t for t in trends if t != 0]

        if len(nonzero) < 2:
            return self._no_setup(f"{len(nonzero)}/3 TF alignment (en az 2 gerekli)")

        # Direction by majority vote (reject ties)
        total = sum(nonzero)
        if total == 0:
            return self._no_setup("TF conflict: yonler esit, net yonelim yok")
        direction = 1 if total > 0 else -1

        # Count aligned TFs for confidence adjustment
        aligned_count = sum(1 for t in nonzero if t == direction)
        if aligned_count < 2:
            return self._no_setup(f"TF conflict: HTF={htf_trend} MTF={mtf_trend} LTF={ltf_trend}")

        # 3/3 alignment gets confidence bonus (applied later in metadata)
        full_alignment = (len(nonzero) == 3 and all(t == direction for t in nonzero))

        # 2. MTF last BOS must be in direction
        if "bos" in mtf_df.columns:
            bos_mask = mtf_df["bos"] != 0
            if bos_mask.any():
                last_bos = int(mtf_df.loc[bos_mask, "bos"].iloc[-1])
                if last_bos != direction:
                    return self._no_setup("MTF son BOS ters yonde")

        # 3. Find OB on LTF
        cfg = self.get_config()
        active_obs = order_block.get_active_obs(ltf_df, lookback=cfg["ob_max_age"])
        aligned_obs = [
            ob for ob in active_obs
            if ob["direction"] == direction
            and ob["age"] <= cfg["ob_max_age"]
            and ob["strength"] >= cfg["ob_min_strength"]
        ]

        if not aligned_obs:
            return self._no_setup("Uygun OB yok (yas/guc/yon)")

        # 4. Find FVG overlapping with OB
        active_fvgs = fvg_detector.get_active_fvgs(ltf_df, lookback=cfg["fvg_max_age"])
        aligned_fvgs = [f for f in active_fvgs if f["direction"] == direction and f["age"] <= cfg["fvg_max_age"]]

        if not aligned_fvgs:
            return self._no_setup("OB var ama FVG overlap yok")

        # Find overlap
        best_ob = None
        best_fvg = None
        overlap_zone = None

        for ob in aligned_obs:
            for fvg in aligned_fvgs:
                # Check overlap
                ol_bot = max(ob["bottom"], fvg["bottom"])
                ol_top = min(ob["top"], fvg["top"])
                if ol_top > ol_bot:
                    overlap_zone = {
                        "top": ol_top,
                        "bottom": ol_bot,
                        "midpoint": (ol_top + ol_bot) / 2,
                    }
                    best_ob = ob
                    best_fvg = fvg
                    break
            if overlap_zone:
                break

        if overlap_zone is None:
            return self._no_setup("OB+FVG overlap yok")

        # 5. Premium/Discount check
        current_price = float(ltf_df["close"].iloc[-1])
        swings = market_structure.get_swing_levels(ltf_df, lookback=80)
        atr_check = calc_atr(ltf_df)

        # Dealing range = recent swing high to swing low (5 swings for stability)
        if swings["swing_highs"] and swings["swing_lows"]:
            recent_high = max(p for _, p in swings["swing_highs"][-5:]) if swings["swing_highs"] else current_price
            recent_low = min(p for _, p in swings["swing_lows"][-5:]) if swings["swing_lows"] else current_price
            dealing_range = recent_high - recent_low
            # If range is too narrow (< 2x ATR), treat as neutral
            if atr_check > 0 and dealing_range < atr_check * 2:
                dealing_range_mid = current_price
            else:
                dealing_range_mid = (recent_high + recent_low) / 2

            if direction == 1:
                # LONG: entry should be in discount (below 50%)
                if overlap_zone["midpoint"] > dealing_range_mid:
                    return self._no_setup("OB+FVG premium zone'da (discount gerekli)")
            else:
                # SHORT: entry should be in premium (above 50%)
                if overlap_zone["midpoint"] < dealing_range_mid:
                    return self._no_setup("OB+FVG discount zone'da (premium gerekli)")
        else:
            dealing_range_mid = current_price

        # 6. Check price proximity
        zone_mid = overlap_zone["midpoint"]
        dist_pct = abs(zone_mid - current_price) / current_price * 100
        if dist_pct > 2.0:
            return self._no_setup(f"OB+FVG zone uzak ({dist_pct:.1f}%)")

        in_kz = bool(ltf_df["in_kill_zone"].iloc[-1]) if "in_kill_zone" in ltf_df.columns else False
        kz_name = str(ltf_df["kill_zone"].iloc[-1]) if "kill_zone" in ltf_df.columns else ""

        return {
            "setup_valid": True,
            "setup_direction": direction,
            "htf_trend": htf_trend,
            "mtf_trend": mtf_trend,
            "ltf_trend": ltf_trend,
            "overlap_zone": overlap_zone,
            "best_ob": best_ob,
            "best_fvg": best_fvg,
            "dealing_range_mid": dealing_range_mid,
            "in_kill_zone": in_kz,
            "kill_zone_name": kz_name,
            "fvg_ob_overlap": True,
            "full_alignment": full_alignment,
        }

    def get_entry(
        self, df_dict: dict[str, pd.DataFrame], analysis: dict
    ) -> Optional[EntrySetup]:
        if not analysis or not analysis.get("setup_valid"):
            return None

        direction = analysis["setup_direction"]
        zone = analysis["overlap_zone"]
        ob = analysis["best_ob"]

        entry_price = zone["midpoint"]
        ltf_df = self._get_tf_by_role(df_dict, "ltf")
        mtf_df = self._get_tf_by_role(df_dict, "mtf")
        if mtf_df is None:
            mtf_df = ltf_df
        atr = calc_atr(ltf_df)

        ref_level = ob["bottom"] if direction == 1 else ob["top"]
        result = self.calc_structural_sl_tp(direction, entry_price, ref_level, ltf_df, mtf_df, atr)
        if result is None:
            return None
        stop_loss, tp1, tp2 = result

        rr = calculate_rr(entry_price, stop_loss, tp1)
        if rr < self.get_config()["min_rr"]:
            return None

        dir_str = "long" if direction == 1 else "short"
        full_align = analysis.get("full_alignment", False)
        align_label = "3/3" if full_align else "2/3"
        return EntrySetup(
            direction=dir_str,
            entry_price=round(entry_price, 8),
            entry_type="limit",
            stop_loss=round(stop_loss, 8),
            take_profit=[round(tp1, 8), round(tp2, 8)],
            trigger_reason=f"OB+FVG confluence ({align_label} TF aligned {dir_str})",
            metadata={
                "strategy": "ob_fvg_confluence",
                "base_confidence": BASE_CONFIDENCE,
                "skip_bonuses": ["fvg_ob_overlap"],
                "ob_strength": ob["strength"],
                "fvg_ob_overlap": True,
                "in_kill_zone": analysis.get("in_kill_zone", False),
                "kill_zone_name": analysis.get("kill_zone_name", ""),
            },
        )

    def get_exit(self, df_dict, position, analysis) -> Optional[dict]:
        # Exit when HTF trend reverses OR MTF gives counter-trend BOS/CHoCH
        htf_df = self._get_tf_by_role(df_dict, "htf")
        mtf_df = self._get_tf_by_role(df_dict, "mtf")
        if htf_df is None or mtf_df is None:
            return None

        direction = position.get("direction", "long")
        dir_int = 1 if direction == "long" else -1

        # HTF trend reversal = immediate exit
        htf_trend = int(htf_df["trend"].iloc[-1]) if "trend" in htf_df.columns else 0
        if htf_trend == -dir_int:
            return {"action": "close", "reason": "HTF trend tersine dondu"}

        # MTF counter-trend BOS/CHoCH (son 5 bar)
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
            align = "3/3" if result.get("full_alignment") else "2/3"
            return f"✅ {d} OB+FVG confluence ({align} aligned)"
        if result and result.get("_status"):
            return f"⚠️ {result['_status']}"
        return "⚠️ TF alignment bekleniyor"

    def _no_setup(self, status: str) -> Optional[dict]:
        return {"setup_valid": False, "_status": status}
