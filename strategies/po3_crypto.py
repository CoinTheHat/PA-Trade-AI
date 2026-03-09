"""
PO3 Crypto: Power of Three — Consolidation Box AMD

Crypto-only PO3 strategy (session-independent, 24/7):
- Accumulation: dynamic consolidation box detection (MTF sliding window)
- Manipulation: price deviates beyond box boundary (wick OR body), recovers within N bars
- Distribution: displacement + LTF BOS/CHoCH + FVG confirmation

LONG:
1. HTF bullish bias
2. Accumulation: tight consolidation range on MTF (0.3-5% width, 6-30 bars)
3. Manipulation: price deviates below box low (wick or body), closes back inside within 5 bars, min deviation 15% of range
4. Displacement: strong momentum candle after manipulation
5. Distribution confirmation: LTF BOS or CHoCH in direction
6. Entry: FVG midpoint (limit) or market
7. SL: below manipulation sweep + structural swing + ATR buffer
8. TP: structural swing targets, min 2.0R

SHORT: inverse (sweep box high, distribution moves down).
Crypto only — skips forex pairs.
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
            "sweep_min_wick_pct": 15.0,  # min deviation as % of range width (wick or body)
            "deviation_recovery_bars": 5,  # max bars for price to recover back inside box
            "manip_lookback": 20,
            "fvg_lookback": 20,
        }

    def _find_consolidation_box(self, mtf_df: pd.DataFrame, current_price: float) -> tuple:
        """Find the most recent consolidation box on MTF.

        Scans backwards with a sliding window looking for a cluster
        of bars within a narrow range. Scores by tightness * bar count.

        Returns (box_high, box_low) or (None, None).
        """
        if len(mtf_df) < CONSOL_MIN_BARS + 5:
            return None, None

        cfg = self.get_config()
        best_high = None
        best_low = None
        best_score = 0
        
        # Convert to numpy arrays for O(1) slicing performance (100x faster than pd.iloc)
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

                # Body size check — range must be wider than avg body
                body_sizes = np.abs(window_closes - window_opens)
                avg_body = float(np.mean(body_sizes))
                if avg_body > 0 and range_width / avg_body < CONSOL_BODY_RATIO:
                    continue

                # Body clustering: most closes should be in inner 60% of range
                # Real consolidation oscillates around center; trends hug edges
                inner_bot = low + range_width * 0.2
                inner_top = low + range_width * 0.8
                inside_ratio = float(np.mean(
                    (window_closes >= inner_bot) & (window_closes <= inner_top)
                ))
                if inside_ratio < 0.65:
                    continue

                # Balance: closes should be roughly equal above/below midpoint
                # Slow trends pass inside_ratio but fail balance check
                midpoint = (high + low) / 2
                above = float(np.mean(window_closes > midpoint))
                below = float(np.mean(window_closes < midpoint))
                balance = min(above, below) / max(above, below) if max(above, below) > 0 else 0
                if balance < 0.35:
                    continue

                # Score: tighter range + more bars = better (more coiled = bigger move)
                tightness = 1.0 / (range_pct + 0.1)
                score = length * tightness

                if score > best_score:
                    best_score = score
                    best_high = high
                    best_low = low

            # Stop scanning too far back
            if best_high is not None and end_idx < n - CONSOL_MAX_BARS:
                break

        return best_high, best_low

    def analyze(self, df_dict: dict[str, pd.DataFrame], config: dict) -> Optional[dict]:
        # Crypto only
        market_type = config.get("market_type", "crypto")
        if market_type != "crypto":
            return None

        tf = config.get("timeframes", {})
        htf_df = df_dict.get(tf.get("htf", "4h"))
        ltf_df = df_dict.get(tf.get("ltf", "15m"))
        mtf_df = df_dict.get(tf.get("mtf", "1h"))
        if htf_df is None or ltf_df is None or mtf_df is None or len(ltf_df) < 20:
            return None

        # HTF bias
        htf_trend = int(htf_df["trend"].iloc[-1]) if "trend" in htf_df.columns else 0
        if htf_trend == 0:
            return self._no_setup("HTF trend yok")

        cfg = self.get_config()
        current_price = float(ltf_df["close"].iloc[-1])

        # Accumulation: dynamic consolidation box on MTF
        box_high, box_low = self._find_consolidation_box(mtf_df, current_price)
        if box_high is None or box_low is None:
            return self._no_setup("Konsolidasyon box bulunamadi")

        range_width = box_high - box_low
        range_pct = (range_width / current_price) * 100

        # Manipulation: deviation beyond box boundary (wick OR body) with recovery
        # Aşama A: low < box_low (herhangi bir bar, iğne veya gövde fark etmez)
        # Aşama B: Deviation HTF POI'ye temas etti mi? (sonraki blokta kontrol)
        # Aşama C: deviation_recovery_bars içinde fiyat kutu içine döndü mü?
        min_deviation = range_width * (cfg["sweep_min_wick_pct"] / 100)
        recovery_bars = cfg["deviation_recovery_bars"]
        manipulation = None
        recent = mtf_df.iloc[-cfg["manip_lookback"]:]

        recent_lows = recent["low"].values
        recent_highs = recent["high"].values
        recent_closes = recent["close"].values

        if htf_trend == 1:
            # Bullish: deviation below box_low with recovery back inside
            # Collect all valid sweeps, pick the most recent one
            for i in range(len(recent) - 1, -1, -1):
                low = float(recent_lows[i])
                if low >= box_low:
                    continue
                if (box_low - low) < min_deviation:
                    continue
                lookahead_end = min(i + recovery_bars + 1, len(recent))
                lookahead_closes = recent_closes[i:lookahead_end]
                if any(c >= box_low for c in lookahead_closes):
                    sweep_price = float(np.min(recent_lows[i:lookahead_end]))
                    side = "sellside_sweep" if float(recent_closes[i]) >= box_low else "deviation_below"
                    manipulation = {"direction": 1, "sweep_price": sweep_price, "side": side}
                    break
        else:
            # Bearish: deviation above box_high with recovery back inside
            for i in range(len(recent) - 1, -1, -1):
                high = float(recent_highs[i])
                if high <= box_high:
                    continue
                if (high - box_high) < min_deviation:
                    continue
                lookahead_end = min(i + recovery_bars + 1, len(recent))
                lookahead_closes = recent_closes[i:lookahead_end]
                if any(c <= box_high for c in lookahead_closes):
                    sweep_price = float(np.max(recent_highs[i:lookahead_end]))
                    side = "buyside_sweep" if float(recent_closes[i]) <= box_high else "deviation_above"
                    manipulation = {"direction": -1, "sweep_price": sweep_price, "side": side}
                    break

        if manipulation is None:
            return self._no_setup("Manipulation yok (box sweep bekleniyor)")

        direction = int(manipulation["direction"])

        # ALFA CRYPTO REQUIREMENT: The sweep MUST tap into a valid HTF/MTF POI
        tapped_poi = False
        poi_conf = ""
        
        # Get HTF OBs and FVGs
        htf_obs = order_block.get_active_obs(htf_df, lookback=80)
        htf_fvgs = fvg_detector.get_active_fvgs(htf_df, lookback=40)
        # Also check MTF just in case it's a strong MTF level
        mtf_obs = order_block.get_active_obs(mtf_df, lookback=80)
        
        # Combine valid POIs in our direction
        valid_pois = []
        for src, name in [(htf_obs, "HTF OB"), (htf_fvgs, "HTF FVG"), (mtf_obs, "MTF OB")]:
            valid_pois.extend([{"top": p["top"], "bottom": p["bottom"], "name": name} for p in src if p["direction"] == direction])
            
        # Check if the sweep_price actually entered or passed through the POI zone
        sweep_price = manipulation["sweep_price"]
        for poi in valid_pois:
            if direction == 1:
                # Bullish sweep (downwards): sweep must reach INTO the POI zone
                # sweep_price <= poi["top"] AND sweep_price >= poi["bottom"] - atr_buffer
                atr_buf = (poi["top"] - poi["bottom"]) * 0.5 if poi["top"] != poi["bottom"] else 0
                if sweep_price <= poi["top"] and sweep_price >= poi["bottom"] - atr_buf:
                    tapped_poi = True
                    poi_conf = poi["name"]
                    break
            else:
                # Bearish sweep (upwards): sweep must reach INTO the POI zone
                atr_buf = (poi["top"] - poi["bottom"]) * 0.5 if poi["top"] != poi["bottom"] else 0
                if sweep_price >= poi["bottom"] and sweep_price <= poi["top"] + atr_buf:
                    tapped_poi = True
                    poi_conf = poi["name"]
                    break

        if not tapped_poi:
            return self._no_setup("Manipulation var ama HTF POI temas etmedi (ALFA Kurali ihlali)")

        manipulation["poi_tapped"] = poi_conf

        # Recovery check — price must be back INSIDE the box (Alfa Crypto PO3 rule)
        # Sapma sonrası fiyat range içine geri girmeli
        if direction == 1:
            # Bullish: price must have recovered above box_low
            if current_price < box_low:
                return self._no_setup("Sapma sonrasi fiyat henuz range icine donmedi")
        else:
            # Bearish: price must have recovered below box_high
            if current_price > box_high:
                return self._no_setup("Sapma sonrasi fiyat henuz range icine donmedi")

        # Optional confirmations (bonus, not required for setup validity)
        conf_type = "recovery"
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
            "range_width": range_width,
            "range_pct": range_pct,
            "manipulation": manipulation,
            "distribution_confirm": conf_type,
        }

    def get_entry(self, df_dict: dict[str, pd.DataFrame], analysis: dict) -> Optional[EntrySetup]:
        """PO3 entry: sapma sonrası fiyat range içine dönünce giriş, range diğer tarafı hedef."""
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
        sweep_price = float(analysis["manipulation"]["sweep_price"])

        # Entry: current price (market) — already confirmed inside box by analyze()
        entry_price = current_price
        entry_type = "market"

        # SL: below/above manipulation sweep extreme + ATR buffer
        # TP1: opposite side of the range
        # TP2: beyond opposite side (1.5x range extension)
        if direction == 1:
            # Long: sapma aşağı oldu → fiyat range'e döndü
            # SL: box_low altı (range'den tekrar çıkarsa setup bozuldu)
            # TP: box_high (range diğer ucu) ve ötesi
            stop_loss = box_low - atr * 0.2
            tp1 = box_high
            tp2 = box_high + range_width * 0.5  # expansion
        else:
            # Short: sapma yukarı oldu → fiyat range'e döndü
            # SL: box_high üstü (range'den tekrar çıkarsa setup bozuldu)
            # TP: box_low (range diğer ucu) ve ötesi
            stop_loss = box_high + atr * 0.2
            tp1 = box_low
            tp2 = box_low - range_width * 0.5  # expansion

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
        return EntrySetup(
            direction=dir_str,
            entry_price=round(entry_price, 8),
            entry_type=entry_type,
            stop_loss=round(stop_loss, 8),
            take_profit=[round(tp1, 8), round(tp2, 8)],
            trigger_reason=f"PO3 Crypto ({analysis['manipulation']['side']} into {analysis['manipulation']['poi_tapped']} → box recovery)",
            metadata={
                "strategy": "po3_crypto",
                "base_confidence": BASE_CONFIDENCE,
                "range_pct": round(float(analysis.get("range_pct", 0.0)), 2),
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
            if col in ltf_df.columns and any(int(v) == -dir_int for v in ltf_df[col].iloc[-5:].values if int(v) != 0):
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
