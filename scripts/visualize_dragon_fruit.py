"""
Dragon Fruit konsept gorsellestime — OB + FVG overlap tespiti.

Kullanim: python scripts/visualize_dragon_fruit.py [--pair BTC/USDT] [--ltf 15m]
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

from core.signal_engine import run_core_analysis, Signal
from core.pa_engine import PAEngine
from core import order_block, fvg_detector, market_structure
from notifications.chart_generator import (
    DARK_STYLE, CLR_OB, CLR_FVG, CLR_ENTRY, CLR_SL, CLR_TP, CLR_TEXT, CLR_CURRENT, CLR_RANGE,
    _decimals, _in_view,
)

# Dragon Fruit specific colors
CLR_OVERLAP = "#FFD700"  # Gold — overlap zone
CLR_OVERLAP_FILL = "#FFD700"

# OHLCV limits per timeframe
OHLCV_LIMITS = {"1m": 500, "5m": 500, "15m": 672, "30m": 300, "1h": 300, "4h": 200, "1d": 150, "1w": 100}


def fetch_ohlcv_sync(exchange, symbol: str, timeframe: str, limit: int = 0) -> pd.DataFrame:
    """Fetch OHLCV using sync ccxt (avoids async DNS issues)."""
    if limit <= 0:
        limit = OHLCV_LIMITS.get(timeframe, 300)
    # Resolve symbol for swap market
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
    print(f"  Dragon Fruit Visualizer — {pair}")
    print(f"  HTF={htf}  MTF={mtf}  LTF={ltf}")
    print(f"{'='*60}\n")

    # ── 1. Exchange baglantisi (sync) ─────────────────────────────
    exchange = ccxt_sync.bitget({
        "enableRateLimit": True,
        "options": {"defaultType": "swap"},
    })
    exchange.load_markets()
    print(f"[OK] Exchange baglandi ({len(exchange.markets)} market)\n")

    # ── 2. OHLCV cek ─────────────────────────────────────────────
    df_dict = {}
    swing_lengths = {"4h": 5, "1h": 3, "15m": 2, "1d": 7, "1w": 10, "5m": 2}
    for tf in [htf, mtf, ltf]:
        df = fetch_ohlcv_sync(exchange, pair, tf)
        print(f"  [{tf}] {len(df)} bar cekildi")
        df_dict[tf] = df

    # ── 3. Core analysis ──────────────────────────────────────────
    print("\n[ANALIZ] Core analysis calistiriliyor...")
    for tf, df in df_dict.items():
        sl = swing_lengths.get(tf, 5)
        run_core_analysis(df, sl)
    print("[OK] Core analysis tamamlandi\n")

    # ── 4. Zone toplama ───────────────────────────────────────────
    ltf_df = df_dict[ltf]
    mtf_df = df_dict[mtf]
    htf_df = df_dict[htf]
    current_price = float(ltf_df["close"].iloc[-1])

    # Tum timeframe'lerden OB ve FVG topla
    all_obs = []
    all_fvgs = []
    for tf, df in df_dict.items():
        for ob in order_block.get_active_obs(df, lookback=150):
            ob["tf"] = tf
            all_obs.append(ob)
        for fvg in fvg_detector.get_active_fvgs(df, lookback=100):
            fvg["tf"] = tf
            all_fvgs.append(fvg)

    print(f"  Aktif OB sayisi: {len(all_obs)}")
    print(f"  Aktif FVG sayisi: {len(all_fvgs)}")

    # ── 5. Overlap hesapla ────────────────────────────────────────
    from strategies.base_strategy import calc_atr
    atr = calc_atr(ltf_df)
    overlaps = []

    for ob in all_obs:
        for fvg in all_fvgs:
            # Ayni yon kontrolu
            if ob["direction"] != fvg["direction"]:
                continue
            # Overlap kontrolu
            overlap_top = min(ob["top"], fvg["top"])
            overlap_bot = max(ob["bottom"], fvg["bottom"])
            if overlap_top <= overlap_bot:
                continue
            # Gecerli overlap
            midpoint = (overlap_top + overlap_bot) / 2
            direction = "LONG" if ob["direction"] == 1 else "SHORT"
            # Price zone'da mi? (ATR 0.5 buffer — dragon_fruit'taki gibi)
            buf = atr * 0.5
            price_in_zone = (overlap_bot - buf) <= current_price <= (overlap_top + buf)

            overlaps.append({
                "ob": ob,
                "fvg": fvg,
                "overlap_top": overlap_top,
                "overlap_bot": overlap_bot,
                "midpoint": midpoint,
                "direction": direction,
                "ob_tf": ob["tf"],
                "fvg_tf": fvg["tf"],
                "price_in_zone": price_in_zone,
            })

    print(f"\n  OB+FVG Overlap sayisi: {len(overlaps)}")
    for i, ov in enumerate(overlaps):
        marker = ">>> AKTIF <<<" if ov["price_in_zone"] else ""
        print(f"    [{i+1}] {ov['direction']} | OB({ov['ob_tf']}) + FVG({ov['fvg_tf']}) "
              f"| Zone: {ov['overlap_bot']:.2f} - {ov['overlap_top']:.2f} "
              f"| Mid: {ov['midpoint']:.2f} {marker}")

    # ── 6. PA Engine scan ─────────────────────────────────────────
    print("\n[PA ENGINE] Scan calistiriliyor...")
    config = {
        "decision_mode": "pa_engine",
        "active_concepts": ["dragon_fruit"],
        "timeframes": {"htf": htf, "mtf": mtf, "ltf": ltf},
        "current_pair": pair,
        "market_type": "crypto",
    }
    risk_config = {"min_rr": 2.0, "min_risk_reward": 2.0}
    pa = PAEngine(config, risk_config)
    pa_result = pa.scan(df_dict, pair, "crypto")

    if pa_result.best_match:
        m = pa_result.best_match
        print(f"\n  [MATCH] {m.concept_name} — {m.direction}")
        print(f"    Entry: {m.entry_price:.2f}")
        print(f"    SL:    {m.stop_loss:.2f}")
        print(f"    TP:    {[f'{tp:.2f}' for tp in m.take_profit]}")
        print(f"    R:R:   {m.risk_reward:.2f}")
        print(f"    Score: {m.base_score}")
        print(f"    Zone:  {m.primary_zone.bottom:.2f} - {m.primary_zone.top:.2f}")
        print(f"    Reason: {m.trigger_reason}")
    else:
        print("\n  [NO MATCH] Dragon Fruit setup bulunamadi")
        if pa_result.matches:
            print(f"  Diger matchler: {[m.concept_name for m in pa_result.matches]}")

    # ── 7. Chart olustur ──────────────────────────────────────────
    print("\n[CHART] Olusturuluyor...")

    chart_df = mtf_df.copy()
    last_n = 150
    if len(chart_df) > last_n:
        chart_df = chart_df.iloc[-last_n:]

    # mplfinance column names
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

    # ── Current price ─────────────────────────────────────────────
    ax.axhline(current_price, color=CLR_CURRENT, linestyle="-", linewidth=1.0, alpha=0.6)
    ax.text(n_bars + 0.5, current_price,
            f" ${current_price:,.{_decimals(current_price)}f}",
            color=CLR_CURRENT, fontsize=11, va="center", fontweight="bold")

    # ── OB zones (turuncu) ────────────────────────────────────────
    ob_count = 0
    for ob in all_obs[:8]:
        bottom, top = ob["bottom"], ob["top"]
        if _in_view(bottom, top, price_min, price_max):
            ax.axhspan(bottom, top, alpha=0.12, color=CLR_OB, zorder=1)
            mid = (bottom + top) / 2
            ob_dir = "Bull" if ob["direction"] == 1 else "Bear"
            ax.text(0.5, mid, f"OB {ob['tf']} {ob_dir}",
                    color=CLR_OB, fontsize=8, va="center", alpha=0.7)
            ob_count += 1

    # ── FVG zones (mavi) ──────────────────────────────────────────
    fvg_count = 0
    for fvg in all_fvgs[:8]:
        bottom, top = fvg["bottom"], fvg["top"]
        if _in_view(bottom, top, price_min, price_max):
            ax.axhspan(bottom, top, alpha=0.12, color=CLR_FVG, zorder=1)
            mid = (bottom + top) / 2
            fvg_dir = "Bull" if fvg["direction"] == 1 else "Bear"
            ax.text(0.5, mid, f"FVG {fvg['tf']} {fvg_dir}",
                    color=CLR_FVG, fontsize=8, va="center", alpha=0.7)
            fvg_count += 1

    # ── Overlap zones (altin/sari) ────────────────────────────────
    for ov in overlaps:
        bottom, top = ov["overlap_bot"], ov["overlap_top"]
        if _in_view(bottom, top, price_min, price_max):
            alpha = 0.35 if ov["price_in_zone"] else 0.2
            ax.axhspan(bottom, top, alpha=alpha, color=CLR_OVERLAP, zorder=3)
            mid = ov["midpoint"]
            # Midpoint cizgisi
            ax.axhline(mid, color=CLR_OVERLAP, linestyle="--", linewidth=1.0, alpha=0.8, zorder=3)
            label = f"DRAGON FRUIT {ov['direction']}"
            if ov["price_in_zone"]:
                label += " [AKTIF]"
            ax.text(n_bars + 0.5, mid, f" {label}",
                    color=CLR_OVERLAP, fontsize=10, va="center", fontweight="bold")

    # ── PA Engine match — Entry / SL / TP ─────────────────────────
    if pa_result.best_match:
        m = pa_result.best_match
        entry = m.entry_price
        sl = m.stop_loss
        tps = m.take_profit

        # Entry line
        ax.axhline(entry, color=CLR_ENTRY, linestyle="-", linewidth=1.5, alpha=0.9, zorder=5)
        ax.text(n_bars + 0.5, entry,
                f" ENTRY ${entry:,.{_decimals(entry)}f}",
                color=CLR_ENTRY, fontsize=11, va="center", fontweight="bold")

        # SL line
        ax.axhline(sl, color=CLR_SL, linestyle="-", linewidth=1.5, alpha=0.9, zorder=5)
        ax.text(n_bars + 0.5, sl,
                f" SL ${sl:,.{_decimals(sl)}f}",
                color=CLR_SL, fontsize=11, va="center", fontweight="bold")

        # TP lines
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

    # ── Title ─────────────────────────────────────────────────────
    match_info = ""
    if pa_result.best_match:
        m = pa_result.best_match
        match_info = f" | MATCH: {m.direction.upper()} R:R={m.risk_reward:.1f} Score={m.base_score}"
    else:
        match_info = " | NO ACTIVE SETUP"

    ax.set_title(
        f"Dragon Fruit — {pair} ({mtf})"
        f" | OB:{ob_count} FVG:{fvg_count} Overlap:{len(overlaps)}"
        f"{match_info}",
        color=CLR_TEXT, fontsize=13, fontweight="bold", loc="left",
    )

    # ── Legend ─────────────────────────────────────────────────────
    legend_patches = [
        mpatches.Patch(color=CLR_OB, alpha=0.4, label=f"Order Block ({ob_count})"),
        mpatches.Patch(color=CLR_FVG, alpha=0.4, label=f"FVG ({fvg_count})"),
        mpatches.Patch(color=CLR_OVERLAP, alpha=0.5, label=f"OB+FVG Overlap ({len(overlaps)})"),
    ]
    if pa_result.best_match:
        legend_patches.extend([
            mpatches.Patch(color=CLR_ENTRY, alpha=0.8, label="Entry"),
            mpatches.Patch(color=CLR_SL, alpha=0.8, label="Stop Loss"),
            mpatches.Patch(color=CLR_TP, alpha=0.8, label="Take Profit"),
        ])
    ax.legend(handles=legend_patches, loc="upper left", fontsize=9,
              facecolor="#0d1117", edgecolor="#1e2a3a", labelcolor=CLR_TEXT)

    # ── Save ──────────────────────────────────────────────────────
    chart_dir = os.path.join(tempfile.gettempdir(), "tradeai_charts")
    os.makedirs(chart_dir, exist_ok=True)
    out_path = os.path.join(chart_dir, f"dragon_fruit_{pair.replace('/', '_')}.png")
    fig.savefig(out_path, dpi=150, bbox_inches="tight", facecolor="#0d1117")
    plt.close(fig)

    print(f"\n[OK] Chart kaydedildi: {out_path}")

    # Windows'ta otomatik ac
    if sys.platform == "win32":
        os.startfile(out_path)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Dragon Fruit konsept gorsellestime")
    parser.add_argument("--pair", default="BTC/USDT", help="Trading pair")
    parser.add_argument("--htf", default="4h")
    parser.add_argument("--mtf", default="1h")
    parser.add_argument("--ltf", default="15m")
    args = parser.parse_args()
    main(args.pair, args.htf, args.mtf, args.ltf)
