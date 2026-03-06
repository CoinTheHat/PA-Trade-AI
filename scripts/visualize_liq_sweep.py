"""
Liq Sweep Reversal konsept gorsellestime — Likidite taramasi + reversal tespiti.

Kullanim: python scripts/visualize_liq_sweep.py [--pair BTC/USDT] [--ltf 15m]
"""

import argparse
import os
import sys
import tempfile

# Project root
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.patches as mpatches
import mplfinance as mpf
import numpy as np
import pandas as pd
import ccxt as ccxt_sync

from core.signal_engine import run_core_analysis
from core.pa_engine import PAEngine
from core import liquidity, market_structure
from notifications.chart_generator import (
    DARK_STYLE, CLR_OB, CLR_FVG, CLR_ENTRY, CLR_SL, CLR_TP, CLR_TEXT, CLR_CURRENT, CLR_RANGE,
    _decimals, _in_view, _zone_x_start, _TF_MINUTES,
)

# Liq Sweep specific colors
CLR_SWEEP = "#FF1744"        # Red — sweep marker
CLR_LIQ_POOL = "#9C27B0"    # Purple — liquidity pools
CLR_BUYSIDE = "#FFEB3B"     # Yellow — buyside liquidity
CLR_SELLSIDE = "#9C27B0"    # Purple — sellside liquidity
CLR_CONFIRM = "#00E676"     # Green — confirmation candle

# OHLCV limits per timeframe
OHLCV_LIMITS = {"1m": 500, "5m": 500, "15m": 672, "30m": 300, "1h": 300, "4h": 200, "1d": 150, "1w": 100}


def fetch_ohlcv_sync(exchange, symbol: str, timeframe: str, limit: int = 0) -> pd.DataFrame:
    """Fetch OHLCV using sync ccxt (avoids async DNS issues)."""
    if limit <= 0:
        limit = OHLCV_LIMITS.get(timeframe, 300)
    resolved = symbol
    if symbol in exchange.markets:
        resolved = symbol
    elif symbol.replace("/", "") + "T" in exchange.markets:
        resolved = symbol.replace("/", "") + "T"
    elif f"{symbol}:USDT" in exchange.markets:
        resolved = f"{symbol}:USDT"
    ohlcv = exchange.fetch_ohlcv(resolved, timeframe, limit=limit)
    df = pd.DataFrame(ohlcv, columns=["timestamp", "open", "high", "low", "close", "volume"])
    df["timestamp"] = pd.to_datetime(df["timestamp"], unit="ms", utc=True)
    df.set_index("timestamp", inplace=True)
    return df


