"""
PA Strategy: Breakout + Retest (AlgoAlpha Method)

Uses structural Pivot High / Pivot Low to detect breakout levels,
then checks if price has retested that level within ATR tolerance.

Based on: AlgoAlpha - Breakout & Retest [Pine Script]
Pine Script logic: 
  - Pivot High / Low detection (left=7, right=3)
  - Keep last N swing points in memory
  - Tolerance = ATR(40) * 2.0
  - Signal: new PL near stored SH = bullish retest, new PH near stored SL = bearish retest
"""

from typing import Optional

import numpy as np
import pandas as pd

from strategies.base_strategy import BaseStrategy, EntrySetup, calc_atr
from core.utils import get_logger

logger = get_logger(__name__)

BASE_CONFIDENCE = 72

# ── AlgoAlpha Defaults ──────────────────────────────────────────────────────
LEFT_BARS = 7        # Pivot lookback (left)
RIGHT_BARS = 3       # Pivot confirmation (right)
MEMORY = 3           # Last N swing points to keep in memory
ATR_LENGTH = 40      # ATR period for tolerance
ATR_MULT = 1.0       # ATR multiplier for tolerance


def _pivot_highs(df: pd.DataFrame, left: int, right: int) -> list[tuple[int, float]]:
    """Return list of (bar_index, price) for all confirmed Pivot Highs."""
    highs = df["high"].values
    n = len(highs)
    pivots = []
    for i in range(left, n - right):
        window = highs[i - left: i + right + 1]
        if highs[i] == max(window) and list(window).count(highs[i]) == 1:
            pivots.append((i, float(highs[i])))
    return pivots


def _pivot_lows(df: pd.DataFrame, left: int, right: int) -> list[tuple[int, float]]:
    """Return list of (bar_index, price) for all confirmed Pivot Lows."""
    lows = df["low"].values
    n = len(lows)
    pivots = []
    for i in range(left, n - right):
        window = lows[i - left: i + right + 1]
        if lows[i] == min(window) and list(window).count(lows[i]) == 1:
            pivots.append((i, float(lows[i])))
    return pivots


def _calc_atr_series(df: pd.DataFrame, length: int) -> np.ndarray:
    """Calculate ATR series using Wilder's RMA (same as Pine Script ta.atr)."""
    high = df["high"].values
    low = df["low"].values
    close = df["close"].values
    n = len(close)

    tr = np.zeros(n)
    tr[0] = high[0] - low[0]
    for i in range(1, n):
        tr[i] = max(high[i] - low[i], abs(high[i] - close[i - 1]), abs(low[i] - close[i - 1]))

    # Wilder's RMA = EMA with alpha = 1/length
    atr = np.zeros(n)
    atr[length - 1] = np.mean(tr[:length])
    alpha = 1.0 / length
    for i in range(length, n):
        atr[i] = alpha * tr[i] + (1 - alpha) * atr[i - 1]
    return atr


