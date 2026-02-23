"""
Strategy 3: Power of Three — AMD (Accumulation Manipulation Distribution)

Session-independent price action strategy.
Finds consolidation (accumulation) → fake breakout (manipulation) → real move (distribution).

LONG:
1. HTF(4H) bullish bias
2. Accumulation: MTF consolidation range detected (low volatility zone, width 0.3-4% of price)
3. Manipulation: price sweeps range LOW (fake breakout down), wick below, close inside
4. Distribution entry: price returns to upper half of range, LTF FVG/OB pullback
5. SL: below manipulation low
6. TP1: measured move (range width above range high), TP2: 2R from entry

SHORT: inverse (manipulation sweeps range HIGH, distribution moves down).
"""

from typing import Optional
import numpy as np
import pandas as pd

from strategies.base_strategy import BaseStrategy, EntrySetup, calc_atr
from core.utils import get_logger
from core import fvg_detector, order_block, market_structure

logger = get_logger(__name__)

BASE_CONFIDENCE = 65

# Consolidation detection parameters
CONSOL_MIN_BARS = 6       # Minimum bars for a valid consolidation
CONSOL_MAX_BARS = 30      # Maximum lookback for consolidation search
CONSOL_ATR_RATIO = 0.6    # Range must be < 60% of ATR*bars to qualify as tight


