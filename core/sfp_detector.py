"""
Swing Failure Pattern (SFP) Detector
Ported from LuxAlgo's PineScript indicator to Python.

Original: Swing Failure Pattern [LuxAlgo] (CC BY-NC-SA 4.0)
https://creativecommons.org/licenses/by-nc-sa/4.0/

Detects Swing Failure Patterns where price sweeps a swing high/low
but closes back inside, signaling a potential reversal.
"""

import pandas as pd
import numpy as np
from dataclasses import dataclass
from typing import Optional


@dataclass
class Swing:
    bar_index: int = 0
    price: float = 0.0


@dataclass
class Pivot:
    swing_prc: float = 0.0
    swing_bix: int = 0
    oppos_prc: float = 0.0
    oppos_bix: int = 0
    active: bool = False
    confirmed: bool = False


@dataclass
class SFPSignal:
    bar_index: int = 0
    direction: str = ""        # "bullish" or "bearish"
    swing_price: float = 0.0
    swing_bar: int = 0
    wick_high: float = 0.0
    wick_low: float = 0.0
    oppos_price: float = 0.0
    oppos_bar: int = 0
    confirmed: bool = False
    confirm_bar: Optional[int] = None


def detect_pivot_highs(highs: pd.Series, length: int) -> pd.Series:
    """Detect pivot highs: left=length, right=1 (LuxAlgo ta.pivothigh(len, 1))."""
    result = pd.Series(np.nan, index=highs.index)
    for i in range(length, len(highs) - 1):
        candidate = highs.iloc[i]
        left_window = highs.iloc[i - length : i]
        right_window = highs.iloc[i + 1 : i + 2]
        if candidate >= left_window.max() and candidate >= right_window.max():
            result.iloc[i + 1] = candidate
    return result


def detect_pivot_lows(lows: pd.Series, length: int) -> pd.Series:
    """Detect pivot lows: left=length, right=1."""
    result = pd.Series(np.nan, index=lows.index)
    for i in range(length, len(lows) - 1):
        candidate = lows.iloc[i]
        left_window = lows.iloc[i - length : i]
        right_window = lows.iloc[i + 1 : i + 2]
        if candidate <= left_window.min() and candidate <= right_window.min():
            result.iloc[i + 1] = candidate
    return result


def scan_sfp(
    df: pd.DataFrame,
    swing_length: int = 5,
    detect_bullish: bool = True,
    detect_bearish: bool = True,
    max_bars_active: int = 500,
) -> list[SFPSignal]:
    """
    Scan OHLCV DataFrame for Swing Failure Patterns (LuxAlgo logic).

    Returns all detected SFP signals with confirmation status.
    """
    df = df.copy().reset_index(drop=True)
    signals: list[SFPSignal] = []

    pivot_highs = detect_pivot_highs(df["high"], swing_length)
    pivot_lows = detect_pivot_lows(df["low"], swing_length)

    swingH = Swing()
    swingL = Swing()
    pivH = Pivot()
    pivL = Pivot()

    for i in range(swing_length + 1, len(df)):
        o, h, l, c = df["open"].iloc[i], df["high"].iloc[i], df["low"].iloc[i], df["close"].iloc[i]

        # ── Bearish SFP ──
        if detect_bearish:
            if not np.isnan(pivot_highs.iloc[i]):
                swingH.bar_index = i - 1
                swingH.price = pivot_highs.iloc[i]

            sw = swingH.price
            bx = swingH.bar_index

            if sw > 0 and h > sw and o < sw and c < sw:
                opposL = sw
                opposB = i
                for k in range(1, i - bx):
                    idx = i - k
                    if df["low"].iloc[idx] < opposL:
                        opposL = df["low"].iloc[idx]
                        opposB = idx

                if not pivH.confirmed and pivH.active:
                    signals = [
                        s for s in signals
                        if not (s.direction == "bearish" and s.bar_index == pivH.swing_bix and not s.confirmed)
                    ]

                pivH = Pivot(
                    swing_prc=sw, swing_bix=bx,
                    oppos_prc=opposL, oppos_bix=opposB,
                    active=True, confirmed=False,
                )
                signals.append(SFPSignal(
                    bar_index=i, direction="bearish",
                    swing_price=sw, swing_bar=bx,
                    wick_high=h, wick_low=l,
                    oppos_price=opposL, oppos_bar=opposB,
                ))

            if pivH.active and not pivH.confirmed:
                if c < pivH.oppos_prc:
                    pivH.confirmed = True
                    for s in reversed(signals):
                        if s.direction == "bearish" and not s.confirmed:
                            s.confirmed = True
                            s.confirm_bar = i
                            break

            if pivH.active:
                if (i - pivH.swing_bix > max_bars_active) or (c > pivH.swing_prc):
                    pivH.active = False
                    if not pivH.confirmed:
                        signals = [
                            s for s in signals
                            if not (s.direction == "bearish" and s.swing_bar == pivH.swing_bix and not s.confirmed)
                        ]

        # ── Bullish SFP ──
        if detect_bullish:
            if not np.isnan(pivot_lows.iloc[i]):
                swingL.bar_index = i - 1
                swingL.price = pivot_lows.iloc[i]

            sw = swingL.price
            bx = swingL.bar_index

            if sw > 0 and l < sw and o > sw and c > sw:
                opposH = sw
                opposB = i
                for k in range(1, i - bx):
                    idx = i - k
                    if df["high"].iloc[idx] > opposH:
                        opposH = df["high"].iloc[idx]
                        opposB = idx

                if not pivL.confirmed and pivL.active:
                    signals = [
                        s for s in signals
                        if not (s.direction == "bullish" and s.bar_index == pivL.swing_bix and not s.confirmed)
                    ]

                pivL = Pivot(
                    swing_prc=sw, swing_bix=bx,
                    oppos_prc=opposH, oppos_bix=opposB,
                    active=True, confirmed=False,
                )
                signals.append(SFPSignal(
                    bar_index=i, direction="bullish",
                    swing_price=sw, swing_bar=bx,
                    wick_high=h, wick_low=l,
                    oppos_price=opposH, oppos_bar=opposB,
                ))

            if pivL.active and not pivL.confirmed:
                if c > pivL.oppos_prc:
                    pivL.confirmed = True
                    for s in reversed(signals):
                        if s.direction == "bullish" and not s.confirmed:
                            s.confirmed = True
                            s.confirm_bar = i
                            break

            if pivL.active:
                if (i - pivL.swing_bix > max_bars_active) or (c < pivL.swing_prc):
                    pivL.active = False
                    if not pivL.confirmed:
                        signals = [
                            s for s in signals
                            if not (s.direction == "bullish" and s.swing_bar == pivL.swing_bix and not s.confirmed)
                        ]

    return signals
