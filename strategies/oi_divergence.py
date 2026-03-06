"""
Strategy: Open Interest Divergence (Crypto-Specific)

Detects divergence between price and open interest to spot trend exhaustion.

BEARISH DIVERGENCE (price HH, OI LH):
1. MTF swing: price makes Higher High
2. OI at those swing points makes Lower High → money exiting
3. LTF CHoCH/BOS bearish confirms reversal
4. Entry: bearish FVG, SL: above divergence high, TP: swing lows

BULLISH DIVERGENCE (price LL, OI HL):
1. MTF swing: price makes Lower Low
2. OI makes Higher Low → absorption / accumulation
3. LTF CHoCH/BOS bullish confirms
4. Entry: bullish FVG

Base confidence: 67
"""

from typing import Optional

import pandas as pd

from strategies.base_strategy import BaseStrategy, EntrySetup, calc_atr
from core.utils import get_logger
from core import fvg_detector, market_structure
from core.risk_manager import calculate_rr

logger = get_logger(__name__)

BASE_CONFIDENCE = 67


class OiDivergence(BaseStrategy):
    name = "OiDivergence"
    version = "1.0.0"
    required_timeframes = ["15m", "1h", "4h"]

    def get_config(self) -> dict:
        return {
            "min_rr": 2.0,
            "fvg_max_age": 30,
            "min_oi_history": 20,
            "swing_lookback": 50,
        }

    def analyze(
        self, df_dict: dict[str, pd.DataFrame], config: dict
    ) -> Optional[dict]:
        tf = config.get("timeframes", {})
        htf_key = tf.get("htf", "4h")
        mtf_key = tf.get("mtf", "1h")
        ltf_key = tf.get("ltf", "15m")

        mtf_df = df_dict.get(mtf_key)
        ltf_df = df_dict.get(ltf_key)
        if mtf_df is None or ltf_df is None:
            return None

        # Crypto only
        if config.get("market_type") != "crypto":
            return self._no_setup("Sadece crypto icin")

        # 1. Get OI history from config (injected by scanner)
        oi_history = config.get("oi_history")
        if oi_history is None or (isinstance(oi_history, pd.DataFrame) and oi_history.empty):
            return self._no_setup("OI verisi yok")

        cfg = self.get_config()

        if not isinstance(oi_history, pd.DataFrame):
            return self._no_setup("Gecersiz OI formati")
        if "open_interest" not in oi_history.columns:
            return self._no_setup("open_interest kolonu yok")

        oi_values = oi_history["open_interest"].dropna().values
        if len(oi_values) < cfg["min_oi_history"]:
            return self._no_setup(f"Yetersiz OI verisi ({len(oi_values)}/{cfg['min_oi_history']})")

        # 2. Find MTF swing highs and lows
        swings = market_structure.get_swing_levels(mtf_df, lookback=cfg["swing_lookback"])
        swing_highs = swings.get("swing_highs", [])  # [(index, price), ...]
        swing_lows = swings.get("swing_lows", [])

        divergence_type = None  # "bearish" or "bullish"
        divergence_points = None

        # 3. Check for bearish divergence: price HH, OI LH
        if len(swing_highs) >= 2:
            sh1_idx, sh1_price = swing_highs[-2]
            sh2_idx, sh2_price = swing_highs[-1]

            if sh2_price > sh1_price:  # Price HH
                # Get OI at those approximate times
                oi1 = self._get_oi_at_index(oi_history, mtf_df, sh1_idx)
                oi2 = self._get_oi_at_index(oi_history, mtf_df, sh2_idx)

                if oi1 is not None and oi2 is not None and oi2 < oi1:
                    # Price HH but OI LH → bearish divergence
                    divergence_type = "bearish"
                    divergence_points = {
                        "swing1": {"idx": sh1_idx, "price": sh1_price, "oi": oi1},
                        "swing2": {"idx": sh2_idx, "price": sh2_price, "oi": oi2},
                    }

        # 4. Check for bullish divergence: price LL, OI HL
        if divergence_type is None and len(swing_lows) >= 2:
            sl1_idx, sl1_price = swing_lows[-2]
            sl2_idx, sl2_price = swing_lows[-1]

            if sl2_price < sl1_price:  # Price LL
                oi1 = self._get_oi_at_index(oi_history, mtf_df, sl1_idx)
                oi2 = self._get_oi_at_index(oi_history, mtf_df, sl2_idx)

                if oi1 is not None and oi2 is not None and oi2 > oi1:
                    # Price LL but OI HL → bullish divergence (absorption)
                    divergence_type = "bullish"
                    divergence_points = {
                        "swing1": {"idx": sl1_idx, "price": sl1_price, "oi": oi1},
                        "swing2": {"idx": sl2_idx, "price": sl2_price, "oi": oi2},
                    }

        if divergence_type is None:
            return self._no_setup("OI divergence yok")

        direction = -1 if divergence_type == "bearish" else 1

        # 5. LTF structural confirmation: CHoCH or BOS in divergence direction
        has_confirm = False
        if "choch" in ltf_df.columns:
            recent_choch = ltf_df["choch"].iloc[-10:]
            for val in reversed(recent_choch.values):
                if int(val) == direction:
                    has_confirm = True
                    break

        if not has_confirm and "bos" in ltf_df.columns:
            recent_bos = ltf_df["bos"].iloc[-10:]
            for val in reversed(recent_bos.values):
                if int(val) == direction:
                    has_confirm = True
                    break

        if not has_confirm:
            return self._no_setup(f"OI {divergence_type} divergence var ama yapisal onay yok")

        # 6. Find LTF FVG for entry
        active_fvgs = fvg_detector.get_active_fvgs(ltf_df, lookback=cfg["fvg_max_age"])
        aligned_fvgs = [
            f for f in active_fvgs
            if f["direction"] == direction and f["age"] <= cfg["fvg_max_age"]
        ]

        if not aligned_fvgs:
            return self._no_setup(f"OI divergence + onay var ama FVG yok")

        best_fvg = aligned_fvgs[0]

        return {
            "setup_valid": True,
            "setup_direction": direction,
            "divergence_type": divergence_type,
            "divergence_points": divergence_points,
            "best_fvg": best_fvg,
            "has_struct_confirm": True,
        }

    def get_entry(
        self, df_dict: dict[str, pd.DataFrame], analysis: dict
    ) -> Optional[EntrySetup]:
        if not analysis or not analysis.get("setup_valid"):
            return None

        direction = analysis["setup_direction"]
        fvg = analysis["best_fvg"]
        div_points = analysis["divergence_points"]
        div_type = analysis["divergence_type"]

        entry_price = (fvg["bottom"] + fvg["top"]) / 2
        ltf_df = self._get_tf_by_role(df_dict, "ltf")
        mtf_df = self._get_tf_by_role(df_dict, "mtf")
        if mtf_df is None:
            mtf_df = ltf_df
        atr = calc_atr(ltf_df)

        if direction == 1:
            ref_level = div_points["swing2"]["price"]  # div_low
        else:
            ref_level = div_points["swing2"]["price"]  # div_high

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
            trigger_reason=f"OI {div_type} divergence ({dir_str})",
            metadata={
                "strategy": "oi_divergence",
                "base_confidence": BASE_CONFIDENCE,
                "skip_bonuses": ["oi_divergence"],
                "oi_divergence": True,
                "divergence_type": div_type,
            },
        )

    def get_exit(self, df_dict, position, analysis) -> Optional[dict]:
        ltf_df = self._get_tf_by_role(df_dict, "ltf")
        if ltf_df is None:
            return None
        direction = position.get("direction", "long")
        dir_int = 1 if direction == "long" else -1

        # Exit if structure reverses
        if "choch" in ltf_df.columns:
            recent_choch = ltf_df["choch"].iloc[-5:]
            for val in reversed(recent_choch.values):
                if int(val) != 0 and int(val) != dir_int:
                    return {"action": "close", "reason": "Ters CHoCH (divergence sona erdi)"}
        return None

    def get_status(self, df_dict: dict, config: dict) -> str:
        result = self.analyze(df_dict, config)
        if result and result.get("setup_valid"):
            d = "LONG" if result["setup_direction"] == 1 else "SHORT"
            dt = result["divergence_type"]
            return f"OI {dt} divergence {d}"
        if result and result.get("_status"):
            return f"{result['_status']}"
        return "OI divergence analizi bekleniyor"

    def _no_setup(self, status: str) -> Optional[dict]:
        return {"setup_valid": False, "_status": status}

    @staticmethod
    def _get_oi_at_index(oi_df: pd.DataFrame, price_df: pd.DataFrame, candle_idx: int) -> Optional[float]:
        """Get approximate OI value at the time of a price candle index.

        Maps the price DataFrame index position to the closest OI timestamp.
        """
        try:
            if candle_idx < 0 or candle_idx >= len(price_df):
                return None

            if "timestamp" in price_df.columns:
                candle_time = price_df["timestamp"].iloc[candle_idx]
            else:
                candle_time = price_df.index[candle_idx]

            # Find closest OI timestamp (with max 12h tolerance)
            if isinstance(oi_df.index, pd.DatetimeIndex):
                nearest_idx = oi_df.index.get_indexer([candle_time], method="nearest")[0]
                if 0 <= nearest_idx < len(oi_df):
                    time_diff = abs((oi_df.index[nearest_idx] - pd.Timestamp(candle_time)).total_seconds())
                    if time_diff <= 12 * 3600:  # Max 12h gap tolerance
                        return float(oi_df["open_interest"].iloc[nearest_idx])
            return None  # No reliable mapping available
        except Exception:
            return None