class PaBreakoutRetest(BaseStrategy):
    name = "PaBreakoutRetest"
    version = "2.0.0"
    required_timeframes = ["15m", "1h", "4h"]

    def get_config(self) -> dict:
        return {
            "left_bars": LEFT_BARS,
            "right_bars": RIGHT_BARS,
            "memory": MEMORY,
            "atr_length": ATR_LENGTH,
            "atr_multiplier": ATR_MULT,
            "min_rr": 2.5,
            "min_rr_tp1": 1.2,
        }

    def analyze(self, df_dict: dict[str, pd.DataFrame], config: dict) -> Optional[dict]:
        tf = config.get("timeframes", {})
        htf_df = df_dict.get(tf.get("htf", "4h"))
        ltf_df = df_dict.get(tf.get("ltf", "15m"))
        if ltf_df is None or len(ltf_df) < LEFT_BARS + RIGHT_BARS + ATR_LENGTH + 5:
            return None

        cfg = self.get_config()
        left = cfg["left_bars"]
        right = cfg["right_bars"]
        mem = cfg["memory"]
        atr_length = cfg["atr_length"]
        atr_mult = cfg["atr_multiplier"]

        htf_trend = int(htf_df["trend"].iloc[-1]) if htf_df is not None and "trend" in htf_df.columns else 0

        # ── Calculate ATR tolerance (Wilder's RMA, like Pine Script) ──
        atr_series = _calc_atr_series(ltf_df, atr_length)
        current_atr = float(atr_series[-1])
        tolerance = current_atr * atr_mult

        # ── Build pivot lists over full history ──
        ph_list = _pivot_highs(ltf_df, left, right)  # (idx, price)
        pl_list = _pivot_lows(ltf_df, left, right)

        if not ph_list or not pl_list:
            return self._no_setup("Pivot yok")

        current_price = float(ltf_df["close"].iloc[-1])

        # ──────────────────────────────────────────────────────────────────────
        # BEARISH RETEST  (AlgoAlpha: new PH near stored SL)
        # New Pivot High forms → search closest Swing Low → if distance < tol
        # AND low of PH bar < stored SL price → bearish retest confirmed
        # ──────────────────────────────────────────────────────────────────────
        # Check both bearish and bullish retests, pick the best one
        bearish_setup = None
        bullish_setup = None

        last_ph = ph_list[-1]   # Freshest pivot high (recently confirmed)
        ph_bar, ph_price = last_ph

        # Memory: last N swing lows strictly before the PH
        recent_sls = [p for p in pl_list if p[0] < ph_bar][-mem:]
        if recent_sls:
            # Find closest swing low to this pivot high
            closest_sl = min(recent_sls, key=lambda p: abs(p[1] - ph_price))
            sl_bar, sl_price = closest_sl
            dist_bear = abs(ph_price - sl_price)
            if not (0 <= ph_bar < len(ltf_df)):
                return self._no_setup("ph_bar out of bounds")
            ph_bar_low = float(ltf_df["low"].iloc[ph_bar])

            if dist_bear < tolerance and ph_bar_low < sl_price:
                # Bearish retest: PH formed near SL, and the PH candle poked below SL
                if htf_trend <= 0:  # Must not be bullish on HTF
                    bearish_setup = {
                        "setup_valid": True,
                        "setup_direction": -1,
                        "htf_trend": htf_trend,
                        "breakout_level": sl_price,
                        "pivot_bar": ph_bar,
                        "atr": current_atr,
                        "tolerance": tolerance,
                        "confirmation_type": "bearish_pivot_retest",
                        "_dist": dist_bear,
                    }

        # ──────────────────────────────────────────────────────────────────────
        # BULLISH RETEST  (AlgoAlpha: new PL near stored SH)
        # ──────────────────────────────────────────────────────────────────────
        last_pl = pl_list[-1]
        pl_bar, pl_price = last_pl

        recent_shs = [p for p in ph_list if p[0] < pl_bar][-mem:]
        if recent_shs:
            closest_sh = min(recent_shs, key=lambda p: abs(p[1] - pl_price))
            sh_bar, sh_price = closest_sh
            dist_bull = abs(pl_price - sh_price)
            if not (0 <= pl_bar < len(ltf_df)):
                return self._no_setup("pl_bar out of bounds")
            pl_bar_high = float(ltf_df["high"].iloc[pl_bar])

            if dist_bull < tolerance and pl_bar_high > sh_price:
                # Bullish retest: PL formed near SH, and the PL candle poked above SH
                if htf_trend >= 0:  # Must not be bearish on HTF
                    bullish_setup = {
                        "setup_valid": True,
                        "setup_direction": 1,
                        "htf_trend": htf_trend,
                        "breakout_level": sh_price,
                        "pivot_bar": pl_bar,
                        "atr": current_atr,
                        "tolerance": tolerance,
                        "confirmation_type": "bullish_pivot_retest",
                        "_dist": dist_bull,
                    }

        # Pick the setup with the tighter distance (more precise retest)
        if bearish_setup and bullish_setup:
            result = bearish_setup if bearish_setup["_dist"] <= bullish_setup["_dist"] else bullish_setup
        elif bearish_setup:
            result = bearish_setup
        elif bullish_setup:
            result = bullish_setup
        else:
            return self._no_setup("Pivot retest yok")

        result.pop("_dist", None)
        return result

    def get_entry(self, df_dict: dict[str, pd.DataFrame], analysis: dict) -> Optional[EntrySetup]:
        if not analysis or not analysis.get("setup_valid"):
            return None

        direction = int(analysis["setup_direction"])
        ltf_df = self._get_tf_by_role(df_dict, "ltf")
        mtf_df = self._get_tf_by_role(df_dict, "mtf")
        if ltf_df is None:
            return None
        if mtf_df is None:
            mtf_df = ltf_df

        current_price = float(ltf_df["close"].iloc[-1])
        entry_price = current_price  # Market entry at current price

        # ── ATR-based Stop Loss (Pine Script formula) ──────────────────────
        # Long  SL: Low - (ATR * 1.5)
        # Short SL: High + (ATR * 1.5)
        from core.risk_manager import calc_atr_stop_loss
        stop_loss = calc_atr_stop_loss(ltf_df, direction="long" if direction == 1 else "short")
        if stop_loss <= 0:
            # Fallback to structural SL
            atr = float(analysis.get("atr", calc_atr(ltf_df)))
            ref_level = float(analysis["breakout_level"])
            result = self.calc_structural_sl_tp(direction, entry_price, ref_level, ltf_df, mtf_df, atr)
            if result is None:
                return None
            stop_loss, tp1, tp2 = result
        else:
            # Calculate TPs structurally
            atr = float(analysis.get("atr", calc_atr(ltf_df)))
            ref_level = float(analysis["breakout_level"])
            result = self.calc_structural_sl_tp(direction, entry_price, ref_level, ltf_df, mtf_df, atr)
            if result is None:
                risk = abs(entry_price - stop_loss)
                if risk <= 0:
                    return None
                # DOL-based TP fallback (ICT/SMC liquidity targets)
                dol_targets = self.find_dol_targets(
                    direction=direction, entry_price=entry_price,
                    risk=risk, ltf_df=ltf_df, mtf_df=mtf_df, atr=atr,
                )
                if len(dol_targets) >= 2:
                    tp1, tp2 = dol_targets[0], dol_targets[1]
                elif len(dol_targets) == 1:
                    tp1 = dol_targets[0]
                    tp2 = entry_price + risk * 2.5 * (1 if direction == 1 else -1)
                else:
                    # Last resort: risk multiples
                    tp1 = entry_price + risk * 1.5 * (1 if direction == 1 else -1)
                    tp2 = entry_price + risk * 2.5 * (1 if direction == 1 else -1)
            else:
                _, tp1, tp2 = result

        # Validate SL is on the correct side
        if direction == 1 and stop_loss >= entry_price:
            return None
        if direction == -1 and stop_loss <= entry_price:
            return None

        from core.risk_manager import calculate_rr
        cfg = self.get_config()
        rr_tp1 = calculate_rr(entry_price, stop_loss, tp1)
        rr_final = calculate_rr(entry_price, stop_loss, tp2)
        if rr_tp1 < cfg["min_rr_tp1"] or rr_final < cfg["min_rr"]:
            return None

        dir_str = "long" if direction == 1 else "short"
        return EntrySetup(
            direction=dir_str,
            entry_price=round(entry_price, 8),
            entry_type="market",
            stop_loss=round(stop_loss, 8),
            take_profit=[round(tp1, 8), round(tp2, 8)],
            trigger_reason=f"PA Breakout Retest ({analysis['confirmation_type']})",
            metadata={
                "strategy": "pa_breakout_retest",
                "base_confidence": BASE_CONFIDENCE,
                "breakout_level": round(analysis.get("breakout_level", 0.0), 6),
                "atr_tolerance": round(analysis.get("tolerance", 0.0), 6),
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
                int(v) == -dir_int for v in ltf_df[col].iloc[-4:].values if int(v) != 0
            ):
                return {"action": "close", "reason": f"Ters {col.upper()}"}
        return None

    def get_status(self, df_dict: dict, config: dict) -> str:
        result = self.analyze(df_dict, config)
        if result and result.get("setup_valid"):
            d = "LONG" if result["setup_direction"] == 1 else "SHORT"
            return f"✅ {d} Pivot Retest"
        if result and result.get("_status"):
            return f"⏳ {result['_status']}"
        return "⏳ Pivot retest aranıyor"

    def _no_setup(self, status: str) -> dict:
        return {"setup_valid": False, "_status": status}
