"""
OB Retest (Konsept 3) görselleştirme.
Gerçek piyasa verisi üzerinde OB retest setup'larını çizer.
"""

import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.patches as mpatches
import numpy as np
import ccxt
import pandas as pd

from core.signal_engine import run_core_analysis
from core.pa_engine import PAEngine, Zone


SYMBOL = "BTC/USDT"
EXCHANGE_ID = "bitget"
TF_MAP = {"htf": "4h", "mtf": "1h", "ltf": "15m"}
CHART_TF = "1h"
CHART_BARS = 150

_TF_MINUTES = {"1w": 10080, "1d": 1440, "4h": 240, "1h": 60, "30m": 30, "15m": 15, "5m": 5}


def fetch_ohlcv(exchange, symbol, tf, limit=300):
    data = exchange.fetch_ohlcv(symbol, tf, limit=limit)
    df = pd.DataFrame(data, columns=["timestamp", "open", "high", "low", "close", "volume"])
    df["timestamp"] = pd.to_datetime(df["timestamp"], unit="ms")
    df.set_index("timestamp", inplace=True)
    return df


def zone_x_start(age, zone_tf, chart_bars):
    """Zone'un chart üzerindeki x başlangıcı (age = kaç bar önce oluşmuş)."""
    ztf = _TF_MINUTES.get(zone_tf, 60)
    ctf = _TF_MINUTES.get(CHART_TF, 60)
    ratio = ztf / ctf if ctf > 0 else 1
    age_in_chart = age * ratio
    x = chart_bars - age_in_chart
    return max(0, x)


def draw_candles(ax, df, n_bars):
    subset = df.iloc[-n_bars:]
    opens = subset["open"].values
    highs = subset["high"].values
    lows = subset["low"].values
    closes = subset["close"].values

    for i in range(len(subset)):
        o, h, l, c = opens[i], highs[i], lows[i], closes[i]
        color = "#26a69a" if c >= o else "#ef5350"
        body_bot = min(o, c)
        body_top = max(o, c)
        body_h = max(body_top - body_bot, (h - l) * 0.01)
        ax.plot([i, i], [l, body_bot], color=color, lw=0.8)
        ax.plot([i, i], [body_top, h], color=color, lw=0.8)
        ax.add_patch(mpatches.FancyBboxPatch(
            (i - 0.35, body_bot), 0.7, body_h,
            boxstyle="round,pad=0.01", fc=color, ec=color, lw=0.7))
    return subset


