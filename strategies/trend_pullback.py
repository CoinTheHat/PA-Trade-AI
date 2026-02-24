"""
Strategy 6: Trend Pullback — Pullback Entry Into Counter-Trend POI

ACTUAL pullback mechanics:
- HTF trend establishes direction (e.g. bearish)
- Price RETRACES against the trend (pulls back UP for short, DOWN for long)
- Pullback reaches a counter-trend OB or FVG zone
- LTF structure shift (CHoCH/BOS) confirms the pullback has ended
- Entry placed at the rejection zone edge

SHORT example:
1. HTF bearish trend confirmed
2. Price pulls BACK UP and enters a bearish OB zone above recent lows
3. LTF prints CHoCH/BOS bearish → pullback is dying
4. Entry near OB bottom (where price rejected), SL above OB top + buffer
5. TP1: 2R, TP2: 3R toward the trend resumption

LONG example:
1. HTF bullish trend confirmed
2. Price pulls BACK DOWN into a bullish OB/FVG zone below recent highs
3. LTF prints CHoCH/BOS bullish → pullback is dying
4. Entry near OB top (where price bounced), SL below OB bottom + buffer
5. TP1: 2R, TP2: 3R toward the trend resumption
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
    version = "2.0.0"
    required_timeframes = ["15m", "1h", "4h"]

    def get_config(self) -> dict:
        return {
            "min_rr": 2.5,
            # How close (%) price must be to the pullback zone to consider it "touched"
            "pullback_zone_pct": 2.0,
            # How far (%) price must have moved from the zone edge in trend direction
            # to confirm a genuine pullback occurred (rejection distance)
            "min_rejection_pct": 0.3,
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
            if "bos" in htf_df.columns:
                bos_mask = htf_df["bos"] != 0
                if bos_mask.any():
                    htf_trend = int(htf_df.loc[bos_mask, "bos"].iloc[-1])
        if htf_trend == 0:
            return self._no_setup("HTF trend yok")

        # 2. At least 2/3 TF alignment
        mtf_trend = int(mtf_df["trend"].iloc[-1]) if "trend" in mtf_df.columns else 0
        ltf_trend = int(ltf_df["trend"].iloc[-1]) if "trend" in ltf_df.columns else 0

        aligned_count = 1
        if mtf_trend == htf_trend:
            aligned_count += 1
        if ltf_trend == htf_trend:
            aligned_count += 1

        if aligned_count < 2:
            return self._no_setup(f"TF alignment yetersiz ({aligned_count}/3)")

        direction = htf_trend  # 1=long, -1=short
        cfg = self.get_config()
        current_price = float(ltf_df["close"].iloc[-1])

        # ─── 3. PULLBACK ZONE DETECTION ──────────────────────────────────
        # KEY LOGIC: For a SHORT trend, we look for OBs/FVGs ABOVE
        # current price (price pulled BACK UP into them).
        # For a LONG trend, we look for OBs/FVGs BELOW current price
        # (price pulled BACK DOWN into them).
        #
        # The zone must be:
        #   SHORT: bearish OB with top ABOVE current price (or recently wicked into)
        #   LONG:  bullish OB with bottom BELOW current price (or recently wicked into)
        entry_zone = None
        entry_source = None

        def _is_pullback_zone(zone_top: float, zone_bottom: float, zone_dir: int) -> bool:
            """Check if this zone represents a valid pullback target.
            
            For SHORT (direction=-1): Zone must be ABOVE or straddling current price.
              Price has pulled BACK UP into the bearish OB/FVG.
              The zone bottom should be near or above current price.
            For LONG (direction=1): Zone must be BELOW or straddling current price.  
              Price has pulled BACK DOWN into the bullish OB/FVG.
              The zone top should be near or below current price.
            """
            zone_mid = (zone_top + zone_bottom) / 2
            zone_pct = cfg["pullback_zone_pct"]
            
            if direction == -1:  # SHORT trend → pullback zone must be ABOVE price
                # Zone bottom should be at or above price (or within tolerance)
                lower_bound = current_price * (1 - zone_pct / 100)
                # Price must be near the bottom of the zone or below it
                # (it entered the zone from below via pullback, now rejecting)
                if zone_bottom >= lower_bound and zone_top > current_price * (1 - zone_pct / 200):
                    return True
                # Also allow: price wicked UP into zone recently
                recent_highs = ltf_df["high"].iloc[-6:]
                for h in recent_highs:
                    if float(h) >= zone_bottom:  # wick touched the zone
                        return True
                return False
            else:  # LONG trend → pullback zone must be BELOW price
                upper_bound = current_price * (1 + zone_pct / 100)
                if zone_top <= upper_bound and zone_bottom < current_price * (1 + zone_pct / 200):
                    return True
                recent_lows = ltf_df["low"].iloc[-6:]
                for l in recent_lows:
                    if float(l) <= zone_top:  # wick touched the zone
                        return True
                return False

        # Search LTF OBs
        active_obs = order_block.get_active_obs(ltf_df, lookback=cfg["ob_lookback"])
        # For pullback: we need OBs that match the TREND direction
        # Bearish OB for short trend (price pulled up into it), Bullish OB for long trend
        aligned_obs = [ob for ob in active_obs if ob["direction"] == direction]

        for ob in aligned_obs:
            if _is_pullback_zone(ob["top"], ob["bottom"], direction):
                mid = (ob["top"] + ob["bottom"]) / 2
                entry_zone = {
                    "top": ob["top"],
                    "bottom": ob["bottom"],
                    "midpoint": mid,
                    "source": "OB",
                    "strength": ob.get("strength", 0.5),
                }
                entry_source = "OB"
                break

        # Search MTF OBs
        if entry_zone is None:
            mtf_obs = order_block.get_active_obs(mtf_df, lookback=cfg["ob_lookback"])
            aligned_mtf_obs = [ob for ob in mtf_obs if ob["direction"] == direction]
            for ob in aligned_mtf_obs:
                if _is_pullback_zone(ob["top"], ob["bottom"], direction):
                    mid = (ob["top"] + ob["bottom"]) / 2
                    entry_zone = {
                        "top": ob["top"],
                        "bottom": ob["bottom"],
                        "midpoint": mid,
                        "source": "OB (MTF)",
                        "strength": ob.get("strength", 0.5),
                    }
                    entry_source = "OB"
                    break

        # Search FVGs
        if entry_zone is None:
            active_fvgs = fvg_detector.get_active_fvgs(ltf_df, lookback=cfg["fvg_lookback"])
            aligned_fvgs = [f for f in active_fvgs if f["direction"] == direction]
            for fvg in aligned_fvgs:
                if _is_pullback_zone(fvg["top"], fvg["bottom"], direction):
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
            return self._no_setup("Pullback zone yok (fiyat henuz yukari OB/FVG'ye cekilmedi)")

        # ─── 4. VERIFY ACTUAL PULLBACK OCCURRED ──────────────────────────
        # Check that price actually moved AGAINST the trend recently
        # For SHORT: price should have risen from a recent low toward the zone
        # For LONG: price should have fallen from a recent high toward the zone
        recent = ltf_df.iloc[-20:]
        if direction == -1:
            recent_low = float(recent["low"].min())
            recent_close = current_price
            pullback_size_pct = (recent_close - recent_low) / recent_low * 100 if recent_low > 0 else 0
            # Price should have bounced at least min_rejection_pct from a recent low
            if pullback_size_pct < cfg["min_rejection_pct"]:
                return self._no_setup(f"price {current_price:.4f} already at low ({recent_low:.4f}), no pullback UP detected")
        else:
            recent_high = float(recent["high"].max())
            recent_close = current_price
            pullback_size_pct = (recent_high - recent_close) / recent_high * 100 if recent_high > 0 else 0
            if pullback_size_pct < cfg["min_rejection_pct"]:
                return self._no_setup(f"price {current_price:.4f} already at high ({recent_high:.4f}), no pullback DOWN detected")

        # ─── 5. LTF CONFIRMATION: Pullback ending ───────────────────────
        ltf_confirmed = False
        conf_reason = ""

        # CHoCH or BOS in trend direction = pullback is over, trend resuming
        for col in ("choch", "bos"):
            if col in ltf_df.columns and (ltf_df[col].iloc[-8:] == direction).any():
                ltf_confirmed = True
                conf_reason = f"LTF {col.upper()}"
                break

        # Sweep rejection at the zone
        if not ltf_confirmed and "sweep" in ltf_df.columns:
            if (ltf_df["sweep"].iloc[-4:] == direction).any():
                ltf_confirmed = True
                conf_reason = "LTF Sweep Rejection"

        if not ltf_confirmed:
            return self._no_setup(f"Pullback zone ({entry_source}) dokunuldu ama LTF donus onayi yok")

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
            "pullback_size_pct": round(pullback_size_pct, 2),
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

        ltf_df = self._get_tf_by_role(df_dict, "ltf")
        mtf_df = self._get_tf_by_role(df_dict, "mtf")
        if mtf_df is None:
            mtf_df = ltf_df
        atr = calc_atr(ltf_df)
        current_price = float(ltf_df["close"].iloc[-1])

        # Entry: at the REJECTION EDGE of the zone, not the midpoint
        # SHORT: enter near the zone BOTTOM (where price reversed back down)
        # LONG:  enter near the zone TOP (where price reversed back up)
        if direction == -1:
            entry_price = zone["bottom"]  # price pulled up to zone, now rejecting DOWN
        else:
            entry_price = zone["top"]  # price pulled down to zone, now rejecting UP

        # Use current price if it's already past the entry edge
        if direction == -1 and current_price < entry_price:
            entry_price = current_price
        elif direction == 1 and current_price > entry_price:
            entry_price = current_price

        # Min zone size check
        zone_size_pct = (zone["top"] - zone["bottom"]) / entry_price * 100
        if zone_size_pct < 0.1:
            return None

        # ─── STOP LOSS: Above/Below the pullback zone ───────────────────
        # SHORT: SL above the zone TOP (the highest point of the pullback)
        # LONG:  SL below the zone BOTTOM (the lowest point of the pullback)
        swings = market_structure.get_swing_levels(ltf_df, lookback=30)

        if direction == -1:
            # SL above the zone top or the recent swing high, whichever is higher
            highs = swings.get("swing_highs", [])
            ref_level = float(zone["top"])
            if highs:
                swing_high = float(highs[-1][1])
                ref_level = max(ref_level, swing_high)
        else:
            # SL below the zone bottom or the recent swing low, whichever is lower
            lows = swings.get("swing_lows", [])
            ref_level = float(zone["bottom"])
            if lows:
                swing_low = float(lows[-1][1])
                ref_level = min(ref_level, swing_low)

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
            entry_type="market",
            stop_loss=round(stop_loss, 8),
            take_profit=[round(tp1, 8), round(tp2, 8)],
            trigger_reason=f"Trend Pullback: {analysis['entry_source']} + {analysis['confirmation']} | pullback {analysis.get('pullback_size_pct', 0):.1f}% @ ${entry_price:,.4f} ({analysis['aligned_count']}/3 TF)",
            metadata={
                "strategy": "trend_pullback",
                "base_confidence": BASE_CONFIDENCE,
                "entry_source": analysis["entry_source"],
                "aligned_count": analysis["aligned_count"],
                "pullback_size_pct": analysis.get("pullback_size_pct", 0),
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
            return f"✅ {d} Trend Pullback ({src} + {conf}, pullback {pb:.1f}%, {result['aligned_count']}/3 TF)"
        if result and result.get("_status"):
            return f"⏳ {result['_status']}"
        return "⏳ Trend alignment bekleniyor"

    def _no_setup(self, status: str) -> Optional[dict]:
        return {"setup_valid": False, "_status": status}
