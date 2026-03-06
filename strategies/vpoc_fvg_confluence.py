"""
Strategy: VPOC + FVG Confluence (Crypto-Specific)

Volume Profile + FVG overlap at high-volume-node zones.
Uses OHLCV data to compute VPOC, VAH, VAL and HVN/LVN.

LONG:
1. Compute volume profile on MTF → VPOC, VAH, VAL, HVN zones
2. Price below VPOC (discount zone) → looking for LONG
3. HTF trend bullish
4. LTF has active bullish FVG that overlaps with an HVN zone
5. Entry: FVG midpoint, SL: VAL - buffer, TP1: VPOC, TP2: VAH

SHORT: inverse (price above VPOC, bearish trend, FVG + HVN in premium).

Base confidence: 65
"""

from typing import Optional

import pandas as pd

from strategies.base_strategy import BaseStrategy, EntrySetup, calc_atr
from core.utils import get_logger
from core import fvg_detector, market_structure
from core.risk_manager import calculate_rr
from core.volume_profile import compute_volume_profile

logger = get_logger(__name__)

BASE_CONFIDENCE = 65


class VpocFvgConfluence(BaseStrategy):
    name = "VpocFvgConfluence"
    version = "1.0.0"
    required_timeframes = ["15m", "1h", "4h"]

    def get_config(self) -> dict:
        return {
            "min_rr": 2.0,
            "fvg_max_age": 40,
            "num_bins": 50,
            "value_area_pct": 0.70,
            "vp_lookback": 200,
            "max_entry_dist_pct": 2.0,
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

        # Crypto only
        if config.get("market_type") != "crypto":
            return self._no_setup("Sadece crypto icin")

        cfg = self.get_config()

        # 1. Compute volume profile on MTF
        vp = compute_volume_profile(
            mtf_df,
            num_bins=cfg["num_bins"],
            value_area_pct=cfg["value_area_pct"],
            lookback=cfg["vp_lookback"],
        )
        vpoc = vp["vpoc"]
        vah = vp["vah"]
        val = vp["val"]
        hvn_zones = vp["hvn_zones"]

        if not hvn_zones:
            return self._no_setup("HVN zone bulunamadi")

        # 2. Determine direction from price vs VPOC
        current_price = float(ltf_df["close"].iloc[-1])
        if current_price < vpoc:
            direction = 1  # discount → LONG
        elif current_price > vpoc:
            direction = -1  # premium → SHORT
        else:
            return self._no_setup("Fiyat VPOC uzerinde (notr)")

        # 3. HTF trend must agree
        htf_trend = int(htf_df["trend"].iloc[-1]) if "trend" in htf_df.columns else 0
        if htf_trend == 0:
            return self._no_setup("HTF trend notr")
        if htf_trend != direction:
            return self._no_setup(f"HTF trend ters (htf={htf_trend}, dir={direction})")

        # 4. Find LTF FVG overlapping with an HVN zone
        active_fvgs = fvg_detector.get_active_fvgs(ltf_df, lookback=cfg["fvg_max_age"])
        aligned_fvgs = [
            f for f in active_fvgs
            if f["direction"] == direction and f["age"] <= cfg["fvg_max_age"]
        ]

        if not aligned_fvgs:
            return self._no_setup("Uygun FVG yok")

        # Check FVG + HVN overlap
        best_fvg = None
        best_hvn = None
        for fvg in aligned_fvgs:
            for hvn_bot, hvn_top in hvn_zones:
                ol_bot = max(fvg["bottom"], hvn_bot)
                ol_top = min(fvg["top"], hvn_top)
                if ol_top > ol_bot:
                    best_fvg = fvg
                    best_hvn = (hvn_bot, hvn_top)
                    break
            if best_fvg:
                break

        if best_fvg is None:
            return self._no_setup("FVG + HVN overlap yok")

        # 5. Price proximity check
        entry_zone_mid = (best_fvg["bottom"] + best_fvg["top"]) / 2
        dist_pct = abs(entry_zone_mid - current_price) / current_price * 100
        if dist_pct > cfg["max_entry_dist_pct"]:
            return self._no_setup(f"FVG zone uzak ({dist_pct:.1f}%)")

        # MTF trend for multi-TF data
        mtf_trend = int(mtf_df["trend"].iloc[-1]) if "trend" in mtf_df.columns else 0

        return {
            "setup_valid": True,
            "setup_direction": direction,
            "htf_trend": htf_trend,
            "mtf_trend": mtf_trend,
            "vpoc": vpoc,
            "vah": vah,
            "val": val,
            "best_fvg": best_fvg,
            "best_hvn": best_hvn,
            "entry_zone_mid": entry_zone_mid,
            "hvn_zones": hvn_zones,
        }

    def get_entry(
        self, df_dict: dict[str, pd.DataFrame], analysis: dict
    ) -> Optional[EntrySetup]:
        if not analysis or not analysis.get("setup_valid"):
            return None

        direction = analysis["setup_direction"]
        fvg = analysis["best_fvg"]
        vpoc = analysis["vpoc"]
        vah = analysis["vah"]
        val = analysis["val"]

        entry_price = analysis["entry_zone_mid"]

        ltf_df = self._get_tf_by_role(df_dict, "ltf")
        mtf_df = self._get_tf_by_role(df_dict, "mtf")
        if mtf_df is None:
            mtf_df = ltf_df
        atr = calc_atr(ltf_df)

        ref_level = val if direction == 1 else vah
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
            trigger_reason=f"VPOC+FVG confluence ({dir_str}, HVN overlap)",
            metadata={
                "strategy": "vpoc_fvg_confluence",
                "base_confidence": BASE_CONFIDENCE,
                "skip_bonuses": ["vpoc_confluence"],
                "vpoc_confluence": True,
                "vpoc": vpoc,
                "vah": vah,
                "val": val,
            },
        )

    def get_exit(self, df_dict, position, analysis) -> Optional[dict]:
        htf_df = self._get_tf_by_role(df_dict, "htf")
        if htf_df is None:
            return None
        direction = position.get("direction", "long")
        dir_int = 1 if direction == "long" else -1
        htf_trend = int(htf_df["trend"].iloc[-1]) if "trend" in htf_df.columns else 0
        if htf_trend != 0 and htf_trend != dir_int:
            return {"action": "close", "reason": "HTF trend ters dondu"}
        return None

    def get_status(self, df_dict: dict, config: dict) -> str:
        result = self.analyze(df_dict, config)
        if result and result.get("setup_valid"):
            d = "LONG" if result["setup_direction"] == 1 else "SHORT"
            return f"VPOC+FVG {d} (HVN overlap)"
        if result and result.get("_status"):
            return f"{result['_status']}"
        return "VPOC analizi bekleniyor"

    def _no_setup(self, status: str) -> Optional[dict]:
        return {"setup_valid": False, "_status": status}
