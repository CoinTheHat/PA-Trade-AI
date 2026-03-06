"""
Strategy 2: ICT Unicorn Model (Breaker Block + FVG Overlap)

Breaker Block overlapping with FVG — two strong signals at one point.
One of the highest win-rate ICT models.

LONG:
1. HTF(4H) bullish trend
2. MTF(1H) bullish breaker block detected:
   - Swing low → swing high → price drops below swing low (lower low)
   - Price reverses up and breaks above swing high → old bearish OB becomes bullish breaker
3. Bullish FVG overlaps with breaker block zone (≥50% overlap = Unicorn Zone)
4. Entry: price pulls back to Unicorn Zone
5. SL: below breaker block bottom
6. TP1: swing high that formed the breaker (1R), TP2: next buyside liquidity (2R)

SHORT: exact inverse.
"""

from typing import Optional
import pandas as pd

from strategies.base_strategy import BaseStrategy, EntrySetup, calc_atr
from core.utils import get_logger
from core import fvg_detector, order_block
from core.risk_manager import calculate_rr

logger = get_logger(__name__)

BASE_CONFIDENCE = 80


class UnicornModel(BaseStrategy):
    name = "UnicornModel"
    version = "1.0.0"
    required_timeframes = ["15m", "1h", "4h"]

    def get_config(self) -> dict:
        return {
            "min_rr": 2.0,
            "min_overlap_pct": 50.0,  # ICT orijinal teorisi: min %50 overlap
            "breaker_max_age": 50,
            "fvg_lookback": 80,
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

        # 1. HTF trend
        htf_trend = int(htf_df["trend"].iloc[-1]) if "trend" in htf_df.columns else 0
        if htf_trend == 0:
            return self._no_setup("HTF ranging")

        # 2. Find breaker blocks on MTF
        cfg = self.get_config()
        if "breaker" not in mtf_df.columns:
            order_block.detect_breaker_blocks(mtf_df)

        breakers = order_block.get_active_breakers(mtf_df, lookback=cfg["breaker_max_age"])
        aligned_breakers = [b for b in breakers if b["direction"] == htf_trend]

        if not aligned_breakers:
            return self._no_setup("Aktif breaker block yok")

        # 3. Find FVGs that overlap with breaker
        active_fvgs = fvg_detector.get_active_fvgs(mtf_df, lookback=cfg["fvg_lookback"])
        aligned_fvgs = [f for f in active_fvgs if f["direction"] == htf_trend]

        if not aligned_fvgs:
            # Also check LTF
            active_fvgs = fvg_detector.get_active_fvgs(ltf_df, lookback=cfg["fvg_lookback"])
            aligned_fvgs = [f for f in active_fvgs if f["direction"] == htf_trend]

        if not aligned_fvgs:
            return self._no_setup("Breaker var ama FVG overlap yok")

        # Find Unicorn Zone: breaker + FVG with ≥50% overlap
        unicorn_zone = None
        best_breaker = None
        best_fvg = None

        for breaker in aligned_breakers:
            for fvg in aligned_fvgs:
                overlap = self._calc_overlap_pct(
                    breaker["bottom"], breaker["top"],
                    fvg["bottom"], fvg["top"]
                )
                if overlap >= cfg["min_overlap_pct"]:
                    # Unicorn zone = intersection of breaker and FVG
                    zone_bottom = max(breaker["bottom"], fvg["bottom"])
                    zone_top = min(breaker["top"], fvg["top"])
                    unicorn_zone = {
                        "top": zone_top,
                        "bottom": zone_bottom,
                        "midpoint": (zone_top + zone_bottom) / 2,
                        "overlap_pct": overlap,
                    }
                    best_breaker = breaker
                    best_fvg = fvg
                    break
            if unicorn_zone:
                break

        if unicorn_zone is None:
            return self._no_setup(f"FVG+Breaker overlap < {cfg['min_overlap_pct']:.0f}%")

        # 4. Check price proximity
        current_price = float(ltf_df["close"].iloc[-1])
        zone_mid = unicorn_zone["midpoint"]
        dist_pct = abs(zone_mid - current_price) / current_price * 100
        if dist_pct > 3.0:
            return self._no_setup(f"Unicorn zone uzak ({dist_pct:.1f}%)")

        in_kz = bool(ltf_df["in_kill_zone"].iloc[-1]) if "in_kill_zone" in ltf_df.columns else False
        kz_name = str(ltf_df["kill_zone"].iloc[-1]) if "kill_zone" in ltf_df.columns else ""

        return {
            "setup_valid": True,
            "setup_direction": htf_trend,
            "htf_trend": htf_trend,
            "unicorn_zone": unicorn_zone,
            "breaker": best_breaker,
            "fvg": best_fvg,
            "in_kill_zone": in_kz,
            "kill_zone_name": kz_name,
        }

    def get_entry(
        self, df_dict: dict[str, pd.DataFrame], analysis: dict
    ) -> Optional[EntrySetup]:
        if not analysis or not analysis.get("setup_valid"):
            return None

        direction = analysis["setup_direction"]
        zone = analysis["unicorn_zone"]
        breaker = analysis["breaker"]

        entry_price = zone["midpoint"]
        ltf_df = self._get_tf_by_role(df_dict, "ltf")
        mtf_df = self._get_tf_by_role(df_dict, "mtf")
        if mtf_df is None:
            mtf_df = ltf_df
        if ltf_df is None:
            return None
        atr = calc_atr(ltf_df)

        ref_level = breaker["bottom"] if direction == 1 else breaker["top"]
        result = self.calc_structural_sl_tp(direction, entry_price, ref_level, ltf_df, mtf_df, atr)
        if result is None:
            return None
        stop_loss, tp1, tp2 = result

        rr = calculate_rr(entry_price, stop_loss, tp1)
        if rr < self.get_config()["min_rr"]:
            return None

        dir_str = "long" if direction == 1 else "short"
        return EntrySetup(
            direction=dir_str,
            entry_price=round(entry_price, 8),
            entry_type="limit",
            stop_loss=round(stop_loss, 8),
            take_profit=[round(tp1, 8), round(tp2, 8)],
            trigger_reason=f"Unicorn Zone: Breaker+FVG overlap ({zone['overlap_pct']:.0f}%)",
            metadata={
                "strategy": "unicorn_model",
                "base_confidence": BASE_CONFIDENCE,
                "overlap_pct": zone["overlap_pct"],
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
            if col in mtf_df.columns:
                recent = mtf_df[col].iloc[-5:]
                if any(int(v) == -dir_int for v in recent.values if int(v) != 0):
                    return {"action": "close", "reason": f"Ters {col.upper()} on MTF"}
        return None

    def get_status(self, df_dict: dict, config: dict) -> str:
        result = self.analyze(df_dict, config)
        if result and result.get("setup_valid"):
            d = "LONG" if result["setup_direction"] == 1 else "SHORT"
            return f"✅ {d} Unicorn Zone aktif"
        if result and result.get("_status"):
            return f"❌ {result['_status']}"
        return "❌ Aktif breaker block yok"

    def _no_setup(self, status: str) -> Optional[dict]:
        return {"setup_valid": False, "_status": status}

    @staticmethod
    def _calc_overlap_pct(a_bot, a_top, b_bot, b_top) -> float:
        """Calculate overlap percentage between two zones."""
        overlap_bot = max(a_bot, b_bot)
        overlap_top = min(a_top, b_top)
        if overlap_top <= overlap_bot:
            return 0.0
        overlap_size = overlap_top - overlap_bot
        smaller_zone = min(a_top - a_bot, b_top - b_bot)
        if smaller_zone <= 0:
            return 0.0
        return (overlap_size / smaller_zone) * 100
