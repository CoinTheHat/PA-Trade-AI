"""
Abstract Base Strategy — all strategies must subclass this.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Optional
import logging

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)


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

    @abstractmethod
    def get_status(
        self, df_dict: dict[str, pd.DataFrame], config: dict
    ) -> str:
        """Return a human-readable status string for the strategy."""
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
        """Calculate structural SL + DOL-based TP.

        SL: structural swing level + ATR buffer (unchanged).
        TP: ICT/SMC Draw on Liquidity targets via find_dol_targets().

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

        if direction == 1:
            # --- LONG SL: nearest swing low below ref_sl_level (closest to price) ---
            candidates = [(i, p) for i, p in ltf_swings["swing_lows"] if p < ref_sl_level]
            if candidates:
                struct_sl = max(candidates, key=lambda x: x[1])[1]
                stop_loss = struct_sl - atr * 1.0
            else:
                stop_loss = ref_sl_level - atr * 1.2

            risk = entry_price - stop_loss
            if risk <= 0 or risk / entry_price > 0.03:
                return None
        else:
            # --- SHORT SL: nearest swing high above ref_sl_level (closest to price) ---
            candidates = [(i, p) for i, p in ltf_swings["swing_highs"] if p > ref_sl_level]
            if candidates:
                struct_sl = min(candidates, key=lambda x: x[1])[1]
                stop_loss = struct_sl + atr * 1.0
            else:
                stop_loss = ref_sl_level + atr * 1.2

            risk = stop_loss - entry_price
            if risk <= 0 or risk / entry_price > 0.03:
                return None

        # --- TP: DOL-based targets (ICT/SMC) ---
        targets = BaseStrategy.find_dol_targets(
            direction=direction,
            entry_price=entry_price,
            risk=risk,
            ltf_df=ltf_df,
            mtf_df=mtf_df,
            atr=atr,
            min_rr=1.0,
        )
        if not targets:
            return None  # no real DOL targets — caller handles None
        tp1 = targets[0]
        tp2 = targets[1] if len(targets) > 1 else (
            entry_price + risk * 3.0 if direction == 1 else entry_price - risk * 3.0
        )

        return (stop_loss, tp1, tp2)

    @staticmethod
    def find_dol_targets(
        direction: int,
        entry_price: float,
        risk: float,
        ltf_df: pd.DataFrame,
        mtf_df: pd.DataFrame,
        atr: float,
        min_rr: float = 1.0,
        sub_ltf_df: pd.DataFrame | None = None,
    ) -> list[float]:
        """Find Draw on Liquidity (DOL) targets for TP calculation.

        ICT/SMC priority:
            1. Equal Highs/Lows (strongest liquidity magnet)
            2. Unswept Liquidity Pools (swept ones filtered out)
            3. Opposing OB/FVG (far edge, not midpoint)
            4. S/R Channels (center)
            5. Previous Session Extremes (prev daily/weekly H/L)
            6. Swing Levels (fallback)

        Args:
            direction: 1 for long, -1 for short
            entry_price: planned entry price
            risk: absolute risk (|entry - sl|)
            ltf_df: lower timeframe DataFrame (enriched)
            mtf_df: middle timeframe DataFrame (enriched)
            atr: Average True Range value
            min_rr: minimum R:R for a target to qualify (default 1.0)
            sub_ltf_df: optional sub-LTF DataFrame (e.g. 5m) for finer
                        S/R and swing target detection

        Returns:
            Sorted list of TP levels [tp1, tp2, ...]. 0-2 elements.
            Empty list if no real DOL targets found (score >= 4).
        """
        from core import market_structure, order_block, fvg_detector, sr_channels

        if risk <= 0 or atr <= 0:
            # Fallback: use percentage-based targets when ATR unavailable
            fallback_dist = entry_price * 0.02  # 2% as minimum fallback
            if direction == 1:
                return [entry_price + fallback_dist, entry_price + fallback_dist * 2]
            return [entry_price - fallback_dist, entry_price - fallback_dist * 2]

        min_dist_tp1 = risk * max(min_rr, 1.5)   # TP1 at least 1.5R
        min_dist_tp2 = risk * max(min_rr + 0.5, 2.5)  # TP2 at least 2.5R
        # (price, source_score) — higher score = stronger DOL target
        raw_targets: list[tuple[float, int]] = []

        # DataFrames to scan for targets (include sub-LTF if available)
        _main_dfs = [d for d in (ltf_df, mtf_df) if d is not None]
        _all_dfs = list(_main_dfs)
        if sub_ltf_df is not None and len(sub_ltf_df) > 50:
            _all_dfs.append(sub_ltf_df)

        # ── 1. Equal Highs / Lows (score=10) ──
        for df in (ltf_df, mtf_df):
            if df is None:
                continue
            if direction == 1 and "equal_highs" in df.columns and "eq_level" in df.columns:
                mask = df["equal_highs"] & df["eq_level"].notna()
                for lvl in df.loc[mask, "eq_level"].unique():
                    lvl_f = float(lvl)
                    if lvl_f > entry_price:
                        raw_targets.append((lvl_f, 10))
            elif direction == -1 and "equal_lows" in df.columns and "eq_level" in df.columns:
                mask = df["equal_lows"] & df["eq_level"].notna()
                for lvl in df.loc[mask, "eq_level"].unique():
                    lvl_f = float(lvl)
                    if lvl_f < entry_price:
                        raw_targets.append((lvl_f, 10))

        # ── 2. Unswept Liquidity Pools (score=8) ──
        for df in (ltf_df, mtf_df):
            if df is None or "liquidity_pool" not in df.columns or "liquidity_swept" not in df.columns:
                continue
            if direction == 1:
                # Buyside liquidity above (pool=1, not swept)
                mask = (df["liquidity_pool"] == 1) & (~df["liquidity_swept"]) & df["liquidity_level"].notna()
                for lvl in df.loc[mask, "liquidity_level"].unique():
                    lvl_f = float(lvl)
                    if lvl_f > entry_price:
                        raw_targets.append((lvl_f, 8))
            else:
                # Sellside liquidity below (pool=-1, not swept)
                mask = (df["liquidity_pool"] == -1) & (~df["liquidity_swept"]) & df["liquidity_level"].notna()
                for lvl in df.loc[mask, "liquidity_level"].unique():
                    lvl_f = float(lvl)
                    if lvl_f < entry_price:
                        raw_targets.append((lvl_f, 8))

        # ── 3. Opposing OB / FVG — far EDGE, not midpoint (score=6) ──
        opp_dir = -direction
        for df in (ltf_df, mtf_df):
            if df is None:
                continue
            try:
                obs = order_block.get_active_obs(df, lookback=60)
                for ob in obs:
                    if ob["direction"] == opp_dir:
                        # Far edge: long → opposing OB bottom, short → opposing OB top
                        edge = ob["bottom"] if direction == 1 else ob["top"]
                        if (direction == 1 and edge > entry_price) or \
                           (direction == -1 and edge < entry_price):
                            raw_targets.append((float(edge), 6))
            except Exception as e:
                logger.debug("OB target detection failed: %s", e)
            try:
                fvgs = fvg_detector.get_active_fvgs(df, lookback=40)
                for fvg in fvgs:
                    if fvg["direction"] == opp_dir:
                        # Far edge: long → bearish FVG bottom, short → bullish FVG top
                        edge = fvg["bottom"] if direction == 1 else fvg["top"]
                        if (direction == 1 and edge > entry_price) or \
                           (direction == -1 and edge < entry_price):
                            raw_targets.append((float(edge), 6))
            except Exception as e:
                logger.debug("FVG target detection failed: %s", e)

        # ── 4. S/R Channels (score=5) — scan all TFs incl. sub-LTF ──
        for df in _all_dfs:
            try:
                sr_zones = sr_channels.get_sr_channels(df, max_channels=6)
                for sr in sr_zones:
                    center = sr["center"]
                    if (direction == 1 and center > entry_price) or \
                       (direction == -1 and center < entry_price):
                        raw_targets.append((float(center), 5))
            except Exception as e:
                logger.debug("S/R target detection failed: %s", e)

        # ── 5. Previous Session Extremes (score=4) ──
        ref_df = mtf_df if mtf_df is not None else ltf_df
        if ref_df is not None:
            for col_h, col_l in [
                ("prev_1d_high", "prev_1d_low"),
                ("prev_1w_high", "prev_1w_low"),
            ]:
                if direction == 1 and col_h in ref_df.columns:
                    val = ref_df[col_h].iloc[-1]
                    if pd.notna(val) and float(val) > entry_price:
                        raw_targets.append((float(val), 4))
                elif direction == -1 and col_l in ref_df.columns:
                    val = ref_df[col_l].iloc[-1]
                    if pd.notna(val) and float(val) < entry_price:
                        raw_targets.append((float(val), 4))

        # ── 6. Swing Levels — fallback (score=2) ──
        _swing_sources = [(ltf_df, 80), (mtf_df, 40)]
        if sub_ltf_df is not None and len(sub_ltf_df) > 50:
            _swing_sources.append((sub_ltf_df, 250))  # 5m: 250 bars ≈ 20h
        for df, lookback in _swing_sources:
            if df is None:
                continue
            swings = market_structure.get_swing_levels(df, lookback=lookback)
            if direction == 1:
                for _, p in swings["swing_highs"]:
                    if p > entry_price:
                        raw_targets.append((float(p), 2))
            else:
                for _, p in swings["swing_lows"]:
                    if p < entry_price:
                        raw_targets.append((float(p), 2))

        # ── Filter & sort ──
        # Remove duplicates within ATR*0.1 proximity (keep highest score)
        deduped: list[tuple[float, int]] = []
        proximity = atr * 0.1
        for price, score in sorted(raw_targets, key=lambda x: -x[1]):
            if not any(abs(price - dp) < proximity for dp, _ in deduped):
                deduped.append((price, score))

        # Filter by min/max distance (cap at 8 ATR to avoid unrealistic targets)
        # MIN_TARGET_SCORE=4 filters out weak swing levels (score=2)
        max_dist = atr * 8
        MIN_TARGET_SCORE = 4
        qualified = [(p, s) for p, s in deduped
                     if s >= MIN_TARGET_SCORE
                     and min_dist_tp1 <= abs(p - entry_price) <= max_dist]

        # Sort by distance ascending (nearest first), score as tiebreaker
        # This ensures TP1 < TP2 for LONG, TP1 > TP2 for SHORT
        if direction == 1:
            qualified.sort(key=lambda x: (x[0], -x[1]))
        else:
            qualified.sort(key=lambda x: (-x[0], -x[1]))

        targets = [p for p, _ in qualified]

        # TP1 = nearest qualified target (>= 1.5R)
        # TP2 = must be at least 2.5R from entry (skip close clusters)
        if len(targets) >= 2:
            tp1 = targets[0]
            tp2_candidates = [t for t in targets[1:] if abs(t - entry_price) >= min_dist_tp2]
            if tp2_candidates:
                targets = [tp1, tp2_candidates[0]]
            else:
                targets = [tp1]  # no valid TP2, return single target

        # No fallback — return only real DOL targets (may be empty)
        return targets[:2]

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

        n = len(sorted_keys)
        if n == 1:
            return df_dict[sorted_keys[0]]
        if n == 2:
            role_map = {"htf": 0, "mtf": 0, "ltf": 1}
        else:
            role_map = {"htf": 0, "mtf": n // 2, "ltf": n - 1}
        idx = role_map.get(role, n - 1)
        return df_dict[sorted_keys[idx]]
