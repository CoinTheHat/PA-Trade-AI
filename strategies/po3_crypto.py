"""
PO3 Crypto: Power of Three - Consolidation Box AMD

Crypto-only PO3 strategy (session-independent, 24/7):
- Accumulation: dynamic consolidation box detection (MTF sliding window)
- Manipulation: price deviates beyond box boundary and recovers inside
- Distribution: expansion from the range after recovery

LONG:
1. Accumulation: tight consolidation range on MTF (0.3-5% width, 6-30 bars)
2. Manipulation: price deviates below box low, then recovers inside within 5 bars
3. Distribution: midpoint reclaim, BOS/CHoCH, or simple recovery inside the box
4. Entry: market after recovery inside the box
5. SL: just outside the range
6. TP: opposite side of the range and 0.5x extension

SHORT: inverse (sweep box high, recover, expand down).
Crypto only - skips forex pairs.
"""

from typing import Optional

import numpy as np
import pandas as pd

from strategies.base_strategy import BaseStrategy, EntrySetup, calc_atr
from core import fvg_detector, order_block
from core.utils import get_logger

logger = get_logger(__name__)

BASE_CONFIDENCE = 70

# Consolidation detection parameters
CONSOL_MIN_BARS = 6
CONSOL_MAX_BARS = 60
CONSOL_BODY_RATIO = 2  # Range must be at least 2x avg body to be real consolidation


