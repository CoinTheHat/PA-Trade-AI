"""
Strategy 6: Trend Pullback v3.0 — Pullback Entry Into Counter-Trend POI

ACTUAL pullback mechanics with full filtering:
- HTF trend establishes direction
- Price RETRACES against the trend into a scored OB/FVG zone
- Confirmation (CHoCH/BOS/Sweep) must occur AFTER zone touch
- Entry at rejection edge, SL capped at max ATR distance
- Dynamic confidence & min_rr based on alignment, kill zone, OB strength

SHORT flow:
1. HTF bearish trend confirmed, 2/3+ TF aligned
2. Price pulls BACK UP into a bearish OB/FVG zone above recent lows
3. Trend exhaustion filter: reject if price already ran too far from HTF swing
4. Post-touch LTF CHoCH/BOS confirms pullback is dying
5. Entry near OB bottom, SL above OB top (capped at max_sl_atr)
6. Dynamic RR based on alignment + kill zone

LONG flow: inverse.
"""

from typing import Optional
import numpy as np
import pandas as pd

from strategies.base_strategy import BaseStrategy, EntrySetup, calc_atr
from core.utils import get_logger
from core import fvg_detector, order_block, market_structure
from core.risk_manager import calculate_rr

logger = get_logger(__name__)

BASE_CONFIDENCE = 50


