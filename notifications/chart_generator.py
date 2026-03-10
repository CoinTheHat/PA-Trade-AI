"""
Chart Generator — professional candlestick charts with ICT/SMC levels.

Uses mplfinance to generate dark-themed candlestick charts with:
- FVG zones (semi-transparent blue rectangles)
- OB zones (semi-transparent orange rectangles)
- Support/Resistance lines (green/red)
- Liquidity levels (dashed purple/yellow)
- Entry/SL/TP lines + risk/reward zones when signal exists
- Range High/Low always drawn as fallback
- Current price line always drawn
- Title with pair, strategy, and score

Outputs PNG files for Telegram.
"""

import os
import tempfile
from typing import Optional

import matplotlib
matplotlib.use("Agg")  # non-interactive backend

import matplotlib.pyplot as plt
import matplotlib.patches as mpatches
import mplfinance as mpf
import numpy as np
import pandas as pd

from core.utils import get_logger

logger = get_logger(__name__)

# ── Dark theme (Algola-inspired) ──────────────────────────────────────────

_MC = mpf.make_marketcolors(
    up="#26a69a",       # green candle
    down="#ef5350",     # red candle
    edge="inherit",
    wick="inherit",
    volume="in",
    ohlc="i",
)

DARK_STYLE = mpf.make_mpf_style(
    marketcolors=_MC,
    figcolor="#0d1117",
    facecolor="#0d1117",
    edgecolor="#0d1117",
    gridcolor="#1e2a3a",
    gridstyle="--",
    gridaxis="horizontal",
    y_on_right=True,
    rc={
        "font.size": 12,
        "axes.labelcolor": "#d1d4dc",
        "xtick.color": "#d1d4dc",
        "ytick.color": "#d1d4dc",
        "axes.labelsize": 12,
        "xtick.labelsize": 11,
        "ytick.labelsize": 11,
    },
)

# Colors
CLR_SUPPORT = "#4CAF50"
CLR_RESISTANCE = "#f44336"
CLR_FVG = "#2196F3"
CLR_OB = "#FF9800"
CLR_SELLSIDE_LIQ = "#9C27B0"
CLR_BUYSIDE_LIQ = "#FFEB3B"
CLR_ENTRY = "#ffffff"
CLR_SL = "#f44336"
CLR_TP = "#4CAF50"
CLR_TEXT = "#d1d4dc"
CLR_CURRENT = "#888888"
CLR_RANGE = "#607D8B"
CLR_FTR = "#E91E63"  # Pink — distinct from OB(orange), FVG(blue)
CLR_BREAKER = "#00BCD4"  # Cyan — distinct from OB, FVG, FTR
CLR_SR = "#78909C"  # Blue-grey — S/R channel zones

# Max levels to draw (prevent clutter)
MAX_LEVELS = 4
MAX_RIGHT_LABELS = 12
RIGHT_LABEL_MARGIN_BARS = 26
RIGHT_LABEL_MIN_GAP_FRAC = 0.038  # wider gap prevents label overlap on tight charts


