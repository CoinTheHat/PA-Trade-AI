"""
Entry Optimizer — selects the best entry method from 4 ICT techniques.

Priority order (waterfall):
  1. FVG_POI_ANCHORED  — FVG + POI overlap zone edge
  2. FVG_RETRACE        — FVG midpoint (Consequent Encroachment)
  3. DISPLACEMENT_OB    — displacement candle open
  4. POI_EDGE           — zone proximal edge (current default)

The optimizer picks the method that gives the deepest (best R:R) entry
while remaining within valid zone boundaries.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import numpy as np
import pandas as pd

from core.utils import get_logger

logger = get_logger(__name__)


@dataclass
class OptimizedEntry:
    """Result of entry optimization."""
    entry_price: float
    entry_method: str       # "FVG_POI_ANCHORED" | "FVG_RETRACE" | "DISPLACEMENT_OB" | "POI_EDGE"
    method_detail: str      # human-readable detail
    improvement_pct: float  # % improvement over POI_EDGE (0.0 = same)


def optimize_entry(
    direction: str,
    primary_zone,           # Zone dataclass
    zones: list,            # all collected zones
    df_dict: dict[str, pd.DataFrame],
    atr: float,
    current_price: float,
) -> OptimizedEntry:
    """Evaluate all 4 entry methods and return the best one.

    "Best" = deepest valid entry into the zone (best R:R).
    For longs:  lower entry is better  (buy cheaper)
    For shorts: higher entry is better (sell dearer)

    Falls back to POI_EDGE if no better method is available.
    """
    is_long = direction == "long"
    dir_int = 1 if is_long else -1

    # Baseline: POI_EDGE (current default)
    poi_edge = _poi_edge(direction, primary_zone)

    # Try methods in priority order — pick the one with deepest valid entry
    best = OptimizedEntry(
        entry_price=poi_edge,
        entry_method="POI_EDGE",
        method_detail=f"zone {'top' if is_long else 'bottom'}",
        improvement_pct=0.0,
    )

    candidates = []

    # Method 1: FVG + POI overlap
    result = _try_fvg_poi_anchored(direction, primary_zone, zones, atr)
    if result is not None:
        candidates.append(result)

    # Method 2: FVG retrace (CE midpoint)
    result = _try_fvg_retrace(direction, primary_zone, zones, atr)
    if result is not None:
        candidates.append(result)

    # Method 3: Displacement OB (candle open)
    result = _try_displacement_ob(direction, primary_zone, df_dict, atr)
    if result is not None:
        candidates.append(result)

    # Select best candidate (deepest entry)
    for cand in candidates:
        if _is_better_entry(cand.entry_price, best.entry_price, direction):
            # Validate: entry must be within zone boundaries (with tolerance)
            tol = atr * 0.1
            if not _entry_in_zone(cand.entry_price, primary_zone, tol):
                continue
            # Validate: entry must be reachable from current price
            if not _entry_reachable(cand.entry_price, current_price, direction):
                continue
            best = cand

    # Calculate improvement %
    if poi_edge != 0:
        best.improvement_pct = round(
            abs(best.entry_price - poi_edge) / poi_edge * 100, 3
        )

    if best.entry_method != "POI_EDGE":
        logger.debug(
            "Entry optimized: %s → %s (%.2f → %.2f, +%.3f%%)",
            "POI_EDGE", best.entry_method,
            poi_edge, best.entry_price, best.improvement_pct,
        )

    return best


# ── Method 1: FVG + POI Anchored ─────────────────────────────────────


def _try_fvg_poi_anchored(
    direction: str, zone, zones: list, atr: float,
) -> Optional[OptimizedEntry]:
    """Find FVG that overlaps the POI zone; entry at overlap edge."""
    is_long = direction == "long"
    dir_int = 1 if is_long else -1

    overlapping_fvgs = [
        z for z in zones
        if z.zone_type == "fvg"
        and z.direction == dir_int
        and _zones_overlap(zone, z)
        and abs(z.age - zone.age) <= 8  # same impulse move
    ]

    if not overlapping_fvgs:
        return None

    best_entry = None
    best_fvg = None

    for fvg in overlapping_fvgs:
        # Calculate overlap region
        overlap_bottom = max(zone.bottom, fvg.bottom)
        overlap_top = min(zone.top, fvg.top)

        if overlap_top <= overlap_bottom:
            continue

        # Overlap must be meaningful (≥20% of the smaller zone)
        zone_range = zone.top - zone.bottom
        fvg_range = fvg.top - fvg.bottom
        overlap_range = overlap_top - overlap_bottom
        min_range = min(zone_range, fvg_range)
        if min_range > 0 and (overlap_range / min_range) < 0.2:
            continue

        # Entry at the proximal edge of the overlap
        if is_long:
            entry = overlap_top  # price approaches from above for longs
        else:
            entry = overlap_bottom  # price approaches from below for shorts

        if best_entry is None or _is_better_entry(entry, best_entry, direction):
            best_entry = entry
            best_fvg = fvg

    if best_entry is None:
        return None

    return OptimizedEntry(
        entry_price=best_entry,
        entry_method="FVG_POI_ANCHORED",
        method_detail=f"FVG+{zone.zone_type.upper()} overlap ({best_fvg.timeframe})",
        improvement_pct=0.0,
    )


# ── Method 2: FVG Retrace (CE) ───────────────────────────────────────


def _try_fvg_retrace(
    direction: str, zone, zones: list, atr: float,
) -> Optional[OptimizedEntry]:
    """Find nearby FVG and enter at its midpoint (Consequent Encroachment)."""
    is_long = direction == "long"
    dir_int = 1 if is_long else -1

    # Find FVGs near the POI (within 1.5 ATR proximity, same direction)
    nearby_fvgs = []
    for z in zones:
        if z.zone_type != "fvg" or z.direction != dir_int:
            continue
        # Check proximity (overlap or within 1.5 ATR)
        gap = 0.0
        if zone.bottom > z.top:
            gap = zone.bottom - z.top
        elif z.bottom > zone.top:
            gap = z.bottom - zone.top
        if gap <= atr * 1.5:
            nearby_fvgs.append(z)

    if not nearby_fvgs:
        return None

    poi_edge = _poi_edge(direction, zone)
    best_entry = None
    best_fvg = None

    for fvg in nearby_fvgs:
        ce = fvg.midpoint  # Consequent Encroachment (50% of FVG)

        # CE must be a better entry than POI_EDGE
        if not _is_better_entry(ce, poi_edge, direction):
            continue
        # CE must be within the primary zone (with tolerance)
        if not _entry_in_zone(ce, zone, atr * 0.3):
            continue

        if best_entry is None or _is_better_entry(ce, best_entry, direction):
            best_entry = ce
            best_fvg = fvg

    if best_entry is None:
        return None

    return OptimizedEntry(
        entry_price=best_entry,
        entry_method="FVG_RETRACE",
        method_detail=f"FVG CE @ {best_entry:.2f} ({best_fvg.timeframe})",
        improvement_pct=0.0,
    )


# ── Method 3: Displacement OB ────────────────────────────────────────


def _try_displacement_ob(
    direction: str, zone, df_dict: dict, atr: float,
) -> Optional[OptimizedEntry]:
    """Enter at the open of the displacement candle that formed the zone."""
    is_long = direction == "long"
    dir_int = 1 if is_long else -1

    # Get the DataFrame for the zone's timeframe
    df = df_dict.get(zone.timeframe)
    if df is None or len(df) < 20:
        return None

    # Find displacement candle near the zone
    disp = _find_displacement_candle(df, dir_int, lookback=10, atr_mult=1.5)
    if disp is None:
        return None

    entry = disp["open"]

    # Displacement candle open must be within the zone
    if not _entry_in_zone(entry, zone, atr * 0.3):
        return None

    # Must be a better entry than POI_EDGE
    poi_edge = _poi_edge(direction, zone)
    if not _is_better_entry(entry, poi_edge, direction):
        return None

    return OptimizedEntry(
        entry_price=entry,
        entry_method="DISPLACEMENT_OB",
        method_detail=f"disp candle open @ {entry:.2f} ({zone.timeframe})",
        improvement_pct=0.0,
    )


# ── Method 4: POI Edge (default) ─────────────────────────────────────


def _poi_edge(direction: str, zone) -> float:
    """Return the proximal edge of the POI zone."""
    if direction == "long":
        return zone.top
    else:
        return zone.bottom


# ── Helper functions ──────────────────────────────────────────────────


def _find_displacement_candle(
    df: pd.DataFrame,
    direction: int,
    lookback: int = 10,
    atr_mult: float = 1.5,
) -> Optional[dict]:
    """Find the most recent displacement candle.

    A displacement candle has body >= atr_mult × ATR in the expected direction.
    Returns the one with the largest body (strongest displacement).
    """
    if df is None or len(df) < lookback + 14:
        return None

    high = df["high"].values
    low = df["low"].values
    close = df["close"].values
    open_vals = df["open"].values
    prev_close = np.roll(close, 1)
    prev_close[0] = close[0]
    tr = np.maximum(high - low, np.maximum(
        np.abs(high - prev_close), np.abs(low - prev_close)
    ))
    atr_vals = pd.Series(tr).rolling(14).mean().values
    n = len(df)

    best = None
    best_body = 0.0

    for i in range(lookback):
        idx = n - lookback + i
        if idx < 14 or idx >= n:
            continue

        o = float(open_vals[idx])
        c = float(close[idx])
        h = float(high[idx])
        l = float(low[idx])
        body = abs(c - o)
        candle_range = h - l
        atr_val = float(atr_vals[idx]) if idx < len(atr_vals) else 0

        if atr_val <= 0 or candle_range <= 0:
            continue

        body_ratio = body / candle_range

        # Displacement criteria: large body + small wicks
        if body < atr_val * atr_mult:
            continue
        if body_ratio < 0.7:
            continue

        # Direction check
        if direction == 1 and c <= o:
            continue
        if direction == -1 and c >= o:
            continue

        # Pick the largest displacement candle
        if body > best_body:
            best_body = body
            best = {
                "index": idx,
                "open": o,
                "close": c,
                "high": h,
                "low": l,
                "body": body,
                "body_ratio": body_ratio,
            }

    return best


def _zones_overlap(a, b) -> bool:
    """Check if two zones overlap in price."""
    return a.bottom <= b.top and a.top >= b.bottom


def _is_better_entry(new_entry: float, old_entry: float, direction: str) -> bool:
    """Check if new_entry is deeper into the zone (better R:R).

    For longs:  lower entry is better (buy cheaper)
    For shorts: higher entry is better (sell dearer)
    """
    if direction == "long":
        return new_entry < old_entry
    else:
        return new_entry > old_entry


def _entry_in_zone(entry: float, zone, tolerance: float = 0.0) -> bool:
    """Check if entry is within zone boundaries (with tolerance)."""
    return (zone.bottom - tolerance) <= entry <= (zone.top + tolerance)


def _entry_reachable(entry: float, current_price: float, direction: str) -> bool:
    """Check if price can reach the entry (limit order logic).

    For longs:  entry must be at or below current price
    For shorts: entry must be at or above current price
    """
    if direction == "long":
        return entry <= current_price * 1.001  # small tolerance
    else:
        return entry >= current_price * 0.999