def main():
    print(f"Exchange'e baglaniliyor ({EXCHANGE_ID})...")
    ex = getattr(ccxt, EXCHANGE_ID)({"options": {"defaultType": "swap"}})
    ex.load_markets()

    swap_symbol = SYMBOL + ":USDT" if ":USDT" not in SYMBOL else SYMBOL

    print("OHLCV cekiliyor...")
    df_dict = {}
    for key, tf in TF_MAP.items():
        df_dict[tf] = fetch_ohlcv(ex, swap_symbol, tf, limit=300)
        print(f"  {tf}: {len(df_dict[tf])} bar")

    print("Core analysis calistiriliyor...")
    for tf, df in df_dict.items():
        run_core_analysis(df)

    # PA Engine ile zone topla
    print("Zone'lar toplanıyor...")
    pa = PAEngine(config={"pa_engine_min_score": 70}, risk_config={"min_rr": 2.0})
    zones = pa._collect_zones(df_dict, TF_MAP["htf"], TF_MAP["mtf"], TF_MAP["ltf"])

    all_obs = [z for z in zones if z.zone_type == "ob"]
    all_fvgs = [z for z in zones if z.zone_type == "fvg"]
    print(f"  OB: {len(all_obs)}, FVG: {len(all_fvgs)}, Toplam zone: {len(zones)}")

    # Price & ATR
    ltf_df = df_dict[TF_MAP["ltf"]]
    price = float(ltf_df["close"].iloc[-1])
    atr_vals = ltf_df["high"].values - ltf_df["low"].values
    atr = float(np.mean(atr_vals[-14:])) if len(atr_vals) >= 14 else float(np.mean(atr_vals))

    # Trend bilgisi
    mtf_df = df_dict[TF_MAP["mtf"]]
    trend = "bullish"
    if "trend" in mtf_df.columns:
        last_trend = mtf_df["trend"].iloc[-1]
        if last_trend == -1:
            trend = "bearish"

    ctx = {
        "htf": TF_MAP["htf"], "mtf": TF_MAP["mtf"], "ltf": TF_MAP["ltf"],
        "trend": trend, "htf_trend": trend,
    }

    # OB Retest match
    print("OB Retest match aranıyor...")
    ob_matches = pa._match_ob_retest(zones, df_dict, ctx, price, atr)
    print(f"\nOB Retest match: {len(ob_matches)}")
    for m in ob_matches:
        print(f"  {m.direction} | entry={m.entry_price:.2f} | SL={m.stop_loss:.2f} | "
              f"TP={m.take_profit} | RR={m.risk_reward:.2f}")
        print(f"    {m.trigger_reason} | confirm={m.confirmation_type}")

    # ═══════════════════════════════════════════════════════════════
    # Chart
    # ═══════════════════════════════════════════════════════════════
    chart_df = df_dict[CHART_TF]
    n_bars = min(CHART_BARS, len(chart_df))

    fig, ax = plt.subplots(figsize=(18, 9), facecolor="#1a1a2e")
    ax.set_facecolor("#1a1a2e")
    ax.tick_params(colors="white", labelsize=9)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    for s in ("left", "bottom"):
        ax.spines[s].set_color("#555")

    subset = draw_candles(ax, chart_df, n_bars)

    y_min = subset["low"].min()
    y_max = subset["high"].max()
    y_margin = (y_max - y_min) * 0.05
    ax.set_ylim(y_min - y_margin, y_max + y_margin)
    ax.set_xlim(-2, n_bars + 8)

    # ── OB zone'ları ──────────────────────────────────────────
    ob_colors = {"4h": "#ff9800", "1h": "#ffb74d", "15m": "#ffe0b2"}
    for ob in all_obs:
        color = ob_colors.get(ob.timeframe, "#ff9800")
        alpha = 0.30 if ob.timeframe == "4h" else 0.22 if ob.timeframe == "1h" else 0.14
        age = ob.age if ob.age > 0 else 20
        x_start = zone_x_start(age, ob.timeframe, n_bars)
        width = n_bars - x_start
        if width < 1 or ob.top < y_min or ob.bottom > y_max:
            continue

        rect = mpatches.FancyBboxPatch(
            (x_start, ob.bottom), width, ob.top - ob.bottom,
            boxstyle="round,pad=0.3", fc=color, ec=color, alpha=alpha, lw=0.8)
        ax.add_patch(rect)

        dir_label = "Bull" if ob.direction == 1 else "Bear"
        ax.text(x_start + 1, ob.top, f"OB {ob.timeframe} ({dir_label})",
                color=color, fontsize=7, va="bottom", alpha=0.8)

    # ── FVG zone'ları ──────────────────────────────────────────
    fvg_colors = {"4h": "#42a5f5", "1h": "#90caf9", "15m": "#bbdefb"}
    for fvg in all_fvgs:
        color = fvg_colors.get(fvg.timeframe, "#42a5f5")
        alpha = 0.22 if fvg.timeframe == "4h" else 0.16 if fvg.timeframe == "1h" else 0.10
        age = fvg.age if fvg.age > 0 else 15
        x_start = zone_x_start(age, fvg.timeframe, n_bars)
        width = n_bars - x_start
        if width < 1 or fvg.top < y_min or fvg.bottom > y_max:
            continue

        rect = mpatches.FancyBboxPatch(
            (x_start, fvg.bottom), width, fvg.top - fvg.bottom,
            boxstyle="round,pad=0.3", fc=color, ec=color, alpha=alpha, lw=0.8)
        ax.add_patch(rect)

        dir_label = "Bull" if fvg.direction == 1 else "Bear"
        ax.text(x_start + 1, fvg.bottom, f"FVG {fvg.timeframe} ({dir_label})",
                color=color, fontsize=6.5, va="top", alpha=0.7)

    # ── OB Retest match'leri ──────────────────────────────────
    for m in ob_matches:
        entry = m.entry_price
        sl = m.stop_loss
        mc = "#26a69a" if m.direction == "long" else "#ef5350"

        # Match olan OB'yi vurgula
        z = m.primary_zone
        age = z.age if z.age > 0 else 20
        x_start = zone_x_start(age, z.timeframe, n_bars)
        ax.add_patch(mpatches.FancyBboxPatch(
            (x_start, z.bottom), n_bars - x_start, z.top - z.bottom,
            boxstyle="round,pad=0.3", fc="#ffeb3b", ec="#ffeb3b", alpha=0.2, lw=2))

        # Entry
        ax.plot([n_bars * 0.65, n_bars], [entry, entry], color=mc, lw=1.5, ls="--", alpha=0.9)
        ax.text(n_bars + 0.5, entry, f"Entry {entry:.0f}", color=mc,
                fontsize=9, fontweight="bold", va="center")

        # SL
        ax.plot([n_bars * 0.65, n_bars], [sl, sl], color="#ef5350", lw=1.2, ls=":", alpha=0.8)
        ax.text(n_bars + 0.5, sl, f"SL {sl:.0f}", color="#ef5350", fontsize=8, va="center")

        # TP
        for i, tp in enumerate(m.take_profit):
            if y_min <= tp <= y_max * 1.05:
                ax.plot([n_bars * 0.65, n_bars], [tp, tp], color="#26a69a", lw=1, ls=":", alpha=0.6)
                ax.text(n_bars + 0.5, tp, f"TP{i+1} {tp:.0f}", color="#26a69a",
                        fontsize=8, va="center")

    # ── Current price ────────────────────────────────────────
    ax.axhline(price, color="white", lw=0.8, ls="-", alpha=0.3)
    ax.text(n_bars + 0.5, price, f"Price {price:.0f}", color="white",
            fontsize=8, va="center", alpha=0.6)

    # Legend
    legend_items = [
        mpatches.Patch(fc="#ff9800", alpha=0.3, label="OB (4h/1h/15m)"),
        mpatches.Patch(fc="#42a5f5", alpha=0.3, label="FVG (4h/1h/15m)"),
        mpatches.Patch(fc="#ffeb3b", alpha=0.2, label="OB Retest Match"),
    ]
    ax.legend(handles=legend_items, loc="upper left", fontsize=9,
              facecolor="#1a1a2e", edgecolor="#555", labelcolor="white")

    title = f"OB Retest -- {SYMBOL} ({CHART_TF})"
    if ob_matches:
        title += f" | {len(ob_matches)} match"
    else:
        title += " | Match yok (mevcut OB/FVG zone'lari gosteriliyor)"
    ax.set_title(title, color="white", fontsize=14, pad=10)

    # Info kutusu
    info_lines = [
        f"Fiyat: {price:.2f}  |  ATR(14): {atr:.2f}  |  Trend: {trend}",
        f"Aktif OB: {len(all_obs)}  |  Aktif FVG: {len(all_fvgs)}",
        f"OB Retest match: {len(ob_matches)}",
    ]
    if ob_matches:
        m = ob_matches[0]
        info_lines.append(f"Best: {m.direction} | Entry={m.entry_price:.2f} SL={m.stop_loss:.2f} RR={m.risk_reward:.2f}")
        info_lines.append(f"Confirm: {m.confirmation_type} | {m.trigger_reason}")
    info_text = "\n".join(info_lines)
    ax.text(0.02, 0.02, info_text, transform=ax.transAxes, color="white",
            fontsize=8.5, va="bottom", family="monospace",
            bbox=dict(boxstyle="round,pad=0.4", fc="#1a1a2e", ec="#555", alpha=0.9))

    plt.tight_layout()
    out = os.path.join(os.path.expanduser("~"), "Desktop", f"ob_retest_{SYMBOL.replace('/', '_')}.png")
    fig.savefig(out, dpi=150, bbox_inches="tight", facecolor=fig.get_facecolor())
    plt.close(fig)
    print(f"\nSaved: {out}")


if __name__ == "__main__":
    main()