def generate_chart(
    pair: str,
    df_ltf: pd.DataFrame,
    analysis_data: dict,
    signal=None,
    signal_2=None,
    last_n: int = 200,
) -> Optional[str]:
    """Generate a professional candlestick chart with ICT/SMC levels.

    Args:
        pair: Trading pair name (e.g. "BTC/USDT")
        df_ltf: OHLCV DataFrame (typically MTF 1H) with analysis columns
        analysis_data: Dict with extracted supports, resistances, fvgs, obs, etc.
        signal: Optional Signal object (adds entry/SL/TP lines)
        last_n: Number of candles to show

    Returns:
        Path to saved PNG file, or None on error.
    """
    try:
        df = df_ltf.copy()

        # Ensure proper index and take last_n candles
        if len(df) > last_n:
            df = df.iloc[-last_n:]

        # mplfinance needs specific column names
        required = {"open", "high", "low", "close", "volume"}
        if not required.issubset(set(c.lower() for c in df.columns)):
            logger.error("DataFrame missing OHLCV columns")
            return None

        # Rename to capitalized if needed
        col_map = {}
        for c in df.columns:
            if c.lower() in required:
                col_map[c] = c.capitalize() if c.islower() else c
        if col_map:
            df = df.rename(columns=col_map)

        # ── RSI sub-panel (if rsi column exists with valid data) ─────
        rsi_addplots = []
        has_rsi_panel = False
        rsi_aligned = None
        if "rsi" in df_ltf.columns:
            rsi_series = df_ltf["rsi"].iloc[-last_n:] if len(df_ltf) > last_n else df_ltf["rsi"]
            rsi_aligned = rsi_series.reindex(df.index)
            valid_rsi = rsi_aligned.dropna()
            if len(valid_rsi) >= 5:
                n_pts = len(df)
                rsi_addplots.append(mpf.make_addplot(
                    rsi_aligned, panel=2, color="#9C27B0", width=1.2, ylabel="RSI",
                ))
                # Reference lines as constant series (avoids axes indexing issues)
                rsi_addplots.append(mpf.make_addplot(
                    pd.Series([70] * n_pts, index=df.index), panel=2,
                    color="#f44336", linestyle="--", width=0.7,
                ))
                rsi_addplots.append(mpf.make_addplot(
                    pd.Series([50] * n_pts, index=df.index), panel=2,
                    color="#9E9E9E", linestyle="--", width=0.7,
                ))
                rsi_addplots.append(mpf.make_addplot(
                    pd.Series([30] * n_pts, index=df.index), panel=2,
                    color="#4CAF50", linestyle="--", width=0.7,
                ))
                has_rsi_panel = True

        # ── Build the chart ──────────────────────────────────────────
        plot_kwargs = dict(
            type="candle",
            style=DARK_STYLE,
            volume=True,
            returnfig=True,
            tight_layout=True,
            warn_too_much_data=9999,
            scale_width_adjustment=dict(candle=1.2, volume=0.7),
        )
        if has_rsi_panel:
            plot_kwargs["figsize"] = (16, 10)
            plot_kwargs["panel_ratios"] = (4, 1, 1)
            plot_kwargs["addplot"] = rsi_addplots
        else:
            plot_kwargs["figsize"] = (16, 9)

        fig, axes = mpf.plot(df, **plot_kwargs)

        ax = axes[0]  # price axis

        # ── RSI panel ylim fix ────────────────────────────────────────
        if has_rsi_panel:
            # Find the RSI axis: bottom-most axis in the figure
            rsi_ax = min(fig.axes, key=lambda a: a.get_position().y0)
            rsi_ax.set_ylim(0, 100)
            rsi_ax.set_ylabel("RSI", color="#9C27B0", fontsize=8)

        n_bars = len(df)
        price_min = float(df["Low"].min())
        price_max = float(df["High"].max())
        price_range = price_max - price_min
        current_price = analysis_data.get("current_price", float(df["Close"].iloc[-1]))
        chart_tf = analysis_data.get("timeframe", "1H").lower()

        # Track drawn levels to avoid overlap
        drawn_levels = []

        def _level_too_close(level):
            """Check if level is too close to already drawn level."""
            for dl in drawn_levels:
                if price_range > 0 and abs(level - dl) / price_range < 0.015:
                    return True
            return False

        # ── 1. Current price line (ALWAYS) ───────────────────────────
        ax.axhline(
            y=current_price, color=CLR_CURRENT, linestyle="-",
            linewidth=1.0, alpha=0.6, zorder=1,
        )
        ax.text(
            n_bars + 0.5, current_price,
            f" ${current_price:,.{_decimals(current_price)}f}",
            color=CLR_CURRENT, fontsize=11, va="center", fontweight="bold",
        )
        drawn_levels.append(current_price)

        # ── 2. Range High/Low (ALWAYS — last 50 candles) ─────────────
        range_high = analysis_data.get("range_high", price_max)
        range_low = analysis_data.get("range_low", price_min)

        if range_high and range_high > 0 and not _level_too_close(range_high):
            ax.axhline(
                y=range_high, color=CLR_RANGE, linestyle="--",
                linewidth=1.0, alpha=0.6, zorder=1,
            )
            ax.text(
                n_bars + 0.5, range_high,
                f" Range H ${range_high:,.{_decimals(range_high)}f}",
                color=CLR_RANGE, fontsize=10, va="center",
            )
            drawn_levels.append(range_high)

        if range_low and range_low > 0 and not _level_too_close(range_low):
            ax.axhline(
                y=range_low, color=CLR_RANGE, linestyle="--",
                linewidth=1.0, alpha=0.6, zorder=1,
            )
            ax.text(
                n_bars + 0.5, range_low,
                f" Range L ${range_low:,.{_decimals(range_low)}f}",
                color=CLR_RANGE, fontsize=10, va="center",
            )
            drawn_levels.append(range_low)

        # ── 3. OB zones ──────────────────────────────────────────────
        obs = analysis_data.get("obs", [])
        for ob in obs[:MAX_LEVELS]:
            bottom = ob.get("bottom", 0)
            top = ob.get("top", 0)
            if bottom > 0 and top > 0 and _in_view(bottom, top, price_min, price_max):
                x_start = _zone_x_start(ob, n_bars, chart_tf)
                width = n_bars - x_start
                rect = mpatches.FancyBboxPatch(
                    (x_start, bottom), width, top - bottom,
                    boxstyle="square,pad=0", alpha=0.15, color=CLR_OB, zorder=1,
                )
                ax.add_patch(rect)
                # Left edge marker — shows where OB started
                ax.plot(
                    [x_start, x_start], [bottom, top],
                    color=CLR_OB, linewidth=2.5, alpha=0.8, zorder=2,
                )
                mid = (bottom + top) / 2
                _ob_tf = ob.get("tf", "").upper()
                _ob_dir = "Bull" if ob.get("direction", 0) == 1 else "Bear"
                ax.text(
                    n_bars + 0.5, mid,
                    f" OB {_ob_tf} {_ob_dir}",
                    color=CLR_OB, fontsize=10, va="center", alpha=0.9, fontweight="bold",
                )

        # ── 4. FVG zones ────────────────────────────────────────────
        fvgs = analysis_data.get("fvgs", [])
        for fvg in fvgs[:MAX_LEVELS]:
            bottom = fvg.get("bottom", 0)
            top = fvg.get("top", 0)
            if bottom > 0 and top > 0 and _in_view(bottom, top, price_min, price_max):
                x_start = _zone_x_start(fvg, n_bars, chart_tf)
                width = n_bars - x_start
                rect = mpatches.FancyBboxPatch(
                    (x_start, bottom), width, top - bottom,
                    boxstyle="square,pad=0", alpha=0.12, color=CLR_FVG, zorder=1,
                )
                ax.add_patch(rect)
                # Left edge marker
                ax.plot(
                    [x_start, x_start], [bottom, top],
                    color=CLR_FVG, linewidth=2.0, alpha=0.7, zorder=2,
                )
                mid = (bottom + top) / 2
                _fvg_tf = fvg.get("tf", "").upper()
                _fvg_dir = "Bull" if fvg.get("direction", 0) == 1 else "Bear"
                ax.text(
                    n_bars + 0.5, mid,
                    f" FVG {_fvg_tf} {_fvg_dir}",
                    color=CLR_FVG, fontsize=10, va="center", alpha=0.9, fontweight="bold",
                )

        # ── 4b. FTR zones ────────────────────────────────────────────
        ftrs = analysis_data.get("ftrs", [])
        for ftr in ftrs[:MAX_LEVELS]:
            bottom = ftr.get("bottom", 0)
            top = ftr.get("top", 0)
            if bottom > 0 and top > 0 and _in_view(bottom, top, price_min, price_max):
                x_start = _zone_x_start(ftr, n_bars, chart_tf)
                width = n_bars - x_start
                rect = mpatches.FancyBboxPatch(
                    (x_start, bottom), width, top - bottom,
                    boxstyle="square,pad=0", alpha=0.15, color=CLR_FTR, zorder=1,
                )
                ax.add_patch(rect)
                # Left edge marker
                ax.plot(
                    [x_start, x_start], [bottom, top],
                    color=CLR_FTR, linewidth=2.0, alpha=0.7, zorder=2,
                )
                mid = (bottom + top) / 2
                _ftr_tf = ftr.get("tf", "").upper()
                _ftr_dir = "Bull" if ftr.get("direction", 0) == 1 else "Bear"
                ax.text(
                    n_bars + 0.5, mid,
                    f" FTR {_ftr_tf} {_ftr_dir}",
                    color=CLR_FTR, fontsize=10, va="center", alpha=0.9, fontweight="bold",
                )

        # ── 4c. S/R Channel zones ─────────────────────────────────────
        sr_channels_data = analysis_data.get("sr_channels", [])
        for sr in sr_channels_data[:MAX_LEVELS]:
            bottom = sr.get("bottom", 0)
            top = sr.get("top", 0)
            if bottom > 0 and top > 0 and _in_view(bottom, top, price_min, price_max):
                # Full-width zone (S/R channels don't have a specific bar start)
                rect = mpatches.FancyBboxPatch(
                    (0, bottom), n_bars, top - bottom,
                    boxstyle="square,pad=0", alpha=0.08, color=CLR_SR, zorder=1,
                )
                ax.add_patch(rect)
                # Top and bottom lines
                ax.axhline(y=top, color=CLR_SR, linestyle=":", linewidth=0.8, alpha=0.4, zorder=1)
                ax.axhline(y=bottom, color=CLR_SR, linestyle=":", linewidth=0.8, alpha=0.4, zorder=1)
                mid = (bottom + top) / 2
                _sr_tf = sr.get("tf", "").upper()
                _sr_str = sr.get("strength", 0)
                ax.text(
                    n_bars + 0.5, mid,
                    f" S/R {_sr_tf} ({_sr_str})",
                    color=CLR_SR, fontsize=9, va="center", alpha=0.9,
                )

        # ── 5 & 6. Support & Resistance levels ──────────────────────
        # SAFETY NET: re-classify ALL levels by price vs current_price
        # regardless of how they were originally classified.
        # Below current price = Support (green), Above = Resistance (red)
        raw_supports = analysis_data.get("supports", [])
        raw_resistances = analysis_data.get("resistances", [])
        all_sr_levels = raw_supports + raw_resistances

        supports = []
        resistances = []
        for lv in all_sr_levels:
            p = lv.get("price", 0)
            if p > 0:
                if p < current_price:
                    supports.append(lv)
                else:
                    resistances.append(lv)

        logger.debug(
            "Chart S/R re-classify: price=%.2f, %d supports, %d resistances (from %d raw)",
            current_price, len(supports), len(resistances), len(all_sr_levels),
        )

        for s in supports:
            # New SR Channels provide 'top' and 'bottom'
            top = s.get("top", 0)
            bottom = s.get("bottom", 0)
            level = s.get("price", 0)
            score = s.get("score", 0)
            
            if level > 0 and _in_view(level, level, price_min, price_max) and not _level_too_close(level):
                if top > 0 and bottom > 0 and top != bottom:
                    ax.axhspan(bottom, top, alpha=0.1, color=CLR_SUPPORT, zorder=2)
                    ax.axhline(level, color=CLR_SUPPORT, linestyle="--", linewidth=1.0, alpha=0.5, zorder=2)
                else:
                    ax.axhline(level, color=CLR_SUPPORT, linestyle="-", linewidth=1.2, alpha=0.8, zorder=2)
                    
                score_label = f" ({score})" if score > 0 else ""
                ax.text(
                    n_bars + 0.5, level,
                    f" S: ${level:,.{_decimals(level)}f}{score_label}",
                    color=CLR_SUPPORT, fontsize=11, va="center", fontweight="bold",
                )
                drawn_levels.append(level)

        for r in resistances:
            top = r.get("top", 0)
            bottom = r.get("bottom", 0)
            level = r.get("price", 0)
            score = r.get("score", 0)
            
            if level > 0 and _in_view(level, level, price_min, price_max) and not _level_too_close(level):
                if top > 0 and bottom > 0 and top != bottom:
                    ax.axhspan(bottom, top, alpha=0.1, color=CLR_RESISTANCE, zorder=2)
                    ax.axhline(level, color=CLR_RESISTANCE, linestyle="--", linewidth=1.0, alpha=0.5, zorder=2)
                else:
                    ax.axhline(level, color=CLR_RESISTANCE, linestyle="-", linewidth=1.2, alpha=0.8, zorder=2)
                    
                score_label = f" ({score})" if score > 0 else ""
                ax.text(
                    n_bars + 0.5, level,
                    f" R: ${level:,.{_decimals(level)}f}{score_label}",
                    color=CLR_RESISTANCE, fontsize=11, va="center", fontweight="bold",
                )
                drawn_levels.append(level)

        # ── 7. Trend lines (LuxAlgo Trendlines with Breaks) ────
        try:
            if "swing_high" in df_ltf.columns and "swing_low" in df_ltf.columns:
                lux_length = 14
                lux_mult = 1.0
                plot_df = df_ltf.iloc[-last_n:] if len(df_ltf) > last_n else df_ltf
                start_iloc = max(0, len(df_ltf) - last_n)

                # Calculate True Range and ATR (RMA as per PineScript ta.atr)
                # Use numpy to avoid pd.concat attrs crash
                hl = (df_ltf['high'] - df_ltf['low']).values
                hc = (df_ltf['high'] - df_ltf['close'].shift(1)).abs().values
                lc = (df_ltf['low'] - df_ltf['close'].shift(1)).abs().values
                true_range = pd.Series(np.maximum(np.maximum(hl, hc), lc), index=df_ltf.index)
                atr = true_range.ewm(alpha=1/lux_length, adjust=False).mean()

                def _safe_get_loc(idx, index):
                    """get_loc safe for duplicate DatetimeIndex."""
                    loc = index.get_loc(idx)
                    if isinstance(loc, int):
                        return loc
                    if isinstance(loc, slice):
                        return loc.start
                    return int(np.argmax(loc))  # boolean mask

                # Resistance trend line from the LAST swing high
                sh_mask = df_ltf["swing_high"].astype(bool)
                if sh_mask.any():
                    last_sh_idx = df_ltf[sh_mask].index[-1]
                    last_sh_iloc = _safe_get_loc(last_sh_idx, df_ltf.index)
                    ph_price = float(df_ltf['high'].values[last_sh_iloc])

                    # Slope locked at confirmation bar
                    confirm_iloc = min(last_sh_iloc + 5, len(df_ltf) - 1)
                    slope = (float(atr.iloc[confirm_iloc]) / lux_length) * lux_mult

                    x0 = max(last_sh_iloc, start_iloc) - start_iloc
                    y0 = ph_price - slope * (max(last_sh_iloc, start_iloc) - last_sh_iloc)

                    x1 = last_n - 1
                    y1 = ph_price - slope * ((len(df_ltf) - 1) - last_sh_iloc)

                    if 0 <= x0 <= x1:
                        ax.plot([x0, x1], [y0, y1], color=CLR_RESISTANCE, linewidth=1.5, alpha=0.9, linestyle="--")

                # Support trend line from the LAST swing low
                sl_mask = df_ltf["swing_low"].astype(bool)
                if sl_mask.any():
                    last_sl_idx = df_ltf[sl_mask].index[-1]
                    last_sl_iloc = _safe_get_loc(last_sl_idx, df_ltf.index)
                    pl_price = float(df_ltf['low'].values[last_sl_iloc])

                    confirm_iloc = min(last_sl_iloc + 5, len(df_ltf) - 1)
                    slope = (float(atr.iloc[confirm_iloc]) / lux_length) * lux_mult

                    x0 = max(last_sl_iloc, start_iloc) - start_iloc
                    y0 = pl_price + slope * (max(last_sl_iloc, start_iloc) - last_sl_iloc)

                    x1 = last_n - 1
                    y1 = pl_price + slope * ((len(df_ltf) - 1) - last_sl_iloc)

                    if 0 <= x0 <= x1:
                        ax.plot([x0, x1], [y0, y1], color=CLR_SUPPORT, linewidth=1.5, alpha=0.9, linestyle="--")
        except Exception as e:
            logger.error("LuxAlgo trendline error: %s", e)

        # ── 8. Entry / SL / TP lines + risk/reward zones ─────────────
        if signal:
            entry = signal.entry_price
            sl = signal.stop_loss
            tps = signal.take_profit or []

            # Risk zone (Entry ↔ SL) — red semi-transparent
            if entry > 0 and sl > 0:
                zone_bottom = min(entry, sl)
                zone_top = max(entry, sl)
                ax.axhspan(zone_bottom, zone_top, alpha=0.08, color="#f44336", zorder=1)

            # Reward zone (Entry ↔ TP1) — green semi-transparent
            if entry > 0 and tps:
                tp1 = tps[0]
                rw_bottom = min(entry, tp1)
                rw_top = max(entry, tp1)
                ax.axhspan(rw_bottom, rw_top, alpha=0.08, color="#4CAF50", zorder=1)

            # Entry line
            if entry > 0:
                ax.axhline(
                    y=entry, color=CLR_ENTRY, linestyle="--",
                    linewidth=2.0, alpha=0.95, zorder=4,
                )
                ax.text(
                    n_bars + 0.5, entry,
                    f" GİRİŞ ${entry:,.{_decimals(entry)}f}",
                    color=CLR_ENTRY, fontsize=12, va="center", fontweight="bold",
                )

            # SL line
            if sl > 0:
                ax.axhline(
                    y=sl, color=CLR_SL, linestyle="--",
                    linewidth=2.0, alpha=0.95, zorder=4,
                )
                ax.text(
                    n_bars + 0.5, sl,
                    f" STOP ${sl:,.{_decimals(sl)}f}",
                    color=CLR_SL, fontsize=12, va="center", fontweight="bold",
                )

            # TP lines with R:R labels
            risk_dist = abs(entry - sl) if entry > 0 and sl > 0 else 0
            for i, tp in enumerate(tps[:2], 1):
                if tp > 0:
                    rr_val = abs(tp - entry) / risk_dist if risk_dist > 0 else 0
                    ax.axhline(
                        y=tp, color=CLR_TP, linestyle="--",
                        linewidth=1.5, alpha=0.9, zorder=4,
                    )
                    ax.text(
                        n_bars + 0.5, tp,
                        f" TP{i} ${tp:,.{_decimals(tp)}f} ({rr_val:.1f}R)",
                        color=CLR_TP, fontsize=11, va="center", fontweight="bold",
                    )

        # ── 8b. Second signal (Setup 2) — different colors ──────────
        if signal_2:
            CLR_ENTRY_2 = "#00BCD4"   # Cyan
            CLR_SL_2 = "#FF9800"      # Orange
            CLR_TP_2 = "#8BC34A"      # Light green

            e2 = signal_2.entry_price
            sl2 = signal_2.stop_loss
            tps2 = signal_2.take_profit or []

            if e2 > 0:
                ax.axhline(y=e2, color=CLR_ENTRY_2, linestyle="-.", linewidth=1.5, alpha=0.85, zorder=4)
                ax.text(n_bars + 0.5, e2, f" S2 ${e2:,.{_decimals(e2)}f}",
                        color=CLR_ENTRY_2, fontsize=10, va="center")
            if sl2 > 0:
                ax.axhline(y=sl2, color=CLR_SL_2, linestyle="-.", linewidth=1.5, alpha=0.85, zorder=4)
                ax.text(n_bars + 0.5, sl2, f" S2 SL ${sl2:,.{_decimals(sl2)}f}",
                        color=CLR_SL_2, fontsize=10, va="center")
            risk2 = abs(e2 - sl2) if e2 > 0 and sl2 > 0 else 0
            for j, tp in enumerate(tps2[:2], 1):
                if tp > 0:
                    rr2 = abs(tp - e2) / risk2 if risk2 > 0 else 0
                    ax.axhline(y=tp, color=CLR_TP_2, linestyle="-.", linewidth=1.2, alpha=0.8, zorder=4)
                    ax.text(n_bars + 0.5, tp, f" S2 TP{j} ({rr2:.1f}R)",
                            color=CLR_TP_2, fontsize=9, va="center")

        # ── Title bar ────────────────────────────────────────────────
        score = analysis_data.get("score", 0)
        timeframe = analysis_data.get("timeframe", "1H")

        # Trend label for Algola-style title
        _trend_map_title = {1: "YUKARI TREND", -1: "ASAGI TREND", 0: "RANGING"}
        _dom_trend = analysis_data.get("dominant_trend", 0)
        _trend_text = _trend_map_title.get(_dom_trend, "RANGING")

        pair_clean = pair.replace("/", "")
        title_left = f"{pair_clean} {timeframe.lower()} | {_trend_text}"

        title_right = ""
        if score > 0:
            title_right = f"Skor: {score}/100"

        ax.set_title(
            title_left,
            loc="left", fontsize=16, color=CLR_TEXT, fontweight="bold",
            pad=14,
        )
        if title_right:
            ax.set_title(
                title_right,
                loc="right", fontsize=16, color=CLR_TEXT, fontweight="bold",
                pad=14,
            )

        # ── Legend ───────────────────────────────────────────────────
        legend_patches = []
        if obs:
            legend_patches.append(mpatches.Patch(color=CLR_OB, alpha=0.3, label="OB"))
        if fvgs:
            legend_patches.append(mpatches.Patch(color=CLR_FVG, alpha=0.3, label="FVG"))
        if sr_channels_data:
            legend_patches.append(mpatches.Patch(color=CLR_SR, alpha=0.3, label="S/R"))
        if supports:
            legend_patches.append(mpatches.Patch(color=CLR_SUPPORT, alpha=0.7, label="Destek"))
        if resistances:
            legend_patches.append(mpatches.Patch(color=CLR_RESISTANCE, alpha=0.7, label="Direnç"))
        if signal:
            legend_patches.append(mpatches.Patch(color=CLR_ENTRY, alpha=0.7, label="Entry"))
        # Always show range
        legend_patches.append(mpatches.Patch(color=CLR_RANGE, alpha=0.5, label="Range"))

        ax.legend(
            handles=legend_patches, loc="upper left",
            fontsize=11, framealpha=0.3,
            facecolor="#0d1117", edgecolor="#1e2a3a",
            labelcolor=CLR_TEXT,
        )

        # ── Expand y-axis to include signal levels (Entry/SL/TP) ─────
        all_signal_prices = []
        for _s in [signal, signal_2]:
            if _s:
                if _s.entry_price > 0:
                    all_signal_prices.append(_s.entry_price)
                if _s.stop_loss > 0:
                    all_signal_prices.append(_s.stop_loss)
                for tp in (_s.take_profit or [])[:3]:
                    if tp > 0:
                        all_signal_prices.append(tp)

        if all_signal_prices:
            sig_min = min(all_signal_prices)
            sig_max = max(all_signal_prices)
            new_min = min(price_min, sig_min)
            new_max = max(price_max, sig_max)
            padding = (new_max - new_min) * 0.05
            ax.set_ylim(new_min - padding, new_max + padding)

        # ── Expand right margin for labels ───────────────────────────
        x_max = n_bars + RIGHT_LABEL_MARGIN_BARS
        ax.set_xlim(right=x_max)
        _relayout_right_edge_labels(ax, n_bars)

        # ── Save ─────────────────────────────────────────────────────
        safe_pair = pair.replace("/", "").replace(":", "")
        chart_dir = os.path.join(tempfile.gettempdir(), "tradeai_charts")
        os.makedirs(chart_dir, exist_ok=True)
        path = os.path.join(chart_dir, f"{safe_pair}_chart.png")

        fig.savefig(path, dpi=200, bbox_inches="tight", facecolor="#0d1117")
        plt.close(fig)

        logger.info("Chart saved: %s", path)
        return path

    except Exception as e:
        logger.error("Chart generation failed for %s: %s", pair, e, exc_info=True)
        plt.close("all")
        return None