class TrendPullback(BaseStrategy):
    name = "TrendPullback"
    version = "3.0.0"
    required_timeframes = ["15m", "1h", "4h"]

    def get_config(self) -> dict:
        return {
            # ATR multiplier for zone proximity (replaces fixed %)
            "proximity_atr_mult": 0.6,
            # Max SL distance in ATR units — prevents absurdly wide stops
            "max_sl_atr": 1.5,
            # Min pullback retracement (%) to confirm genuine pullback occurred
            "min_rejection_pct": 0.8,
            # Trend exhaustion: max HTF ATR distance from last swing
            "exhaustion_atr_mult": 6.0,
            # OB/FVG lookbacks
            "ob_lookback": 80,
            "fvg_lookback": 40,
        }

    # ─── HELPERS ─────────────────────────────────────────────────────

    @staticmethod
    def _last_touch_index(df: pd.DataFrame, zone: dict) -> Optional[int]:
        """Find the last bar index where price wicked into the zone."""
        top, bot = zone["top"], zone["bottom"]
        touch = (df["low"] <= top) & (df["high"] >= bot)
        if not touch.any():
            return None
        return int(np.where(touch.values)[0][-1])

    @staticmethod
    def _score_zone(zone: dict, current_price: float, atr: float,
                    df_len: int, bar_index: int) -> float:
        """Score an OB/FVG candidate. Higher = better."""
        mid = (zone["top"] + zone["bottom"]) / 2
        score = 0.0

        # 1. Proximity to price (closer = better, max 30 pts)
        dist = abs(mid - current_price)
        if atr > 0:
            prox_score = max(0, 30 - (dist / atr) * 15)
            score += prox_score

        # 2. OB strength (max 25 pts)
        strength = zone.get("strength", 0.5)
        score += strength * 25

        # 3. Freshness — how recently the zone was created (max 25 pts)
        age = df_len - bar_index if bar_index else df_len
        if age <= 10:
            score += 25
        elif age <= 30:
            score += 15
        elif age <= 60:
            score += 5

        # 4. Zone size relative to ATR (optimal: 0.3–1.0 ATR, max 20 pts)
        zone_size = zone["top"] - zone["bottom"]
        if atr > 0:
            ratio = zone_size / atr
            if 0.3 <= ratio <= 1.0:
                score += 20
            elif 0.1 <= ratio < 0.3:
                score += 10
            elif 1.0 < ratio <= 2.0:
                score += 10

        return round(score, 1)

    @staticmethod
    def _is_market_active(df: pd.DataFrame) -> bool:
        """Crypto 'kill zone' replacement: check if volume + volatility are alive."""
        if len(df) < 50:
            return True  # not enough data, assume active

        recent_vol = df["volume"].iloc[-5:].mean()
        avg_vol = df["volume"].iloc[-50:].mean()
        vol_ratio = recent_vol / avg_vol if avg_vol > 0 else 1.0

        # ATR rank
        atr_vals = (df["high"] - df["low"]).iloc[-50:]
        recent_atr = atr_vals.iloc[-5:].mean()
        avg_atr = atr_vals.mean()
        atr_ratio = recent_atr / avg_atr if avg_atr > 0 else 1.0

        # Active if both volume and volatility are above 50th percentile
        return vol_ratio > 0.5 and atr_ratio > 0.6

    def _get_dynamic_min_rr(self, aligned_count: int, market_active: bool,
                            in_kill_zone: bool) -> float:
        """Dynamic min R:R based on alignment + market conditions."""
        if aligned_count >= 3 and (in_kill_zone or market_active):
            return 1.8
        elif aligned_count >= 3:
            return 2.0
        elif market_active or in_kill_zone:
            return 2.3
        else:
            return 2.8

    def _calc_dynamic_confidence(self, analysis: dict) -> int:
        """Dynamic confidence score instead of flat 50.

        NOTE: TF alignment bonus is NOT applied here — the confidence_scorer
        handles multi-TF alignment scoring to avoid double counting.
        """
        conf = BASE_CONFIDENCE

        # OB strength bonus
        zone = analysis.get("entry_zone", {})
        strength = zone.get("strength", 0.5)
        if strength >= 0.8:
            conf += 5
        elif strength >= 0.6:
            conf += 3

        # Kill zone / market active bonus
        if analysis.get("in_kill_zone") or analysis.get("market_active"):
            conf += 5

        # Post-touch confirmation type bonus
        confirmation = analysis.get("confirmation", "")
        if "CHOCH" in confirmation.upper():
            conf += 8
        elif "BOS" in confirmation.upper():
            conf += 6
        elif "SWEEP" in confirmation.upper():
            conf += 6

        # Zone score bonus
        zone_score = analysis.get("zone_score", 0)
        if zone_score >= 70:
            conf += 5
        elif zone_score >= 50:
            conf += 2

        return min(conf, 95)

    # ─── MAIN ANALYZE ────────────────────────────────────────────────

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

        # 1. HTF trend (required)
        htf_trend = int(htf_df["trend"].iloc[-1]) if "trend" in htf_df.columns else 0
        if htf_trend == 0:
            if "bos" in htf_df.columns:
                bos_mask = htf_df["bos"] != 0
                if bos_mask.any():
                    htf_trend = int(htf_df.loc[bos_mask, "bos"].iloc[-1])
        if htf_trend == 0:
            return self._no_setup("HTF trend yok")

        # 2. TF alignment (2/3 min)
        mtf_trend = int(mtf_df["trend"].iloc[-1]) if "trend" in mtf_df.columns else 0
        ltf_trend = int(ltf_df["trend"].iloc[-1]) if "trend" in ltf_df.columns else 0

        aligned_count = 1
        if mtf_trend == htf_trend:
            aligned_count += 1
        if ltf_trend == htf_trend:
            aligned_count += 1

        if aligned_count < 2:
            return self._no_setup(f"TF alignment yetersiz ({aligned_count}/3)")

        direction = htf_trend
        cfg = self.get_config()
        current_price = float(ltf_df["close"].iloc[-1])
        atr = calc_atr(ltf_df)
        if atr <= 0:
            return self._no_setup("ATR hesaplanamadi")

        # ─── 3. TREND EXHAUSTION FILTER ──────────────────────────────
        # If price has already run too far from HTF swing, pullback = reversal risk
        htf_swings = market_structure.get_swing_levels(htf_df, lookback=30)
        if direction == -1:
            # Short trend: check distance from last HTF swing high
            htf_highs = htf_swings.get("swing_highs", [])
            if htf_highs:
                last_htf_swing = float(htf_highs[-1][1])
                htf_atr = calc_atr(htf_df)
                if htf_atr > 0:
                    dist_from_swing = abs(last_htf_swing - current_price) / htf_atr
                    if dist_from_swing > cfg["exhaustion_atr_mult"]:
                        return self._no_setup(
                            f"Trend exhaustion: {dist_from_swing:.1f}x HTF ATR from swing "
                            f"(max {cfg['exhaustion_atr_mult']}x)")
        else:
            htf_lows = htf_swings.get("swing_lows", [])
            if htf_lows:
                last_htf_swing = float(htf_lows[-1][1])
                htf_atr = calc_atr(htf_df)
                if htf_atr > 0:
                    dist_from_swing = abs(current_price - last_htf_swing) / htf_atr
                    if dist_from_swing > cfg["exhaustion_atr_mult"]:
                        return self._no_setup(
                            f"Trend exhaustion: {dist_from_swing:.1f}x HTF ATR from swing "
                            f"(max {cfg['exhaustion_atr_mult']}x)")

        # ─── 4. PULLBACK ZONE DETECTION (ATR-based proximity) ────────
        # Collect ALL candidates, score them, pick the best
        candidates = []

        def _collect_obs(df, source_label, lookback):
            obs = order_block.get_active_obs(df, lookback=lookback)
            aligned = [ob for ob in obs if ob["direction"] == direction]
            for ob in aligned:
                mid = (ob["top"] + ob["bottom"]) / 2
                dist = abs(mid - current_price)
                # ATR-based proximity filter
                if dist > cfg["proximity_atr_mult"] * atr:
                    continue
                # Pullback zone directionality check
                if direction == -1 and ob["bottom"] < current_price * 0.98:
                    continue  # zone fully below price = not a pullback target for short
                if direction == 1 and ob["top"] > current_price * 1.02:
                    continue  # zone fully above price = not a pullback target for long

                bar_idx = ob.get("index", len(df) - 30)
                zone_dict = {
                    "top": ob["top"], "bottom": ob["bottom"],
                    "midpoint": mid, "source": source_label,
                    "strength": ob.get("strength", 0.5),
                }
                score = self._score_zone(zone_dict, current_price, atr,
                                         len(df), bar_idx)
                candidates.append((score, zone_dict, source_label))

        def _collect_fvgs(df, source_label, lookback):
            fvgs = fvg_detector.get_active_fvgs(df, lookback=lookback)
            aligned = [f for f in fvgs if f["direction"] == direction]
            for fvg in aligned:
                dist = abs(fvg["midpoint"] - current_price)
                if dist > cfg["proximity_atr_mult"] * atr:
                    continue
                if direction == -1 and fvg["bottom"] < current_price * 0.98:
                    continue
                if direction == 1 and fvg["top"] > current_price * 1.02:
                    continue

                bar_idx = fvg.get("index", len(df) - 30)
                zone_dict = {
                    "top": fvg["top"], "bottom": fvg["bottom"],
                    "midpoint": fvg["midpoint"], "source": source_label,
                    "strength": 0.5,
                }
                score = self._score_zone(zone_dict, current_price, atr,
                                         len(df), bar_idx)
                candidates.append((score, zone_dict, source_label))

        _collect_obs(ltf_df, "OB", cfg["ob_lookback"])
        _collect_obs(mtf_df, "OB (MTF)", cfg["ob_lookback"])
        _collect_fvgs(ltf_df, "FVG", cfg["fvg_lookback"])

        if not candidates:
            return self._no_setup("Pullback zone yok (ATR proximity icinde OB/FVG bulunamadi)")

        # Pick highest-scored candidate
        candidates.sort(key=lambda x: x[0], reverse=True)
        best_score, entry_zone, entry_source = candidates[0]

        # ─── 5. VERIFY ACTUAL PULLBACK OCCURRED ──────────────────────
        recent = ltf_df.iloc[-20:]
        if direction == -1:
            low_vals = recent["low"].dropna()
            if len(low_vals) == 0:
                return self._no_setup("No valid low data")
            recent_low = float(low_vals.min())
            pullback_size_pct = (current_price - recent_low) / recent_low * 100 if recent_low > 0 else 0
            if pullback_size_pct < cfg["min_rejection_pct"]:
                return self._no_setup(
                    f"price {current_price:.4f} already at low ({recent_low:.4f}), pullback UP yok")
        else:
            high_vals = recent["high"].dropna()
            if len(high_vals) == 0:
                return self._no_setup("No valid high data")
            recent_high = float(high_vals.max())
            pullback_size_pct = (recent_high - current_price) / recent_high * 100 if recent_high > 0 else 0
            if pullback_size_pct < cfg["min_rejection_pct"]:
                return self._no_setup(
                    f"price {current_price:.4f} already at high ({recent_high:.4f}), pullback DOWN yok")

        # ─── 6. POST-TOUCH CONFIRMATION (FIX #1) ────────────────────
        # CHoCH/BOS must occur AFTER the zone was touched, not before
        touch_i = self._last_touch_index(ltf_df, entry_zone)
        if touch_i is None:
            return self._no_setup("Zone temas yok (wick bile dokunmamis)")

        post_touch = ltf_df.iloc[touch_i:]
        ltf_confirmed = False
        conf_reason = ""

        for col in ("choch", "bos"):
            if col in post_touch.columns and (post_touch[col].tail(12) == direction).any():
                ltf_confirmed = True
                conf_reason = f"Post-touch LTF {col.upper()}"
                break

        if not ltf_confirmed and "sweep" in post_touch.columns:
            if (post_touch["sweep"].tail(6) == direction).any():
                ltf_confirmed = True
                conf_reason = "Post-touch Sweep Rejection"

        if not ltf_confirmed:
            return self._no_setup(
                f"Zone ({entry_source}) dokunuldu ama post-touch LTF donus onayi yok")

        # ─── 7. MARKET ACTIVITY CHECK (crypto kill zone replacement) ─
        market_active = self._is_market_active(ltf_df)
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
            "zone_score": best_score,
            "confirmation": conf_reason,
            "pullback_size_pct": round(pullback_size_pct, 2),
            "market_active": market_active,
            "in_kill_zone": in_kz,
            "kill_zone_name": kz_name,
        }

    # ─── ENTRY ───────────────────────────────────────────────────────

    def get_entry(
        self, df_dict: dict[str, pd.DataFrame], analysis: dict
    ) -> Optional[EntrySetup]:
        if not analysis or not analysis.get("setup_valid"):
            return None

        direction = analysis["setup_direction"]
        zone = analysis["entry_zone"]
        cfg = self.get_config()

        ltf_df = self._get_tf_by_role(df_dict, "ltf")
        mtf_df = self._get_tf_by_role(df_dict, "mtf")
        if mtf_df is None:
            mtf_df = ltf_df
        atr = calc_atr(ltf_df)
        current_price = float(ltf_df["close"].iloc[-1])

        # Entry at rejection edge (not midpoint)
        if direction == -1:
            entry_price = zone["bottom"]
        else:
            entry_price = zone["top"]

        # If price already past the edge, allow small overshoot but reject chase
        if direction == -1 and current_price < entry_price:
            if entry_price - current_price > 0.3 * atr:
                return None  # Too far past zone — chase entry
            entry_price = current_price
        elif direction == 1 and current_price > entry_price:
            if current_price - entry_price > 0.3 * atr:
                return None  # Too far past zone — chase entry
            entry_price = current_price

        # Decide entry type: limit if price is still inside zone, market if rejected
        dist_from_edge = abs(current_price - entry_price)
        if dist_from_edge > 0.15 * atr:
            # Price has already moved past the zone edge → market entry
            entry_type = "market"
        else:
            # Price is still at/near the zone → limit order at zone edge
            entry_type = "limit"

        # Min zone size
        zone_size_pct = (zone["top"] - zone["bottom"]) / entry_price * 100
        if zone_size_pct < 0.1:
            return None

        # ─── STOP LOSS with MAX CAP ──────────────────────────────────
        swings = market_structure.get_swing_levels(ltf_df, lookback=30)

        if direction == -1:
            highs = swings.get("swing_highs", [])
            ref_level = float(zone["top"])
            if highs:
                swing_high = float(highs[-1][1])
                ref_level = max(ref_level, swing_high)
        else:
            lows = swings.get("swing_lows", [])
            ref_level = float(zone["bottom"])
            if lows:
                swing_low = float(lows[-1][1])
                ref_level = min(ref_level, swing_low)

        result = self.calc_structural_sl_tp(direction, entry_price, ref_level,
                                            ltf_df, mtf_df, atr)
        if result is None:
            return None
        stop_loss, tp1, tp2 = result

        # MAX SL CAP: reject if SL distance > max_sl_atr * ATR
        sl_distance = abs(entry_price - stop_loss)
        max_sl = cfg["max_sl_atr"] * atr
        if sl_distance > max_sl:
            # Try capping the SL
            if direction == -1:
                stop_loss = entry_price + max_sl
            else:
                stop_loss = entry_price - max_sl

            # Recalc TPs: use better of structural TP and fixed R multiples
            risk = abs(entry_price - stop_loss)
            if direction == -1:
                fixed_tp1 = entry_price - 2.0 * risk
                fixed_tp2 = entry_price - 3.0 * risk
                tp1 = min(tp1, fixed_tp1)  # Lower is better for short
                tp2 = min(tp2, fixed_tp2)
            else:
                fixed_tp1 = entry_price + 2.0 * risk
                fixed_tp2 = entry_price + 3.0 * risk
                tp1 = max(tp1, fixed_tp1)  # Higher is better for long
                tp2 = max(tp2, fixed_tp2)

        # Dynamic min_rr
        min_rr = self._get_dynamic_min_rr(
            analysis["aligned_count"],
            analysis.get("market_active", False),
            analysis.get("in_kill_zone", False),
        )

        rr = calculate_rr(entry_price, stop_loss, tp1)
        if rr < min_rr:
            return None

        # Dynamic confidence
        confidence = self._calc_dynamic_confidence(analysis)

        dir_str = "long" if direction == 1 else "short"
        pb_pct = analysis.get("pullback_size_pct", 0)
        z_score = analysis.get("zone_score", 0)

        return EntrySetup(
            direction=dir_str,
            entry_price=round(entry_price, 8),
            entry_type=entry_type,
            stop_loss=round(stop_loss, 8),
            take_profit=[round(tp1, 8), round(tp2, 8)],
            trigger_reason=(
                f"Trend Pullback: {analysis['entry_source']} "
                f"(score={z_score:.0f}) + {analysis['confirmation']} | "
                f"pullback {pb_pct:.1f}% @ ${entry_price:,.4f} "
                f"({analysis['aligned_count']}/3 TF, minRR={min_rr})"
            ),
            metadata={
                "strategy": "trend_pullback",
                "base_confidence": confidence,
                "entry_source": analysis["entry_source"],
                "aligned_count": analysis["aligned_count"],
                "zone_score": z_score,
                "pullback_size_pct": pb_pct,
                "market_active": analysis.get("market_active", False),
                "in_kill_zone": analysis.get("in_kill_zone", False),
                "kill_zone_name": analysis.get("kill_zone_name", ""),
                "dynamic_min_rr": min_rr,
                "skip_bonuses": ["in_kill_zone"] if analysis.get("in_kill_zone") else [],
            },
        )

    # ─── EXIT ────────────────────────────────────────────────────────

    def get_exit(self, df_dict, position, analysis) -> Optional[dict]:
        htf_df = self._get_tf_by_role(df_dict, "htf")
        if htf_df is None:
            return None
        direction = position.get("direction", "long")
        dir_int = 1 if direction == "long" else -1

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
            pb = result.get("pullback_size_pct", 0)
            zs = result.get("zone_score", 0)
            return (f"✅ {d} Trend Pullback ({src} score={zs:.0f} + {conf}, "
                    f"pullback {pb:.1f}%, {result['aligned_count']}/3 TF)")
        if result and result.get("_status"):
            return f"⏳ {result['_status']}"
        return "⏳ Trend alignment bekleniyor"

    def _no_setup(self, status: str) -> Optional[dict]:
        return {"setup_valid": False, "_status": status}
