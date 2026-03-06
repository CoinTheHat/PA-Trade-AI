"""
FVG as TP Targets -- Alfa Crypto.
FVG tek başına entry modeli değil!
Kullanım: Karşı yöndeki unmitigated FVG'ler = TP hedefleri.
Fiyat imbalans bölgelerini doldurmaya meyilli (FVG = mıknatıs).

Long trade → yukarıdaki bearish FVG'ler TP hedefi
Short trade → aşağıdaki bullish FVG'ler TP hedefi
"""

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.patches as mpatches
import os


def draw_candle(ax, x, o, h, l, c, width=0.6):
    color = "#26a69a" if c >= o else "#ef5350"
    body_bot = min(o, c)
    body_top = max(o, c)
    body_h = max(body_top - body_bot, 0.05)
    ax.plot([x, x], [l, body_bot], color=color, lw=1.2)
    ax.plot([x, x], [body_top, h], color=color, lw=1.2)
    ax.add_patch(mpatches.FancyBboxPatch(
        (x - width / 2, body_bot), width, body_h,
        boxstyle="round,pad=0.02", fc=color, ec=color, lw=1))


def main():
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(18, 9), facecolor="#1a1a2e")
    fig.suptitle("FVG = TP Hedefi (Entry Degil!) -- Alfa Crypto", color="white",
                 fontsize=16, fontweight="bold", y=0.97)

    for ax in (ax1, ax2):
        ax.set_facecolor("#1a1a2e")
        ax.tick_params(colors="white", labelsize=9)
        for s in ("top", "right"):
            ax.spines[s].set_visible(False)
        for s in ("left", "bottom"):
            ax.spines[s].set_color("#555")
        ax.set_xticks([])

    # ═══════════════════════════════════════════════════════════════
    # SOL: Long trade — bearish FVG'ler TP hedefi
    # Senaryo: Dusus → bearish FVG'ler olustu → dip OB'den long entry
    #          → yukari hareket → FVG'leri doldurmaya gidiyor
    # ═══════════════════════════════════════════════════════════════
    ax1.set_title("Long Trade → Bearish FVG'ler = TP Hedefi", color="#26a69a", fontsize=12, pad=10)
    ax1.set_xlim(-1, 28)
    ax1.set_ylim(88, 120)

    candles1 = [
        # Yukselis (onceki trend)
        (0, 112, 114, 111, 113.5),
        (1, 113.5, 116, 113, 115.5),
        # Dusus basliyor — bearish FVG 1 olusuyor (candle 2,3,4)
        (2, 115.5, 116, 114, 114.5),     # candle 1: low=114 → FVG1 top
        (3, 114.5, 115, 110, 110.5),     # candle 2: impulsif (FVG burada)
        (4, 110.5, 112, 109, 109.5),     # candle 3: high=112 → FVG1 bottom
        # Devam dusus — bearish FVG 2 olusuyor (candle 5,6,7)
        (5, 109.5, 110, 108, 108.5),     # candle 1: low=108 → FVG2 top
        (6, 108.5, 109, 104, 104.5),     # candle 2: impulsif (FVG burada)
        (7, 104.5, 106, 103, 103.5),     # candle 3: high=106 → FVG2 bottom
        # Dip — OB zone
        (8, 103.5, 104, 100, 100.5),
        (9, 100.5, 101, 97, 97.5),
        (10, 97.5, 98, 95, 95.5),        # << OB = son RED mum
        # Reversal — impulsif yukari
        (11, 95.5, 100, 95, 99.5),       # << impulsif rally
        (12, 99.5, 103, 99, 102.5),
        # OB'ye pullback → ENTRY
        (13, 102.5, 103, 98, 98.5),
        (14, 98.5, 99, 96, 96.5),        # << OB'ye dokundu
        (15, 96.5, 100, 96, 99.5),       # << ENTRY burada (OB reaksiyon)
        # Yukselis — FVG'leri doldurmaya gidiyor
        (16, 99.5, 103, 99, 102.5),
        (17, 102.5, 105, 102, 104.5),
        (18, 104.5, 107, 104, 106.5),    # << FVG2'ye girdi (106 > FVG2 bottom)
        (19, 106.5, 109, 106, 108.5),    # << FVG2 dolduruldu → TP1
        (20, 108.5, 111, 108, 110.5),
        (21, 110.5, 113, 110, 112.5),    # << FVG1'e girdi (112 > FVG1 bottom)
        (22, 112.5, 115, 112, 114.5),    # << FVG1 dolduruldu → TP2
    ]
    for c in candles1:
        draw_candle(ax1, *c)

    # Bearish FVG 1: top=114, bottom=112
    fvg1_top, fvg1_bot = 114.0, 112.0
    ax1.add_patch(mpatches.FancyBboxPatch(
        (2.5, fvg1_bot), 22, fvg1_top - fvg1_bot,
        boxstyle="round,pad=0.1", fc="#ab47bc", ec="#ab47bc", alpha=0.15, lw=1))
    ax1.text(8, fvg1_top + 0.5, "Bearish FVG 1", color="#ab47bc", fontsize=9, fontweight="bold")

    # Bearish FVG 2: top=108, bottom=106
    fvg2_top, fvg2_bot = 108.0, 106.0
    ax1.add_patch(mpatches.FancyBboxPatch(
        (5.5, fvg2_bot), 16, fvg2_top - fvg2_bot,
        boxstyle="round,pad=0.1", fc="#ab47bc", ec="#ab47bc", alpha=0.15, lw=1))
    ax1.text(8, fvg2_top + 0.5, "Bearish FVG 2", color="#ab47bc", fontsize=9, fontweight="bold")

    # OB zone (dip)
    ax1.add_patch(mpatches.FancyBboxPatch(
        (9.5, 95), 6, 3.5,
        boxstyle="round,pad=0.1", fc="#26a69a", ec="#26a69a", alpha=0.15, lw=1))
    ax1.text(12, 94, "Bu-OB (entry zone)", color="#26a69a", fontsize=8, fontweight="bold", ha="center")

    # Entry
    entry1 = 97.0
    sl1 = 94.5
    ax1.plot([15, 27.5], [entry1, entry1], color="#26a69a", lw=1.5, ls="--")
    ax1.text(27.7, entry1, f"Entry {entry1:.0f}", color="#26a69a", fontsize=8, fontweight="bold", va="center")

    ax1.plot([15, 27.5], [sl1, sl1], color="#ff9800", lw=1, ls=":")
    ax1.text(27.7, sl1, f"SL {sl1:.1f}", color="#ff9800", fontsize=7, va="center")

    # TP1 = FVG2 midpoint
    tp1_price = (fvg2_top + fvg2_bot) / 2
    ax1.plot([19, 27.5], [tp1_price, tp1_price], color="#42a5f5", lw=1.5, ls="--")
    ax1.text(27.7, tp1_price, f"TP1 {tp1_price:.0f}\n(FVG2 mid)", color="#42a5f5", fontsize=8, va="center")

    # TP2 = FVG1 midpoint
    tp2_price = (fvg1_top + fvg1_bot) / 2
    ax1.plot([22, 27.5], [tp2_price, tp2_price], color="#42a5f5", lw=1, ls=":")
    ax1.text(27.7, tp2_price, f"TP2 {tp2_price:.0f}\n(FVG1 mid)", color="#42a5f5", fontsize=7, va="center")

    # FVG doldurma oklarini goster
    ax1.annotate("FVG dolduruluyor",
                 xy=(19, 108), xytext=(22, 104),
                 color="#ab47bc", fontsize=8, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#ab47bc", lw=1.5), ha="center")

    ax1.annotate("FVG dolduruluyor",
                 xy=(22, 114), xytext=(25, 110),
                 color="#ab47bc", fontsize=8, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#ab47bc", lw=1.5), ha="center")

    # RR
    rr1 = (tp1_price - entry1) / (entry1 - sl1)
    rr2 = (tp2_price - entry1) / (entry1 - sl1)
    ax1.text(0, 119, f"TP1 RR={rr1:.1f}  TP2 RR={rr2:.1f}", color="#26a69a", fontsize=10, fontweight="bold",
             bbox=dict(boxstyle="round,pad=0.3", fc="#1a3a2e", ec="#26a69a", alpha=0.9))

    # Mantik aciklamasi
    ax1.text(14, 89.5, "Fiyat imbalans bolgesini\ndoldurmaya meyilli (FVG = miknatıs)",
             color="white", fontsize=8, fontstyle="italic", alpha=0.6, ha="center")

    # ═══════════════════════════════════════════════════════════════
    # SAG: Short trade — bullish FVG'ler TP hedefi
    # Senaryo: Yukselis → bullish FVG'ler olustu → tepe OB'den short entry
    #          → asagi hareket → FVG'leri doldurmaya gidiyor
    # ═══════════════════════════════════════════════════════════════
    ax2.set_title("Short Trade → Bullish FVG'ler = TP Hedefi", color="#ef5350", fontsize=12, pad=10)
    ax2.set_xlim(-1, 28)
    ax2.set_ylim(88, 120)

    candles2 = [
        # Dusus (onceki trend)
        (0, 97, 98, 95, 95.5),
        (1, 95.5, 96, 93, 93.5),
        # Yukselis basliyor — bullish FVG 1 olusuyor (candle 2,3,4)
        (2, 93.5, 95, 93, 94.5),         # candle 1: high=95 → FVG1 bottom
        (3, 94.5, 99, 94, 98.5),         # candle 2: impulsif (FVG burada)
        (4, 98.5, 100, 97, 99.5),        # candle 3: low=97 → FVG1 top
        # Devam yukselis — bullish FVG 2 olusuyor (candle 5,6,7)
        (5, 99.5, 101, 99, 100.5),       # candle 1: high=101 → FVG2 bottom
        (6, 100.5, 106, 100, 105.5),     # candle 2: impulsif (FVG burada)
        (7, 105.5, 107, 103, 106.5),     # candle 3: low=103 → FVG2 top
        # Tepe — OB zone
        (8, 106.5, 110, 106, 109.5),
        (9, 109.5, 113, 109, 112.5),
        (10, 112.5, 114, 112, 113.5),    # << OB = son GREEN mum
        # Reversal — impulsif asagi
        (11, 113.5, 114, 109, 109.5),    # << impulsif drop
        (12, 109.5, 110, 106, 106.5),
        # OB'ye pullback → ENTRY
        (13, 106.5, 111, 106, 110.5),
        (14, 110.5, 114, 110, 113.5),    # << OB'ye dokundu
        (15, 113.5, 114, 110, 110.5),    # << ENTRY burada (OB rejection)
        # Dusus — FVG'leri doldurmaya gidiyor
        (16, 110.5, 111, 107, 107.5),
        (17, 107.5, 108, 104, 104.5),
        (18, 104.5, 105, 102, 102.5),    # << FVG2'ye girdi (102 < FVG2 top)
        (19, 102.5, 103, 100, 100.5),    # << FVG2 dolduruldu → TP1
        (20, 100.5, 101, 98, 98.5),
        (21, 98.5, 99, 96, 96.5),        # << FVG1'e girdi (96 < FVG1 top)
        (22, 96.5, 97, 94, 94.5),        # << FVG1 dolduruldu → TP2
    ]
    for c in candles2:
        draw_candle(ax2, *c)

    # Bullish FVG 1: top=97, bottom=95
    bfvg1_top, bfvg1_bot = 97.0, 95.0
    ax2.add_patch(mpatches.FancyBboxPatch(
        (2.5, bfvg1_bot), 22, bfvg1_top - bfvg1_bot,
        boxstyle="round,pad=0.1", fc="#ab47bc", ec="#ab47bc", alpha=0.15, lw=1))
    ax2.text(8, bfvg1_bot - 1, "Bullish FVG 1", color="#ab47bc", fontsize=9, fontweight="bold")

    # Bullish FVG 2: top=103, bottom=101
    bfvg2_top, bfvg2_bot = 103.0, 101.0
    ax2.add_patch(mpatches.FancyBboxPatch(
        (5.5, bfvg2_bot), 16, bfvg2_top - bfvg2_bot,
        boxstyle="round,pad=0.1", fc="#ab47bc", ec="#ab47bc", alpha=0.15, lw=1))
    ax2.text(8, bfvg2_bot - 1, "Bullish FVG 2", color="#ab47bc", fontsize=9, fontweight="bold")

    # OB zone (tepe)
    ax2.add_patch(mpatches.FancyBboxPatch(
        (9.5, 112), 6, 2.5,
        boxstyle="round,pad=0.1", fc="#ef5350", ec="#ef5350", alpha=0.15, lw=1))
    ax2.text(12, 115, "Be-OB (entry zone)", color="#ef5350", fontsize=8, fontweight="bold", ha="center")

    # Entry
    entry2 = 113.0
    sl2 = 114.5
    ax2.plot([15, 27.5], [entry2, entry2], color="#ef5350", lw=1.5, ls="--")
    ax2.text(27.7, entry2, f"Entry {entry2:.0f}", color="#ef5350", fontsize=8, fontweight="bold", va="center")

    ax2.plot([15, 27.5], [sl2, sl2], color="#ff9800", lw=1, ls=":")
    ax2.text(27.7, sl2, f"SL {sl2:.1f}", color="#ff9800", fontsize=7, va="center")

    # TP1 = FVG2 midpoint
    tp1_2 = (bfvg2_top + bfvg2_bot) / 2
    ax2.plot([19, 27.5], [tp1_2, tp1_2], color="#42a5f5", lw=1.5, ls="--")
    ax2.text(27.7, tp1_2, f"TP1 {tp1_2:.0f}\n(FVG2 mid)", color="#42a5f5", fontsize=8, va="center")

    # TP2 = FVG1 midpoint
    tp2_2 = (bfvg1_top + bfvg1_bot) / 2
    ax2.plot([22, 27.5], [tp2_2, tp2_2], color="#42a5f5", lw=1, ls=":")
    ax2.text(27.7, tp2_2, f"TP2 {tp2_2:.0f}\n(FVG1 mid)", color="#42a5f5", fontsize=7, va="center")

    # FVG doldurma oklari
    ax2.annotate("FVG dolduruluyor",
                 xy=(19, 101), xytext=(22, 105),
                 color="#ab47bc", fontsize=8, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#ab47bc", lw=1.5), ha="center")

    ax2.annotate("FVG dolduruluyor",
                 xy=(22, 95), xytext=(25, 99),
                 color="#ab47bc", fontsize=8, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#ab47bc", lw=1.5), ha="center")

    # RR
    rr1_2 = (entry2 - tp1_2) / (sl2 - entry2)
    rr2_2 = (entry2 - tp2_2) / (sl2 - entry2)
    ax2.text(0, 119, f"TP1 RR={rr1_2:.1f}  TP2 RR={rr2_2:.1f}", color="#ef5350", fontsize=10, fontweight="bold",
             bbox=dict(boxstyle="round,pad=0.3", fc="#3a1a1e", ec="#ef5350", alpha=0.9))

    ax2.text(14, 89.5, "Fiyat imbalans bolgesini\ndoldurmaya meyilli (FVG = miknatıs)",
             color="white", fontsize=8, fontstyle="italic", alpha=0.6, ha="center")

    plt.tight_layout(rect=[0, 0, 1, 0.94])
    out = os.path.join(os.path.expanduser("~"), "Desktop", "fvg_tp_targets_example.png")
    fig.savefig(out, dpi=150, bbox_inches="tight", facecolor=fig.get_facecolor())
    plt.close(fig)
    print(f"Saved: {out}")


if __name__ == "__main__":
    main()