# ── Helper functions ──────────────────────────────────────────────────────

def _normalize_right_label_text(text: str) -> str:
    """Shorten noisy right-edge labels before layout."""
    cleaned = " ".join((text or "").split())
    upper = cleaned.upper()
    if not cleaned:
        return cleaned
    if cleaned.startswith("$"):
        return f"PX {cleaned}"

    tagged_tokens = ("STOP", "TP", "S2", "S:", "R:", "RANGE", "OB", "FVG", "FTR", "S/R")
    if "$" in cleaned and not any(token in upper for token in tagged_tokens):
        return f"ENTRY {cleaned[cleaned.index('$') :]}"
    if upper.startswith("S:"):
        return cleaned.replace("S:", "S", 1)
    if upper.startswith("R:"):
        return cleaned.replace("R:", "R", 1)
    return cleaned


def _right_label_priority(text: str) -> int:
    """Rank labels so trade-critical levels survive when the rail is crowded."""
    label = _normalize_right_label_text(text).upper()
    if label.startswith("ENTRY"):
        return 130
    if label.startswith("STOP"):
        return 129
    if label.startswith("TP"):
        return 128
    if label.startswith("S2 SL"):
        return 117
    if label.startswith("S2 TP"):
        return 116
    if label.startswith("S2"):
        return 118
    if label.startswith("PX"):
        return 90
    if label.startswith("S ") or label.startswith("R "):
        return 78
    if label.startswith("RANGE"):
        return 55
    if label.startswith("FTR"):
        return 32
    if label.startswith("FVG"):
        return 30
    if label.startswith("OB"):
        return 28
    if label.startswith("S/R"):
        return 26
    return 20


