"""
Strategy: Funding Rate Squeeze (Crypto-Specific)

Detects extreme funding rates (crowded trades) and looks for reversal setups.
When funding is extremely positive (longs crowded), look for SHORT.
When funding is extremely negative (shorts crowded), look for LONG.

LONG (negative funding squeeze):
1. Funding rate z-score < -2.0 (extreme negative = shorts crowded)
2. LTF CHoCH or BOS in bullish direction (reversal confirmation)
3. LTF active bullish FVG for entry
4. Entry: FVG midpoint, SL: recent swing low, TP: swing levels

SHORT (positive funding squeeze):
1. Funding rate z-score > 2.0 (extreme positive = longs crowded)
2. LTF CHoCH or BOS in bearish direction
3. Entry via bearish FVG

Base confidence: 70
"""

from typing import Optional

import numpy as np
import pandas as pd

from strategies.base_strategy import BaseStrategy, EntrySetup, calc_atr
from core.utils import get_logger
from core import fvg_detector, market_structure
from core.risk_manager import calculate_rr

logger = get_logger(__name__)

BASE_CONFIDENCE = 70

# z-score thresholds
EXTREME_POSITIVE = 2.0
EXTREME_NEGATIVE = -2.0


class FundingRateSqueeze(BaseStrategy):
    name = "FundingRateSqueeze"
    version = "1.0.0"
    required_timeframes = ["15m", "1h", "4h"]

    def get_config(self) -> dict:
        return {
            "min_rr": 2.0,
            "fvg_max_age": 30,
            "min_funding_history": 20,
        }

    def analyze(
        self, df_dict: dict[str, pd.DataFrame], config: dict
    ) -> Optional[dict]:
        tf = config.get("timeframes", {})
        htf_key = tf.get("htf", "4h")
        mtf_key = tf.get("mtf", "1h")
        ltf_key = tf.get("ltf", "15m")

        ltf_df = df_dict.get(ltf_key)
        if ltf_df is None:
            return None

        # Crypto only
        if config.get("market_type") != "crypto":
            return self._no_setup("Sadece crypto icin")

        # 1. Get funding rate history from config (injected by scanner)
        fr_history = config.get("funding_rate_history")
        if fr_history is None or (isinstance(fr_history, pd.DataFrame) and fr_history.empty):
            return self._no_setup("Funding rate verisi yok")

        cfg = self.get_config()

        # Extract funding rate values
        if isinstance(fr_history, pd.DataFrame):
            if "funding_rate" not in fr_history.columns:
                return self._no_setup("funding_rate kolonu yok")
            rates = fr_history["funding_rate"].dropna().values
        else:
            return self._no_setup("Gecersiz funding rate formati")

        if len(rates) < cfg["min_funding_history"]:
            return self._no_setup(f"Yetersiz funding verisi ({len(rates)}/{cfg['min_funding_history']})")

        # 2. Compute z-score
        mean_rate = float(np.mean(rates))
        std_rate = float(np.std(rates, ddof=1))
        if std_rate == 0:
            return self._no_setup("Funding rate std=0")

        current_rate = float(rates[-1])
        z_score = (current_rate - mean_rate) / std_rate

        # 3. Determine direction based on extreme funding
        if z_score > EXTREME_POSITIVE:
            # Longs crowded → look for SHORT
            direction = -1
        elif z_score < EXTREME_NEGATIVE:
            # Shorts crowded → look for LONG
            direction = 1
        else:
            return self._no_setup(f"Funding notr (z={z_score:.2f})")

        # 4. LTF structural confirmation: CHoCH or BOS in reversal direction
        has_struct_confirm = False
        if "choch" in ltf_df.columns:
            choch_mask = ltf_df["choch"] != 0
            if choch_mask.any():
                # Check last 10 candles for fresh CHoCH
                recent_choch = ltf_df["choch"].iloc[-10:]
                for val in reversed(recent_choch.values):
                    if int(val) == direction:
                        has_struct_confirm = True
                        break

        if not has_struct_confirm and "bos" in ltf_df.columns:
            bos_mask = ltf_df["bos"] != 0
            if bos_mask.any():
                recent_bos = ltf_df["bos"].iloc[-10:]
                for val in reversed(recent_bos.values):
                    if int(val) == direction:
                        has_struct_confirm = True
                        break

        if not has_struct_confirm:
            return self._no_setup(f"Funding extreme (z={z_score:.2f}) ama yapisal onay yok")

        # 5. Find LTF FVG for entry
        active_fvgs = fvg_detector.get_active_fvgs(ltf_df, lookback=cfg["fvg_max_age"])
        aligned_fvgs = [
            f for f in active_fvgs
            if f["direction"] == direction and f["age"] <= cfg["fvg_max_age"]
        ]

        if not aligned_fvgs:
            return self._no_setup(f"Funding extreme + onay var ama FVG yok")

        best_fvg = aligned_fvgs[0]  # Most recent

        # Current funding rate info
        fr_current = config.get("funding_rate")
        current_fr_val = None
        if fr_current and isinstance(fr_current, dict):
            current_fr_val = fr_current.get("fundingRate") or fr_current.get("funding_rate")

        return {
            "setup_valid": True,
            "setup_direction": direction,
            "z_score": round(z_score, 2),
            "current_rate": current_rate,
            "mean_rate": mean_rate,
            "best_fvg": best_fvg,
            "has_choch_bos": True,
            "current_fr_val": current_fr_val,
        }

    def get_entry(
        self, df_dict: dict[str, pd.DataFrame], analysis: dict
    ) -> Optional[EntrySetup]:
        if not analysis or not analysis.get("setup_valid"):
            return None

        direction = analysis["setup_direction"]
        fvg = analysis["best_fvg"]
        z_score = analysis["z_score"]

        entry_price = (fvg["bottom"] + fvg["top"]) / 2
        ltf_df = self._get_tf_by_role(df_dict, "ltf")
        mtf_df = self._get_tf_by_role(df_dict, "mtf")
        if mtf_df is None:
            mtf_df = ltf_df
        atr = calc_atr(ltf_df)

        # Use swing level for SL reference (more structural than FVG boundary)
        swings = market_structure.get_swing_levels(ltf_df, lookback=30)
        if direction == 1:
            lows = swings.get("swing_lows", [])
            ref_level = float(lows[-1][1]) if lows else fvg["bottom"]
        else:
            highs = swings.get("swing_highs", [])
            ref_level = float(highs[-1][1]) if highs else fvg["top"]
        result = self.calc_structural_sl_tp(direction, entry_price, ref_level, ltf_df, mtf_df, atr)
        if result is None:
            return None
        stop_loss, tp1, tp2 = result

        rr = calculate_rr(entry_price, stop_loss, tp1)
        if rr < self.get_config()["min_rr"]:
            return None

        dir_str = "long" if direction == 1 else "short"
        squeeze_type = "Short Squeeze" if direction == 1 else "Long Squeeze"
        return EntrySetup(
            direction=dir_str,
            entry_price=round(entry_price, 8),
            entry_type="limit",
            stop_loss=round(stop_loss, 8),
            take_profit=[round(tp1, 8), round(tp2, 8)],
            trigger_reason=f"Funding {squeeze_type} (z={z_score:.1f})",
            metadata={
                "strategy": "funding_rate_squeeze",
                "base_confidence": BASE_CONFIDENCE,
                "skip_bonuses": ["funding_extreme"],
                "funding_extreme": True,
                "funding_z_score": z_score,
                "funding_rate": analysis.get("current_fr_val"),
            },
        )

    def get_exit(self, df_dict, position, analysis) -> Optional[dict]:
        # Exit if structure reverses back
        ltf_df = self._get_tf_by_role(df_dict, "ltf")
        if ltf_df is None:
            return None
        direction = position.get("direction", "long")
        dir_int = 1 if direction == "long" else -1

        if "choch" in ltf_df.columns:
            recent_choch = ltf_df["choch"].iloc[-5:]
            for val in reversed(recent_choch.values):
                if int(val) != 0 and int(val) != dir_int:
                    return {"action": "close", "reason": "Ters CHoCH (funding squeeze sona erdi)"}
        return None

    def get_status(self, df_dict: dict, config: dict) -> str:
        result = self.analyze(df_dict, config)
        if result and result.get("setup_valid"):
            d = "LONG" if result["setup_direction"] == 1 else "SHORT"
            z = result["z_score"]
            return f"Funding Squeeze {d} (z={z:.1f})"
        if result and result.get("_status"):
            return f"{result['_status']}"
        return "Funding rate analizi bekleniyor"

    def _no_setup(self, status: str) -> Optional[dict]:
        return {"setup_valid": False, "_status": status}
