"""
Abstract Base Strategy — all strategies must subclass this.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Optional

import numpy as np
import pandas as pd


def calc_atr(df: pd.DataFrame, period: int = 20) -> float:
    """Calculate Average True Range for a DataFrame.

    Returns ATR as absolute price value. Use for dynamic stop sizing:
        stop_loss = structure_level - atr * multiplier
    """
    if df is None or len(df) < period + 1:
        return 0.0
    high = df["high"].values
    low = df["low"].values
    close = df["close"].values
    tr = np.maximum(
        high - low,
        np.maximum(np.abs(high - np.roll(close, 1)), np.abs(low - np.roll(close, 1))),
    )
    tr[0] = high[0] - low[0]
    return float(np.mean(tr[-period:]))


@dataclass
class EntrySetup:
    """Entry setup returned by a strategy."""

    direction: str  # 'long' | 'short'
    entry_price: float
    entry_type: str  # 'limit' | 'market'
    stop_loss: float
    take_profit: list[float]  # Tiered TP levels
    trigger_reason: str
    metadata: dict = field(default_factory=dict)

    # Dual entry: better price alternative (limit order at key level)
    limit_entry_price: Optional[float] = None
    limit_stop_loss: Optional[float] = None
    limit_take_profit: Optional[list[float]] = None
    limit_reason: Optional[str] = None


class BaseStrategy(ABC):
    """Base class for all trading strategies.

    Subclass this and implement analyze(), get_entry(), get_exit().
    The signal_engine calls these methods in order.
    """

    name: str = "BaseStrategy"
    version: str = "1.0.0"
    required_timeframes: list[str] = []

    @abstractmethod
    def analyze(
        self, df_dict: dict[str, pd.DataFrame], config: dict
    ) -> Optional[dict]:
        """Run strategy-specific analysis across timeframes.

        Args:
            df_dict: Multi-TF DataFrames (already enriched by core modules)
            config: Configuration dict

        Returns:
            Analysis dict with strategy-specific keys, or None if no setup.
        """
        pass

    @abstractmethod
    def get_entry(
        self, df_dict: dict[str, pd.DataFrame], analysis: dict
    ) -> Optional[EntrySetup]:
        """Determine entry parameters based on analysis.

        Args:
            df_dict: Multi-TF DataFrames
            analysis: Results from analyze()

        Returns:
            EntrySetup if conditions met, None otherwise.
        """
        pass

    @abstractmethod
    def get_exit(
        self,
        df_dict: dict[str, pd.DataFrame],
        position: dict,
        analysis: dict,
    ) -> Optional[dict]:
        """Check exit conditions for an open position.

        Args:
            df_dict: Multi-TF DataFrames
            position: Current position info
            analysis: Latest analysis results

        Returns:
            {"action": "close", "reason": "..."} or None.
        """
        pass

    def get_config(self) -> dict:
        """Return strategy-specific default configuration."""
        return {}

    @staticmethod
    def calc_structural_sl_tp(
        direction: int,
        entry_price: float,
        ref_sl_level: float,
        ltf_df: pd.DataFrame,
        mtf_df: pd.DataFrame,
        atr: float,
        ltf_lookback: int = 80,
        mtf_lookback: int = 40,
    ) -> Optional[tuple[float, float, float]]:
        """Calculate structural SL/TP using swing levels.

        Args:
            direction: 1 for long, -1 for short
            entry_price: planned entry price
            ref_sl_level: strategy-specific reference (zone bottom, OB bottom, sweep level, etc.)
            ltf_df: lower timeframe DataFrame (enriched)
            mtf_df: middle timeframe DataFrame (enriched)
            atr: Average True Range value
            ltf_lookback: swing search lookback for LTF
            mtf_lookback: swing search lookback for MTF

        Returns:
            (stop_loss, tp1, tp2) or None if risk is invalid.
        """
        from core import market_structure

        if atr <= 0:
            return None

        ltf_swings = market_structure.get_swing_levels(ltf_df, lookback=ltf_lookback)
        mtf_swings = market_structure.get_swing_levels(mtf_df, lookback=mtf_lookback)

        if direction == 1:
            # --- LONG SL: nearest swing low below ref_sl_level (closest to price) ---
            candidates = [(i, p) for i, p in ltf_swings["swing_lows"] if p < ref_sl_level]
            if candidates:
                struct_sl = max(candidates, key=lambda x: x[1])[1]
                stop_loss = struct_sl - atr * 0.5
            else:
                stop_loss = ref_sl_level - atr * 1.5

            risk = entry_price - stop_loss
            if risk <= 0 or risk / entry_price > 0.05:
                return None

            # --- LONG TP1: nearest LTF swing high above entry, at least 1R away ---
            tp1 = None
            sh_candidates = [(i, p) for i, p in ltf_swings["swing_highs"]
                             if p > entry_price and p - entry_price >= risk]
            if sh_candidates:
                tp1 = min(sh_candidates, key=lambda x: x[1])[1]
            if tp1 is None:
                sh_candidates = [(i, p) for i, p in mtf_swings["swing_highs"]
                                 if p > entry_price and p - entry_price >= risk]
                if sh_candidates:
                    tp1 = min(sh_candidates, key=lambda x: x[1])[1]
            if tp1 is None:
                tp1 = entry_price + risk * 2.0

            # --- LONG TP2: next swing high above TP1 ---
            tp2 = None
            tp2_candidates = [(i, p) for i, p in mtf_swings["swing_highs"] if p > tp1]
            if tp2_candidates:
                tp2 = min(tp2_candidates, key=lambda x: x[1])[1]
            if tp2 is None:
                tp2 = entry_price + risk * 3.0
        else:
            # --- SHORT SL: nearest swing high above ref_sl_level (closest to price) ---
            candidates = [(i, p) for i, p in ltf_swings["swing_highs"] if p > ref_sl_level]
            if candidates:
                struct_sl = min(candidates, key=lambda x: x[1])[1]
                stop_loss = struct_sl + atr * 0.5
            else:
                stop_loss = ref_sl_level + atr * 1.5

            risk = stop_loss - entry_price
            if risk <= 0 or risk / entry_price > 0.05:
                return None

            # --- SHORT TP1: nearest LTF swing low below entry, at least 1R away ---
            tp1 = None
            sl_candidates = [(i, p) for i, p in ltf_swings["swing_lows"]
                             if p < entry_price and entry_price - p >= risk]
            if sl_candidates:
                tp1 = max(sl_candidates, key=lambda x: x[1])[1]
            if tp1 is None:
                sl_candidates = [(i, p) for i, p in mtf_swings["swing_lows"]
                                 if p < entry_price and entry_price - p >= risk]
                if sl_candidates:
                    tp1 = max(sl_candidates, key=lambda x: x[1])[1]
            if tp1 is None:
                tp1 = entry_price - risk * 2.0

            # --- SHORT TP2: next swing low below TP1 ---
            tp2 = None
            tp2_candidates = [(i, p) for i, p in mtf_swings["swing_lows"] if p < tp1]
            if tp2_candidates:
                tp2 = max(tp2_candidates, key=lambda x: x[1])[1]
            if tp2 is None:
                tp2 = entry_price - risk * 3.0

        return (stop_loss, tp1, tp2)

    @staticmethod
    def _get_tf_by_role(df_dict: dict, role: str) -> pd.DataFrame | None:
        """Get a DataFrame from df_dict by role (htf, mtf, ltf).

        Uses timeframe period ordering: larger TF = HTF, smaller = LTF.
        Works regardless of which specific TF strings are in df_dict.

        Args:
            df_dict: {"4h": df, "1h": df, "15m": df} or any TF combination
            role: "htf" (longest), "mtf" (middle), "ltf" (shortest)

        Returns:
            DataFrame for the requested role, or None if unavailable.
        """
        TF_MINUTES = {
            "1m": 1, "3m": 3, "5m": 5, "15m": 15, "30m": 30,
            "1h": 60, "2h": 120, "4h": 240, "6h": 360, "8h": 480,
            "12h": 720, "1d": 1440, "1w": 10080,
        }
        sorted_keys = sorted(
            df_dict.keys(),
            key=lambda k: TF_MINUTES.get(k, 999),
            reverse=True,
        )
        if not sorted_keys:
            return None

        role_map = {"htf": 0, "mtf": 1, "ltf": -1}
        idx = role_map.get(role, -1)
        if abs(idx) >= len(sorted_keys):
            idx = 0
        return df_dict[sorted_keys[idx]]