def _relayout_right_edge_labels(ax, n_bars: int) -> None:
    """Move right-edge price labels onto a spaced rail with connectors."""
    right_texts = []
    for seq, text_obj in enumerate(list(ax.texts)):
        x_pos, y_pos = text_obj.get_position()
        if not isinstance(x_pos, (int, float)) or not isinstance(y_pos, (int, float)):
            continue
        if x_pos < n_bars:
            continue

        cleaned = _normalize_right_label_text(text_obj.get_text())
        text_obj.set_text(cleaned)
        right_texts.append({
            "text_obj": text_obj,
            "source_y": float(y_pos),
            "color": text_obj.get_color(),
            "priority": _right_label_priority(cleaned),
            "seq": seq,
        })

    if not right_texts:
        return

    y_min, y_max = ax.get_ylim()
    y_span = max(y_max - y_min, 1e-9)
    min_gap = y_span * RIGHT_LABEL_MIN_GAP_FRAC
    lower = y_min + (y_span * 0.02)
    upper = y_max - (y_span * 0.02)

    selected = []
    for item in sorted(right_texts, key=lambda label: (-label["priority"], label["source_y"], label["seq"])):
        if any(
            abs(item["source_y"] - kept["source_y"]) < (min_gap * 0.6)
            and kept["priority"] >= item["priority"]
            for kept in selected
        ):
            item["text_obj"].set_visible(False)
            continue
        selected.append(item)

    if len(selected) > MAX_RIGHT_LABELS:
        for item in selected[MAX_RIGHT_LABELS:]:
            item["text_obj"].set_visible(False)
        selected = selected[:MAX_RIGHT_LABELS]

    selected.sort(key=lambda label: label["source_y"])
    laid_out_y = []
    for item in selected:
        target_y = min(max(item["source_y"], lower), upper)
        if laid_out_y:
            target_y = max(target_y, laid_out_y[-1] + min_gap)
        laid_out_y.append(target_y)

    if laid_out_y:
        if laid_out_y[-1] > upper:
            laid_out_y[-1] = upper
            for idx in range(len(laid_out_y) - 2, -1, -1):
                laid_out_y[idx] = min(laid_out_y[idx], laid_out_y[idx + 1] - min_gap)
        if laid_out_y[0] < lower:
            laid_out_y[0] = lower
            for idx in range(1, len(laid_out_y)):
                laid_out_y[idx] = max(laid_out_y[idx], laid_out_y[idx - 1] + min_gap)

    line_start_x = n_bars - 0.4
    elbow_x = n_bars + 1.4
    text_x = n_bars + 2.2

    for item, label_y in zip(selected, laid_out_y):
        text_obj = item["text_obj"]
        source_y = item["source_y"]
        text_obj.set_visible(True)
        text_obj.set_position((text_x, label_y))
        text_obj.set_ha("left")
        text_obj.set_va("center")
        text_obj.set_clip_on(False)
        text_obj.set_zorder(7)

        # Trade labels (Entry/SL/TP) get opaque background for visibility
        is_trade_label = item["priority"] >= 128
        text_obj.set_bbox({
            "boxstyle": "round,pad=0.22",
            "facecolor": "#0d1117",
            "edgecolor": item["color"],
            "linewidth": 1.2 if is_trade_label else 0.8,
            "alpha": 0.85 if is_trade_label else 0.18,
        })
        ax.plot(
            [line_start_x, elbow_x, text_x - 0.15],
            [source_y, source_y, label_y],
            color=item["color"],
            linewidth=1.2 if is_trade_label else 0.85,
            alpha=0.7 if is_trade_label else 0.35,
            zorder=6,
            clip_on=False,
        )