def main(pair: str, htf: str, mtf: str, ltf: str):
    print(f"\n{'='*60}")
    print(f"  Liq Sweep Reversal Visualizer — {pair}")
    print(f"  HTF={htf}  MTF={mtf}  LTF={ltf}")
    print(f"{'='*60}\n")

    # ── 1. Exchange baglantisi ─────────────────────────────────
    exchange = ccxt_sync.bitget({
        "enableRateLimit": True,
        "options": {"defaultType": "swap"},
    })
    exchange.load_markets()
    print(f"[OK] Exchange baglandi ({len(exchange.markets)} market)\n")

    # ── 2. OHLCV cek ──────────────────────────────────────────
    df_dict = {}
    swing_lengths = {"4h": 5, "1h": 3, "15m": 2, "1d": 7, "1w": 10, "5m": 2}
    for tf in [htf, mtf, ltf]:
        df = fetch_ohlcv_sync(exchange, pair, tf)
        print(f"  [{tf}] {len(df)} bar cekildi")
        df_dict[tf] = df

    # ── 3. Core analysis ───────────────────────────────────────
    print("\n[ANALIZ] Core analysis calistiriliyor...")
    for tf, df in df_dict.items():
        sl = swing_lengths.get(tf, 5)
        run_core_analysis(df, sl)
    print("[OK] Core analysis tamamlandi\n")

    # ── 4. Liq sweep & pool toplama ────────────────────────────
    ltf_df = df_dict[ltf]
    mtf_df = df_dict[mtf]
    htf_df = df_dict[htf]
    current_price = float(ltf_df["close"].iloc[-1])

    # Sweep tespiti
    sweeps = []
    for tf, df in df_dict.items():
        if "sweep" in df.columns:
            for i in range(len(df)):
                s = int(df["sweep"].iloc[i])
                if s != 0:
                    sweep_price = float(df["sweep_price"].iloc[i]) if "sweep_price" in df.columns else 0
                    sweeps.append({
                        "tf": tf,
                        "index": i,
                        "bar_count": len(df),
                        "direction": s,  # -1=sweep lows, 1=sweep highs
                        "price": sweep_price,
                        "bars_ago": len(df) - 1 - i,
                    })

    # Son sweep'leri goster (genis aralik — chart MTF 1h, 200 bar)
    recent_sweeps = [s for s in sweeps if s["bars_ago"] <= 200]
    recent_sweeps.sort(key=lambda x: x["bars_ago"])

    print(f"  Toplam sweep: {len(sweeps)}")
    print(f"  Son 50 barda sweep: {len(recent_sweeps)}")
    for s in recent_sweeps[:10]:
        direction = "SELL-SIDE (low sweep)" if s["direction"] == -1 else "BUY-SIDE (high sweep)"
        print(f"    [{s['tf']}] {direction} @ {s['price']:.2f} ({s['bars_ago']} bar once)")

    # Liquidity pool'lar — both swept and unswept (swept shown dimmer)
    liq_pools = []
    for tf, df in df_dict.items():
        if "liquidity_level" in df.columns and "liquidity_pool" in df.columns:
            has_swept = "liquidity_swept" in df.columns
            for i in range(len(df)):
                pool = int(df["liquidity_pool"].iloc[i]) if not pd.isna(df["liquidity_pool"].iloc[i]) else 0
                if pool != 0:
                    swept = has_swept and bool(df["liquidity_swept"].iloc[i])
                    level = float(df["liquidity_level"].iloc[i])
                    liq_pools.append({
                        "tf": tf,
                        "index": i,
                        "bar_count": len(df),
                        "direction": pool,
                        "level": level,
                        "swept": swept,
                    })

    print(f"\n  Liquidity pool sayisi: {len(liq_pools)}")

    # Equal highs/lows (with bar position for chart drawing)
    eq_levels = []
    for tf, df in df_dict.items():
        if "equal_high" in df.columns:
            for i in range(len(df)):
                eh = df["equal_high"].iloc[i] if not pd.isna(df["equal_high"].iloc[i]) else 0
                if eh != 0:
                    eq_levels.append({"tf": tf, "type": "equal_high", "level": float(df["high"].iloc[i]),
                                      "index": i, "bar_count": len(df)})
        if "equal_low" in df.columns:
            for i in range(len(df)):
                el = df["equal_low"].iloc[i] if not pd.isna(df["equal_low"].iloc[i]) else 0
                if el != 0:
                    eq_levels.append({"tf": tf, "type": "equal_low", "level": float(df["low"].iloc[i]),
                                      "index": i, "bar_count": len(df)})

    print(f"  Equal H/L sayisi: {len(eq_levels)}")

    # ── 5. PA Engine scan ──────────────────────────────────────
    print("\n[PA ENGINE] Scan calistiriliyor...")
    config = {
        "decision_mode": "pa_engine",
        "active_concepts": ["sweep_fvg"],
        "timeframes": {"htf": htf, "mtf": mtf, "ltf": ltf},
        "current_pair": pair,
        "market_type": "crypto",
    }
    risk_config = {"min_rr": 2.0, "min_risk_reward": 2.0}
    pa = PAEngine(config, risk_config)
    pa_result = pa.scan(df_dict, pair, "crypto")

    # Find liq_sweep_reversal matches specifically
    sweep_matches = [m for m in pa_result.matches if m.concept_name == "liq_sweep_reversal"]

    if sweep_matches:
        for m in sweep_matches:
            print(f"\n  [MATCH] {m.concept_name} — {m.direction}")
            print(f"    Entry: {m.entry_price:.2f}")
            print(f"    SL:    {m.stop_loss:.2f}")
            print(f"    TP:    {[f'{tp:.2f}' for tp in m.take_profit]}")
            print(f"    R:R:   {m.risk_reward:.2f}")
            print(f"    Score: {m.base_score}")
            print(f"    Reason: {m.trigger_reason}")
    else:
        print("\n  [NO MATCH] Liq Sweep Reversal setup bulunamadi")
        if pa_result.best_match:
            print(f"  Best match: {pa_result.best_match.concept_name} ({pa_result.best_match.direction})")

    # ── 6. Chart olustur ───────────────────────────────────────
    print("\n[CHART] Olusturuluyor...")

    chart_df = mtf_df.copy()
    last_n = 200
    if len(chart_df) > last_n:
        chart_df = chart_df.iloc[-last_n:]

    col_map = {c: c.capitalize() for c in chart_df.columns if c in ("open", "high", "low", "close", "volume")}
    chart_df = chart_df.rename(columns=col_map)

    fig, axes = mpf.plot(
        chart_df,
        type="candle",
        style=DARK_STYLE,
        volume=True,
        returnfig=True,
        tight_layout=True,
        warn_too_much_data=9999,
        figsize=(18, 11),
        scale_width_adjustment=dict(candle=1.2, volume=0.7),
    )
    ax = axes[0]
    n_bars = len(chart_df)
    price_min = float(chart_df["Low"].min())
    price_max = float(chart_df["High"].max())

    # ── Current price ──────────────────────────────────────────
    ax.axhline(current_price, color=CLR_CURRENT, linestyle="-", linewidth=1.0, alpha=0.6)
    ax.text(n_bars + 0.5, current_price,
            f" ${current_price:,.{_decimals(current_price)}f}",
            color=CLR_CURRENT, fontsize=11, va="center", fontweight="bold")

    chart_tf = mtf  # chart uses MTF

    # ── Sweep markers (from formation bar to right edge) ───────
    sweep_count = 0
    for s in recent_sweeps:
        if s["price"] <= 0:
            continue
        if not _in_view(s["price"], s["price"], price_min, price_max):
            continue

        # Calculate x position on chart (scale to MTF)
        zone_mins = _TF_MINUTES.get(s["tf"], 60)
        chart_mins = _TF_MINUTES.get(chart_tf, 60)
        bars_from_end = s["bars_ago"]
        if chart_mins > 0 and zone_mins != chart_mins:
            bars_from_end = int(bars_from_end * zone_mins / chart_mins)
        x_pos = n_bars - 1 - bars_from_end
        if x_pos < 0:
            continue

        color = CLR_SELLSIDE if s["direction"] == -1 else CLR_BUYSIDE
        marker = "v" if s["direction"] == 1 else "^"  # v=sweep highs, ^=sweep lows
        label_text = "SWEEP LOW" if s["direction"] == -1 else "SWEEP HIGH"

        # Marker at sweep bar
        ax.plot(x_pos, s["price"], marker=marker, color=CLR_SWEEP, markersize=12, zorder=6)
        # Line from sweep bar to right edge
        ax.plot([x_pos, n_bars], [s["price"], s["price"]],
                color=color, linestyle=":", linewidth=0.8, alpha=0.5, zorder=2)

        # Label
        ax.text(x_pos + 1, s["price"],
                f" {label_text} {s['tf']}",
                color=CLR_SWEEP, fontsize=8, va="center", fontweight="bold")
        sweep_count += 1

    # ── Liquidity levels (from formation bar to right edge) ────
    liq_count = 0
    seen_levels = set()
    for pool in liq_pools[-15:]:
        level = round(pool["level"], 1)
        if level in seen_levels:
            continue
        seen_levels.add(level)
        if not _in_view(level, level, price_min, price_max):
            continue

        # Calculate x position
        pool_bars_from_end = pool["bar_count"] - 1 - pool["index"]
        pool_zone_mins = _TF_MINUTES.get(pool["tf"], 60)
        pool_chart_mins = _TF_MINUTES.get(chart_tf, 60)
        if pool_chart_mins > 0 and pool_zone_mins != pool_chart_mins:
            pool_bars_from_end = int(pool_bars_from_end * pool_zone_mins / pool_chart_mins)
        x_start = max(0, n_bars - 1 - pool_bars_from_end)

        is_swept = pool.get("swept", False)
        color = CLR_BUYSIDE if pool["direction"] == 1 else CLR_SELLSIDE
        alpha = 0.2 if is_swept else 0.6
        lw = 0.7 if is_swept else 1.2
        style_label = "buyside" if pool["direction"] == 1 else "sellside"
        swept_tag = " [SWEPT]" if is_swept else " $$$"

        ax.plot([x_start, n_bars], [level, level],
                color=color, linestyle="--", linewidth=lw, alpha=alpha, zorder=2)
        if not is_swept:
            ax.text(n_bars + 0.5, level,
                    f" {style_label}{swept_tag} {pool['tf']}",
                    color=color, fontsize=9, va="center", alpha=0.8)
        liq_count += 1

    # ── Equal Highs/Lows (from formation bar to right edge) ────
    eq_count = 0
    for eq in eq_levels[-6:]:
        level = eq["level"]
        if not _in_view(level, level, price_min, price_max):
            continue
        eq_x = 0
        if "index" in eq and "bar_count" in eq:
            eq_bars_from_end = eq["bar_count"] - 1 - eq["index"]
            eq_zone_mins = _TF_MINUTES.get(eq.get("tf", chart_tf), 60)
            eq_chart_mins = _TF_MINUTES.get(chart_tf, 60)
            if eq_chart_mins > 0 and eq_zone_mins != eq_chart_mins:
                eq_bars_from_end = int(eq_bars_from_end * eq_zone_mins / eq_chart_mins)
            eq_x = max(0, n_bars - 1 - eq_bars_from_end)

        color = CLR_BUYSIDE if eq["type"] == "equal_high" else CLR_SELLSIDE
        label = "EQH" if eq["type"] == "equal_high" else "EQL"
        ax.plot([eq_x, n_bars], [level, level],
                color=color, linestyle="-.", linewidth=1.2, alpha=0.6, zorder=2)
        ax.text(n_bars + 0.5, level,
                f" {label} {eq['tf']}",
                color=color, fontsize=9, va="center", fontweight="bold", alpha=0.8)
        eq_count += 1

    # ── PA Engine match — Entry / SL / TP ──────────────────────
    best_sweep = sweep_matches[0] if sweep_matches else None
    if best_sweep is None and pa_result.best_match:
        best_sweep = pa_result.best_match  # show best match even if not sweep

    if best_sweep:
        m = best_sweep
        entry = m.entry_price
        sl = m.stop_loss
        tps = m.take_profit

        ax.axhline(entry, color=CLR_ENTRY, linestyle="-", linewidth=1.5, alpha=0.9, zorder=5)
        ax.text(n_bars + 0.5, entry,
                f" ENTRY ${entry:,.{_decimals(entry)}f}",
                color=CLR_ENTRY, fontsize=11, va="center", fontweight="bold")

        ax.axhline(sl, color=CLR_SL, linestyle="-", linewidth=1.5, alpha=0.9, zorder=5)
        ax.text(n_bars + 0.5, sl,
                f" SL ${sl:,.{_decimals(sl)}f}",
                color=CLR_SL, fontsize=11, va="center", fontweight="bold")

        for i, tp in enumerate(tps):
            ax.axhline(tp, color=CLR_TP, linestyle="-", linewidth=1.2, alpha=0.8, zorder=5)
            ax.text(n_bars + 0.5, tp,
                    f" TP{i+1} ${tp:,.{_decimals(tp)}f}",
                    color=CLR_TP, fontsize=10, va="center", fontweight="bold")

        # Risk/Reward zone fill
        if m.direction == "long":
            ax.axhspan(sl, entry, alpha=0.08, color=CLR_SL, zorder=2)
            if tps:
                ax.axhspan(entry, tps[-1], alpha=0.06, color=CLR_TP, zorder=2)
        else:
            ax.axhspan(entry, sl, alpha=0.08, color=CLR_SL, zorder=2)
            if tps:
                ax.axhspan(tps[-1], entry, alpha=0.06, color=CLR_TP, zorder=2)

    # ── Title ──────────────────────────────────────────────────
    match_info = ""
    if best_sweep:
        m = best_sweep
        match_info = f" | {m.concept_name} {m.direction.upper()} R:R={m.risk_reward:.1f}"
    else:
        match_info = " | NO ACTIVE SETUP"

    ax.set_title(
        f"Liq Sweep Reversal — {pair} ({mtf})"
        f" | Sweeps:{sweep_count} Liq:{liq_count} EQ:{eq_count}"
        f"{match_info}",
        color=CLR_TEXT, fontsize=13, fontweight="bold", loc="left",
    )

    # ── Legend ──────────────────────────────────────────────────
    legend_patches = [
        mpatches.Patch(color=CLR_SWEEP, alpha=0.8, label=f"Sweep ({sweep_count})"),
        mpatches.Patch(color=CLR_BUYSIDE, alpha=0.5, label="Buyside Liq"),
        mpatches.Patch(color=CLR_SELLSIDE, alpha=0.5, label="Sellside Liq"),
    ]
    if best_sweep:
        legend_patches.extend([
            mpatches.Patch(color=CLR_ENTRY, alpha=0.8, label="Entry"),
            mpatches.Patch(color=CLR_SL, alpha=0.8, label="Stop Loss"),
            mpatches.Patch(color=CLR_TP, alpha=0.8, label="Take Profit"),
        ])
    ax.legend(handles=legend_patches, loc="upper left", fontsize=9,
              facecolor="#0d1117", edgecolor="#1e2a3a", labelcolor=CLR_TEXT)

    # ── Save ───────────────────────────────────────────────────
    desktop = os.path.join(os.path.expanduser("~"), "Desktop")
    out_path = os.path.join(desktop, f"liq_sweep_{pair.replace('/', '_')}.png")
    fig.savefig(out_path, dpi=130, bbox_inches="tight", facecolor="#0d1117")
    plt.close(fig)

    print(f"\n[OK] Chart kaydedildi: {out_path}")

    if sys.platform == "win32":
        os.startfile(out_path)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Liq Sweep Reversal konsept gorsellestime")
    parser.add_argument("--pair", default="BTC/USDT", help="Trading pair")
    parser.add_argument("--htf", default="4h")
    parser.add_argument("--mtf", default="1h")
    parser.add_argument("--ltf", default="15m")
    args = parser.parse_args()
    main(args.pair, args.htf, args.mtf, args.ltf)