class PowerOfThree(BaseStrategy):
    name = "PowerOfThree"
    version = "2.0.0"
    required_timeframes = ["15m", "1h", "4h"]

    def get_config(self) -> dict:
        return {
            "min_rr": 2.0,
            "range_min_pct": 0.3,
            "range_max_pct": 4.0,
            "sweep_min_wick_pct": 15.0,  # % of range width
        }

    def _find_consolidation(self, mtf_df: pd.DataFrame, current_price: float) -> tuple:
        """Find the most recent consolidation (tight range) on MTF.

        Returns (range_high, range_low) or (None, None) if not found.
        Scans backwards from the most recent candle looking for a cluster
        of bars within a narrow range.
        """
        if len(mtf_df) < CONSOL_MIN_BARS + 5:
            return None, None

        cfg = self.get_config()
        best_high = None
        best_low = None
        best_score = 0  # tighter range + more bars = better

        # Slide a window backwards to find consolidation zones
        for end_idx in range(len(mtf_df) - 1, CONSOL_MIN_BARS - 1, -1):
            for length in range(CONSOL_MIN_BARS, min(CONSOL_MAX_BARS, end_idx) + 1):
                start_idx = end_idx - length + 1
                window = mtf_df.iloc[start_idx:end_idx + 1]

                high = float(window["high"].max())
                low = float(window["low"].min())
                range_width = high - low
                range_pct = (range_width / current_price) * 100

                if range_pct < cfg["range_min_pct"] or range_pct > cfg["range_max_pct"]:
                    continue

                # Check tightness: most candles should stay within the range
                # (i.e., it's a real consolidation, not a wide swing)
                body_sizes = (window["close"] - window["open"]).abs()
                avg_body = float(body_sizes.mean())
                if avg_body > 0 and range_width / avg_body < 2:
                    continue  # Range is barely wider than average body — not consolidation

                # Score: prefer tighter ranges with more bars (more coiled = bigger move)
                tightness = 1.0 / (range_pct + 0.1)
                score = length * tightness

                if score > best_score:
                    best_score = score
                    best_high = high
                    best_low = low

            # Stop scanning too far back — we want recent consolidation
            if best_high is not None and end_idx < len(mtf_df) - CONSOL_MAX_BARS:
                break

        return best_high, best_low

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

        # 1. HTF bias
        htf_trend = int(htf_df["trend"].iloc[-1]) if "trend" in htf_df.columns else 0
        if htf_trend == 0:
            return self._no_setup("HTF trend ranging")

        cfg = self.get_config()
        current_price = float(ltf_df["close"].iloc[-1])

        # 2. Find accumulation (consolidation range) — session-independent
        range_high, range_low = self._find_consolidation(mtf_df, current_price)

        if range_high is None or range_low is None:
            return self._no_setup("Konsolidasyon bulunamadi")

        range_width = range_high - range_low
        range_pct = (range_width / current_price) * 100

        # 3. Manipulation detection — sweep of consolidation boundary
        min_wick = range_width * (cfg["sweep_min_wick_pct"] / 100)
        manipulation_found = False
        manipulation_level = 0.0

        lookback = min(20, len(mtf_df))
        recent = mtf_df.iloc[-lookback:]

        if htf_trend == 1:
            # Bullish: need sweep below range low (fake breakout down)
            for i in range(len(recent)):
                low = float(recent["low"].iloc[i])
                close = float(recent["close"].iloc[i])
                if low < range_low and close >= range_low:
                    wick_below = range_low - low
                    if wick_below >= min_wick:
                        manipulation_found = True
                        manipulation_level = low
        else:
            # Bearish: need sweep above range high (fake breakout up)
            for i in range(len(recent)):
                high = float(recent["high"].iloc[i])
                close = float(recent["close"].iloc[i])
                if high > range_high and close <= range_high:
                    wick_above = high - range_high
                    if wick_above >= min_wick:
                        manipulation_found = True
                        manipulation_level = high

        if not manipulation_found:
            return self._no_setup("Manipulation bekleniyor")

        # 4. Distribution check: price back in range upper/lower half
        range_mid = (range_high + range_low) / 2
        if htf_trend == 1:
            in_distribution = current_price >= range_mid
        else:
            in_distribution = current_price <= range_mid

        if not in_distribution:
            return self._no_setup("Distribution bekleniyor")

        in_kz = bool(ltf_df["in_kill_zone"].iloc[-1]) if "in_kill_zone" in ltf_df.columns else False
        kz_name = str(ltf_df["kill_zone"].iloc[-1]) if "kill_zone" in ltf_df.columns else ""

        return {
            "setup_valid": True,
            "setup_direction": htf_trend,
            "htf_trend": htf_trend,
            "range_high": range_high,
            "range_low": range_low,
            "range_width": range_width,
            "range_pct": range_pct,
            "manipulation_level": manipulation_level,
            "in_kill_zone": in_kz,
            "kill_zone_name": kz_name,
        }

    def get_entry(
        self, df_dict: dict[str, pd.DataFrame], analysis: dict
    ) -> Optional[EntrySetup]:
        if not analysis or not analysis.get("setup_valid"):
            return None

        direction = analysis["setup_direction"]
        range_high = analysis["range_high"]
        range_low = analysis["range_low"]
        range_width = analysis["range_width"]
        manip_level = analysis["manipulation_level"]

        ltf_df = self._get_tf_by_role(df_dict, "ltf")
        mtf_df = self._get_tf_by_role(df_dict, "mtf") or ltf_df
        current_price = float(ltf_df["close"].iloc[-1])

        # Try to find LTF FVG/OB for precise entry
        active_fvgs = fvg_detector.get_active_fvgs(ltf_df, lookback=20)
        aligned_fvgs = [f for f in active_fvgs if f["direction"] == direction]

        if aligned_fvgs:
            entry_price = aligned_fvgs[0]["midpoint"]
        else:
            entry_price = current_price

        atr = calc_atr(ltf_df)

        result = self.calc_structural_sl_tp(direction, entry_price, manip_level, ltf_df, mtf_df, atr)
        if result is None:
            return None
        stop_loss, tp1, tp2 = result

        from core.risk_manager import calculate_rr
        rr = calculate_rr(entry_price, stop_loss, tp1)
        if rr < self.get_config()["min_rr"]:
            return None

        dir_str = "long" if direction == 1 else "short"
        return EntrySetup(
            direction=dir_str,
            entry_price=round(entry_price, 8),
            entry_type="limit" if aligned_fvgs else "market",
            stop_loss=round(stop_loss, 8),
            take_profit=[round(tp1, 8), round(tp2, 8)],
            trigger_reason=f"AMD: range [{range_low:,.2f}-{range_high:,.2f}] + manipulation sweep",
            metadata={
                "strategy": "power_of_three",
                "base_confidence": BASE_CONFIDENCE,
                "range_pct": analysis["range_pct"],
                "in_kill_zone": analysis.get("in_kill_zone", False),
                "kill_zone_name": analysis.get("kill_zone_name", ""),
            },
        )

    def get_exit(self, df_dict, position, analysis) -> Optional[dict]:
        mtf_df = self._get_tf_by_role(df_dict, "mtf")
        if mtf_df is None:
            return None
        direction = position.get("direction", "long")
        if "bos" in mtf_df.columns:
            last_bos = mtf_df["bos"].iloc[-1]
            if direction == "long" and last_bos == -1:
                return {"action": "close", "reason": "Bearish BOS"}
            if direction == "short" and last_bos == 1:
                return {"action": "close", "reason": "Bullish BOS"}
        return None

    def get_status(self, df_dict: dict, config: dict) -> str:
        result = self.analyze(df_dict, config)
        if result and result.get("setup_valid"):
            d = "LONG" if result["setup_direction"] == 1 else "SHORT"
            rp = result.get("range_pct", 0)
            return f"✅ {d} AMD setup — range {rp:.1f}%"
        if result and result.get("_status"):
            return f"⏳ {result['_status']}"
        return "⏳ Konsolidasyon aranıyor"

    def _no_setup(self, status: str) -> Optional[dict]:
        return {"setup_valid": False, "_status": status}