_TF_MINUTES = {
    "1m": 1, "5m": 5, "15m": 15, "30m": 30,
    "1h": 60, "4h": 240, "1d": 1440, "1w": 10080,
}


def _zone_x_start(zone: dict, chart_df_len: int, chart_tf: str = "1h") -> int:
    """Calculate x-axis start position for a zone rectangle.

    The zone's 'bar_index' is relative to its source DataFrame (bar_count long).
    The chart shows the last `chart_df_len` bars of the chart_tf.
    When zone TF differs from chart TF, we scale by the ratio.

    Returns x position (0-based), clamped to 0 if zone formed before visible range.
    """
    bar_index = zone.get("bar_index")
    bar_count = zone.get("bar_count")
    if bar_index is None or bar_count is None:
        return 0  # fallback: full width
    # How many bars from the END of the source df was this zone formed?
    bars_from_end = bar_count - 1 - bar_index

    # Scale if zone TF differs from chart TF
    zone_tf = zone.get("tf", chart_tf).lower()
    zone_mins = _TF_MINUTES.get(zone_tf, 60)
    chart_mins = _TF_MINUTES.get(chart_tf.lower(), 60)
    if chart_mins > 0 and zone_mins != chart_mins:
        bars_from_end = int(bars_from_end * zone_mins / chart_mins)

    # Convert to chart x position
    x = chart_df_len - 1 - bars_from_end
    return max(0, x)