class Po3Crypto(BaseStrategy):
    name = "Po3Crypto"
    version = "1.0.0"
    required_timeframes = ["15m", "1h", "4h"]

    def get_config(self) -> dict:
        return {
            "min_rr": 2.0,
            "min_rr_tp1": 1.0,
            "box_min_pct": 0.3,
            "box_max_pct": 3.0,
            "sweep_min_wick_pct": 15.0,  # min deviation as % of range width
            "deviation_recovery_bars": 5,
            "manip_lookback": 20,
            "fvg_lookback": 20,
        }

    def _find_consolidation_box(self, mtf_df: pd.DataFrame, current_price: float) -> tuple:
        """Find the most recent consolidation box on MTF."""
        if len(mtf_df) < CONSOL_MIN_BARS + 5:
            return None, None

        cfg = self.get_config()
        best_high = None
        best_low = None
        best_score = 0.0

        highs = mtf_df["high"].values
        lows = mtf_df["low"].values
        closes = mtf_df["close"].values
        opens = mtf_df["open"].values
        n = len(mtf_df)

        for end_idx in range(n - 1, CONSOL_MIN_BARS - 1, -1):
            for length in range(CONSOL_MIN_BARS, min(CONSOL_MAX_BARS, end_idx) + 1):
                start_idx = end_idx - length + 1

                window_highs = highs[start_idx:end_idx + 1]
                window_lows = lows[start_idx:end_idx + 1]
                window_closes = closes[start_idx:end_idx + 1]
                window_opens = opens[start_idx:end_idx + 1]

                high = float(np.max(window_highs))
                low = float(np.min(window_lows))
                range_width = high - low
                range_pct = (range_width / max(current_price, 1e-12)) * 100

                if range_pct < cfg["box_min_pct"] or range_pct > cfg["box_max_pct"]:
                    continue

                body_sizes = np.abs(window_closes - window_opens)
                avg_body = float(np.mean(body_sizes))
                if avg_body > 0 and range_width / avg_body < CONSOL_BODY_RATIO:
                    continue

                inner_bot = low + range_width * 0.2
                inner_top = low + range_width * 0.8
                inside_ratio = float(
                    np.mean((window_closes >= inner_bot) & (window_closes <= inner_top))
                )
                if inside_ratio < 0.65:
                    continue

                midpoint = (high + low) / 2.0
                above = float(np.mean(window_closes > midpoint))
                below = float(np.mean(window_closes < midpoint))
                balance = min(above, below) / max(above, below) if max(above, below) > 0 else 0
                if balance < 0.35:
                    continue

                tightness = 1.0 / (range_pct + 0.1)
                score = length * tightness
                if score > best_score:
                    best_score = score
                    best_high = high
                    best_low = low

            if best_high is not None and end_idx < n - CONSOL_MAX_BARS:
                break

        return best_high, best_low

    def analyze(self, df_dict: dict[str, pd.DataFrame], config: dict) -> Optional[dict]:
        market_type = config.get("market_type", "crypto")
        if market_type != "crypto":
            return None

        tf = config.get("timeframes", {})
        htf_df = df_dict.get(tf.get("htf", "4h"))
        ltf_df = df_dict.get(tf.get("ltf", "15m"))
        mtf_df = df_dict.get(tf.get("mtf", "1h"))
        if htf_df is None or ltf_df is None or mtf_df is None or len(ltf_df) < 20:
            return None

        # HTF trend is context only; PO3 remains a range-deviation concept.
        htf_trend = int(htf_df["trend"].iloc[-1]) if "trend" in htf_df.columns else 0

        cfg = self.get_config()
        current_price = float(ltf_df["close"].iloc[-1])

        box_high, box_low = self._find_consolidation_box(mtf_df, current_price)
        if box_high is None or box_low is None:
            return self._no_setup("Konsolidasyon box bulunamadi")

        range_width = box_high - box_low
        range_pct = (range_width / current_price) * 100
        midpoint = (box_high + box_low) / 2.0

        min_deviation = range_width * (cfg["sweep_min_wick_pct"] / 100)
        recovery_bars = cfg["deviation_recovery_bars"]
        recent = mtf_df.iloc[-cfg["manip_lookback"]:]

        recent_lows = recent["low"].values
        recent_highs = recent["high"].values
        recent_closes = recent["close"].values

        candidates: list[dict] = []
        for i in range(len(recent) - 1, -1, -1):
            lookahead_end = min(i + recovery_bars + 1, len(recent))
            lookahead_closes = recent_closes[i:lookahead_end]

            low = float(recent_lows[i])
            if low < box_low and (box_low - low) >= min_deviation and any(c >= box_low for c in lookahead_closes):
                recovered = np.where(lookahead_closes >= box_low)[0]
                recovery_idx = i + int(recovered[0]) if len(recovered) else i
                sweep_price = float(np.min(recent_lows[i:lookahead_end]))
                side = "sellside_sweep" if float(recent_closes[i]) >= box_low else "deviation_below"
                candidates.append(
                    {
                        "direction": 1,
                        "sweep_price": sweep_price,
                        "side": side,
                        "bar_index": i,
                        "recovery_index": recovery_idx,
                        "deviation_size": box_low - low,
                    }
                )

            high = float(recent_highs[i])
            if high > box_high and (high - box_high) >= min_deviation and any(c <= box_high for c in lookahead_closes):
                recovered = np.where(lookahead_closes <= box_high)[0]
                recovery_idx = i + int(recovered[0]) if len(recovered) else i
                sweep_price = float(np.max(recent_highs[i:lookahead_end]))
                side = "buyside_sweep" if float(recent_closes[i]) <= box_high else "deviation_above"
                candidates.append(
                    {
                        "direction": -1,
                        "sweep_price": sweep_price,
                        "side": side,
                        "bar_index": i,
                        "recovery_index": recovery_idx,
                        "deviation_size": high - box_high,
                    }
                )

        if not candidates:
            return self._no_setup("Manipulation yok (box sweep bekleniyor)")

        manipulation = max(
            candidates,
            key=lambda item: (
                int(item["bar_index"]),
                int(item["recovery_index"]),
                float(item["deviation_size"]),
            ),
        )
        direction = int(manipulation["direction"])

        # HTF/MTF POIs add confluence, but they are not mandatory.
        poi_conf = ""
        htf_obs = order_block.get_active_obs(htf_df, lookback=80)
        htf_fvgs = fvg_detector.get_active_fvgs(htf_df, lookback=40)
        mtf_obs = order_block.get_active_obs(mtf_df, lookback=80)

        valid_pois = []
        for src, name in ((htf_obs, "HTF OB"), (htf_fvgs, "HTF FVG"), (mtf_obs, "MTF OB")):
            valid_pois.extend(
                {"top": p["top"], "bottom": p["bottom"], "name": name}
                for p in src
                if p["direction"] == direction
            )

        sweep_price = manipulation["sweep_price"]
        for poi in valid_pois:
            atr_buf = (poi["top"] - poi["bottom"]) * 0.5 if poi["top"] != poi["bottom"] else 0.0
            if direction == 1:
                if sweep_price <= poi["top"] and sweep_price >= poi["bottom"] - atr_buf:
                    poi_conf = poi["name"]
                    break
            else:
                if sweep_price >= poi["bottom"] and sweep_price <= poi["top"] + atr_buf:
                    poi_conf = poi["name"]
                    break

        manipulation["poi_tapped"] = poi_conf
        manipulation.pop("bar_index", None)
        manipulation.pop("recovery_index", None)
        manipulation.pop("deviation_size", None)

        if current_price < box_low or current_price > box_high:
            return self._no_setup("Sapma sonrasi fiyat henuz range icine donmedi")

        # ALFA note: midpoint reclaim is expected but not mandatory.
        midpoint_crossed = current_price >= midpoint if direction == 1 else current_price <= midpoint
        conf_type = "midpoint_reclaim" if midpoint_crossed else "recovery"
        for col in ("choch", "bos"):
            if col in ltf_df.columns and (ltf_df[col].iloc[-6:] == direction).any():
                conf_type = col
                break

        return {
            "setup_valid": True,
            "setup_direction": direction,
            "htf_trend": htf_trend,
            "box_high": box_high,
            "box_low": box_low,
            "midpoint": midpoint,
            "range_width": range_width,
            "range_pct": range_pct,
            "manipulation": manipulation,
            "midpoint_crossed": midpoint_crossed,
            "poi_confluence": poi_conf,
            "distribution_confirm": conf_type,
        }

    def get_entry(self, df_dict: dict[str, pd.DataFrame], analysis: dict) -> Optional[EntrySetup]:
        """PO3 entry: sapma sonrasi range icine donulunce giris, karsi taraf hedef."""
        if not analysis or not analysis.get("setup_valid"):
            return None

        direction = int(analysis["setup_direction"])
        ltf_df = self._get_tf_by_role(df_dict, "ltf")
        if ltf_df is None:
            return None
        current_price = float(ltf_df["close"].iloc[-1])
        atr = calc_atr(ltf_df)

        box_high = float(analysis["box_high"])
        box_low = float(analysis["box_low"])
        range_width = box_high - box_low

        entry_price = current_price
        entry_type = "market"

        if direction == 1:
            stop_loss = box_low - atr * 0.2
            tp1 = box_high
            tp2 = box_high + range_width * 0.5
        else:
            stop_loss = box_high + atr * 0.2
            tp1 = box_low
            tp2 = box_low - range_width * 0.5

        from core.risk_manager import calculate_rr

        cfg = self.get_config()
        risk = abs(entry_price - stop_loss)
        if risk <= 0:
            return None
        rr_tp1 = calculate_rr(entry_price, stop_loss, tp1)
        rr_final = calculate_rr(entry_price, stop_loss, tp2)
        if rr_tp1 < cfg["min_rr_tp1"] or rr_final < cfg["min_rr"]:
            return None

        dir_str = "long" if direction == 1 else "short"
        poi_label = analysis["manipulation"].get("poi_tapped") or "range deviation"
        return EntrySetup(
            direction=dir_str,
            entry_price=round(entry_price, 8),
            entry_type=entry_type,
            stop_loss=round(stop_loss, 8),
            take_profit=[round(tp1, 8), round(tp2, 8)],
            trigger_reason=(
                f"PO3 Crypto ({analysis['manipulation']['side']} -> {poi_label} -> "
                f"{analysis.get('distribution_confirm', 'recovery')})"
            ),
            metadata={
                "strategy": "po3_crypto",
                "base_confidence": BASE_CONFIDENCE,
                "range_pct": round(float(analysis.get("range_pct", 0.0)), 2),
                "poi_confluence": analysis.get("poi_confluence", ""),
                "midpoint_crossed": bool(analysis.get("midpoint_crossed", False)),
                "distribution_confirm": analysis.get("distribution_confirm", ""),
                "rr_tp1": round(rr_tp1, 2),
                "rr_final": round(rr_final, 2),
            },
        )

    def get_exit(self, df_dict, position, analysis) -> Optional[dict]:
        ltf_df = self._get_tf_by_role(df_dict, "ltf")
        if ltf_df is None:
            return None
        direction = position.get("direction", "long")
        dir_int = 1 if direction == "long" else -1
        for col in ("bos", "choch"):
            if col in ltf_df.columns and any(
                int(v) == -dir_int for v in ltf_df[col].iloc[-5:].values if int(v) != 0
            ):
                return {"action": "close", "reason": f"Ters {col.upper()}"}
        return None

    def get_status(self, df_dict: dict, config: dict) -> str:
        result = self.analyze(df_dict, config)
        if result and result.get("setup_valid"):
            d = "LONG" if result["setup_direction"] == 1 else "SHORT"
            return f"PO3 Crypto {d} ({result.get('distribution_confirm', '')})"
        if result and result.get("_status"):
            return f"{result['_status']}"
        return "PO3 Crypto araniyor"

    def _no_setup(self, status: str) -> dict:
        return {"setup_valid": False, "_status": status}