def _in_view(bottom: float, top: float, price_min: float, price_max: float) -> bool:
    """Check if a level/zone is within the visible price range (with margin)."""
    margin = (price_max - price_min) * 0.15
    return top >= (price_min - margin) and bottom <= (price_max + margin)


def _decimals(price: float) -> int:
    """Auto-detect number of decimal places based on price magnitude."""
    if price >= 10000:
        return 1
    elif price >= 100:
        return 2
    elif price >= 1:
        return 2
    elif price >= 0.01:
        return 4
    else:
        return 6


def extract_analysis_data(
    pair: str,
    df_dict: dict,
    config: dict,
    signal=None,
) -> dict:
    """Extract chart-friendly analysis data from DataFrames.

    Collects supports, resistances, FVGs, OBs, liquidity levels,
    swing levels, and range high/low from analyzed DataFrames.

    ALWAYS provides at least range high/low and swing levels so
    the chart is never empty.

    Returns dict suitable for generate_chart()'s analysis_data parameter.
    """
    from core import fvg_detector, order_block, liquidity, market_structure
    from core.range_detector import get_active_ranges
    from core.level_scorer import score_level

    tf_config = config.get("timeframes", {})
    htf = tf_config.get("htf", "4h")
    mtf = tf_config.get("mtf", "1h")
    ltf = tf_config.get("ltf", "15m")

    ltf_df = df_dict.get(ltf, list(df_dict.values())[-1])
    mtf_df = df_dict.get(mtf, list(df_dict.values())[1] if len(df_dict) > 1 else ltf_df)
    htf_df = df_dict.get(htf, list(df_dict.values())[0])

    current_price = float(mtf_df["close"].iloc[-1])

    # Range high/low from real range detector (touch-point based)
    range_high = 0.0
    range_low = 0.0
    try:
        active_ranges = get_active_ranges(mtf_df)
        if active_ranges:
            best = active_ranges[0]  # highest scored
            range_high = float(best["range_top"])
            range_low = float(best["range_low"])
    except Exception as e:
        logger.debug("Range detection for chart failed: %s", e)

    # Dominant trend for chart title (HTF priority, fallback MTF)
    try:
        _htf_t = int(htf_df["trend"].iloc[-1]) if "trend" in htf_df.columns else 0
        _mtf_t = int(mtf_df["trend"].iloc[-1]) if "trend" in mtf_df.columns else 0
        dominant_trend = _htf_t if _htf_t != 0 else _mtf_t
    except Exception as e:
        logger.debug("Dominant trend detection failed: %s", e)
        dominant_trend = 0

    data = {
        "pair": pair,
        "timeframe": ltf.upper(),
        "dominant_trend": dominant_trend,
        "current_price": current_price,
        "range_high": range_high,
        "range_low": range_low,
        "fvgs": [],
        "obs": [],
        "ftrs": [],
        "breakers": [],
        "sr_channels": [],
        "supports": [],
        "resistances": [],
        "sellside_liq": None,
        "buyside_liq": None,
        "strategy_name": "",
        "direction": "",
        "score": 0,
    }

    # ── Collect FVGs (all TFs — HTF first for chart priority) ─────
    for search_tf, search_df in [(htf, htf_df), (mtf, mtf_df), (ltf, ltf_df)]:
        try:
            fvgs = fvg_detector.get_active_fvgs(search_df, lookback=100)
            for fvg in fvgs[:3]:
                data["fvgs"].append({
                    "bottom": fvg["bottom"],
                    "top": fvg["top"],
                    "direction": fvg["direction"],
                    "tf": search_tf,
                    "bar_index": fvg.get("index"),
                    "bar_count": len(search_df),
                })
        except Exception as e:
            logger.debug("FVG collection failed for %s: %s", search_tf, e)
    data["fvgs"] = data["fvgs"][:MAX_LEVELS]

    # ── Collect OBs (all TFs — HTF first for chart priority) ────
    for search_tf, search_df in [(htf, htf_df), (mtf, mtf_df), (ltf, ltf_df)]:
        try:
            obs = order_block.get_active_obs(search_df, lookback=150)
            for ob in obs[:3]:
                data["obs"].append({
                    "bottom": ob["bottom"],
                    "top": ob["top"],
                    "direction": ob["direction"],
                    "strength": ob.get("strength", 0),
                    "tf": search_tf,
                    "bar_index": ob.get("index"),
                    "bar_count": len(search_df),
                })
        except Exception as e:
            logger.debug("OB collection failed for %s: %s", search_tf, e)
    data["obs"] = data["obs"][:MAX_LEVELS]

    # ── Collect FTRs (all TFs — HTF first for chart priority) ────
    for search_tf, search_df in [(htf, htf_df), (mtf, mtf_df), (ltf, ltf_df)]:
        try:
            from core import ftr_detector
            ftrs = ftr_detector.get_active_ftrs(search_df, lookback=150)
            for ftr in ftrs[:3]:
                data["ftrs"].append({
                    "bottom": ftr["bottom"],
                    "top": ftr["top"],
                    "direction": ftr["direction"],
                    "tf": search_tf,
                    "bar_index": ftr.get("index"),
                    "bar_count": len(search_df),
                })
        except Exception as e:
            logger.debug("FTR collection failed for %s: %s", search_tf, e)
    data["ftrs"] = data["ftrs"][:MAX_LEVELS]

    # ── Collect Breaker Blocks (all TFs) ───────────────────────────
    for search_tf, search_df in [(htf, htf_df), (mtf, mtf_df), (ltf, ltf_df)]:
        try:
            breakers = order_block.get_active_breakers(search_df, lookback=100)
            for br in breakers[:3]:
                data["breakers"].append({
                    "bottom": br["bottom"],
                    "top": br["top"],
                    "direction": br["direction"],
                    "tf": search_tf,
                })
        except Exception as e:
            logger.debug("Breaker collection failed for %s: %s", search_tf, e)
    data["breakers"] = data["breakers"][:MAX_LEVELS]

    # ── Supports & Resistances ────────────────────────────────────

    # From OBs
    for ob in data["obs"]:
        level_entry = {
            "price": ob["bottom"] if ob["direction"] == 1 else ob["top"],
            "label": f"OB ({ob.get('tf', '')})",
        }
        if ob["direction"] == 1:
            data["supports"].append(level_entry)
        else:
            data["resistances"].append(level_entry)

    # From FTRs (act as S/R levels too)
    for ftr in data["ftrs"]:
        mid = (ftr["bottom"] + ftr["top"]) / 2
        level_entry = {
            "price": mid,
            "label": f"FTR ({ftr.get('tf', '')})",
        }
        if ftr["direction"] == 1:
            data["supports"].append(level_entry)
        else:
            data["resistances"].append(level_entry)

    # From Breaker Blocks (act as S/R — bullish breaker=support, bearish=resistance)
    for br in data["breakers"]:
        mid = (br["bottom"] + br["top"]) / 2
        level_entry = {
            "price": mid,
            "label": f"Breaker ({br.get('tf', '')})",
        }
        if br["direction"] == 1:
            data["supports"].append(level_entry)
        else:
            data["resistances"].append(level_entry)

    # From FVGs
    for fvg in data["fvgs"]:
        mid = (fvg["bottom"] + fvg["top"]) / 2
        level_entry = {
            "price": mid,
            "label": f"FVG ({fvg.get('tf', '')})",
        }
        if fvg["direction"] == 1:
            data["supports"].append(level_entry)
        else:
            data["resistances"].append(level_entry)

    # From swing highs/lows (ALWAYS try — these are the fallback)
    for search_tf, search_df in [(mtf, mtf_df), (ltf, ltf_df)]:
        try:
            swing_data = market_structure.get_swing_levels(search_df, lookback=50)
            swing_highs = swing_data.get("swing_highs", [])
            swing_lows = swing_data.get("swing_lows", [])

            for sh in swing_highs[:3]:
                # get_swing_levels returns (index, price) tuples
                if isinstance(sh, (list, tuple)):
                    level = float(sh[1])
                elif isinstance(sh, dict):
                    level = float(sh.get("level", 0))
                else:
                    level = float(sh)
                if level > 0:
                    data["resistances"].append({
                        "price": level,
                        "label": f"Swing High ({search_tf})",
                    })

            for sl_level in swing_lows[:3]:
                if isinstance(sl_level, (list, tuple)):
                    level = float(sl_level[1])
                elif isinstance(sl_level, dict):
                    level = float(sl_level.get("level", 0))
                else:
                    level = float(sl_level)
                if level > 0:
                    data["supports"].append({
                        "price": level,
                        "label": f"Swing Low ({search_tf})",
                    })
        except Exception as e:
            logger.debug("Swing level collection failed for %s: %s", search_tf, e)
        # Keep trying both TFs — don't break, collect from both

    # ── S/R Channels (LonesomeTheBlue pivot clustering) ──────────
    try:
        from core.sr_channels import get_sr_channels
        for sr_tf, sr_df in [(htf, htf_df), (mtf, mtf_df)]:
            channels = get_sr_channels(sr_df, prd=10, channel_w_pct=5.0, loopback=290, min_strength=1, max_channels=3)
            for ch in channels:
                sr_entry = {
                    "price": ch["center"],
                    "bottom": ch["bottom"],
                    "top": ch["top"],
                    "strength": int(ch["strength"]),
                    "tf": sr_tf,
                }
                data["sr_channels"].append(sr_entry)
                # Also add to S/R lines for scoring
                level_entry = {
                    "price": ch["center"],
                    "bottom": ch["bottom"],
                    "top": ch["top"],
                    "score": int(ch["strength"]),
                    "label": f"SR Channel ({sr_tf})",
                }
                if ch["center"] < current_price:
                    data["supports"].append(level_entry)
                else:
                    data["resistances"].append(level_entry)
        data["sr_channels"] = data["sr_channels"][:MAX_LEVELS]
    except Exception as e:
        logger.debug("SR channel collection failed: %s", e)

    # Re-classify by PRICE relative to current price (not smc direction)
    # Fiyatın altı = Destek, Fiyatın üstü = Direnç
    all_levels = data["supports"] + data["resistances"]
    pre_s = len(data["supports"])
    pre_r = len(data["resistances"])
    data["supports"] = []
    data["resistances"] = []
    for lv in all_levels:
        if lv["price"] < current_price:
            data["supports"].append(lv)
        else:
            data["resistances"].append(lv)

    logger.info(
        "extract_analysis_data re-classify: price=%.2f | before: %d S, %d R | after: %d S, %d R | levels: %s",
        current_price, pre_s, pre_r,
        len(data["supports"]), len(data["resistances"]),
        [(lv["price"], "S" if lv["price"] < current_price else "R") for lv in all_levels],
    )

    # Score each level (Algola-style 0-500 scoring)
    for lv in data["supports"] + data["resistances"]:
        source = lv.get("label", "swing").lower()
        if "ob" in source and "4h" in source:
            src_type = "htf_ob"
        elif "ob" in source and "1h" in source:
            src_type = "mtf_ob"
        elif "ob" in source:
            src_type = "ob"
        elif "fvg" in source:
            src_type = "fvg"
        else:
            src_type = "swing"
        # Use the most relevant df for scoring
        if "4h" in source:
            score_df = htf_df
            tf_key = htf
        elif "1h" in source:
            score_df = mtf_df
            tf_key = mtf
        else:
            score_df = ltf_df
            tf_key = ltf
        lv["score"] = score_level(score_df, lv["price"], src_type, tf_key)

    # Sort by score (highest first) and deduplicate
    data["supports"] = _dedupe_levels(
        sorted(data["supports"], key=lambda x: x.get("score", 0), reverse=True)
    )[:3]
    data["resistances"] = _dedupe_levels(
        sorted(data["resistances"], key=lambda x: x.get("score", 0), reverse=True)
    )[:3]

    # ── Liquidity levels ──────────────────────────────────────────
    try:
        if "liquidity_level" in mtf_df.columns and "liquidity_pool" in mtf_df.columns:
            liq_mask = mtf_df["liquidity_pool"] != 0
            if liq_mask.any():
                liq_rows = mtf_df.loc[liq_mask]
                sell_rows = liq_rows[liq_rows["liquidity_pool"] == -1]
                buy_rows = liq_rows[liq_rows["liquidity_pool"] == 1]
                if len(sell_rows) > 0:
                    data["sellside_liq"] = float(sell_rows["liquidity_level"].iloc[-1])
                if len(buy_rows) > 0:
                    data["buyside_liq"] = float(buy_rows["liquidity_level"].iloc[-1])
    except Exception as e:
        logger.debug("Liquidity level collection failed: %s", e)

    # ── Signal data ───────────────────────────────────────────────
    if signal:
        data["strategy_name"] = getattr(signal, "strategy_name", "")
        data["direction"] = getattr(signal, "direction", "")
        data["score"] = getattr(signal, "confidence_score", 0)

    return data


def _dedupe_levels(levels: list[dict], min_gap_pct: float = 0.3) -> list[dict]:
    """Remove levels too close to each other (within min_gap_pct %)."""
    if not levels:
        return []

    result = [levels[0]]
    for lv in levels[1:]:
        too_close = False
        for existing in result:
            if existing["price"] > 0:
                gap_pct = abs(lv["price"] - existing["price"]) / existing["price"] * 100
                if gap_pct < min_gap_pct:
                    too_close = True
                    break
        if not too_close:
            result.append(lv)

    return result
