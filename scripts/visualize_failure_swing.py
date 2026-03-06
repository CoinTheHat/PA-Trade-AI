"""
Failure Swing -- ICT / Alfa Crypto.
OB = failure swing noktasi (HL/LH) → ana entry
MB = failed leg'deki mumlar → trend guclu ise fiyat OB'ye ulasamaz,
     MB'den doner → alternatif entry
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
    fig.suptitle("Failure Swing -- ICT / Alfa Crypto", color="white",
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
    # SOL: Bullish Failure Swing
    # LL → LH → HL (failure swing) → MSB yukari
    # OB = HL noktasi (demand) → ana entry
    # MB = LH civarindaki mumlar (failed leg) → guclu trend entry
    # ═══════════════════════════════════════════════════════════════
    ax1.set_title("Bullish Failure Swing", color="#26a69a", fontsize=13, pad=10)
    ax1.set_xlim(-1, 22)
    ax1.set_ylim(88, 114)

    candles1 = [
        # Downtrend
        (0, 108, 109, 107, 107.5),
        (1, 107.5, 108, 103, 103.5),
        # LL
        (2, 103.5, 104, 95, 95.5),
        (3, 95.5, 96, 94, 94.5),        # << LL = 94
        # Rally → LH
        (4, 94.5, 98, 94, 97.5),
        (5, 97.5, 101, 97, 100.5),      # ── MB mumları ──
        (6, 100.5, 104, 100, 103.5),    # ── MB mumları ── << LH = 104
        # Drop → HL (failure swing)
        (7, 103.5, 104, 100, 100.5),
        (8, 100.5, 101, 97, 97.5),      # ── OB bölgesi ──
        (9, 97.5, 98, 96, 96.5),        # ── OB bölgesi ── << HL = 96
        # Rally → MSB
        (10, 96.5, 100, 96, 99.5),
        (11, 99.5, 103, 99, 102.5),
        (12, 102.5, 106, 102, 105.5),   # << MSB! close > LH=104
        (13, 105.5, 109, 105, 108.5),
        # Pullback → MB'den dönüş (OB'ye ulaşamadı)
        (14, 108.5, 109, 105, 105.5),
        (15, 105.5, 106, 101, 101.5),
        (16, 101.5, 102, 100, 100.5),   # << MB'de tepki (OB'ye inmedi!)
        # Reaksiyon yukari
        (17, 100.5, 105, 100, 104.5),
        (18, 104.5, 110, 104, 109.5),
        (19, 109.5, 113, 109, 112.5),
    ]
    for c in candles1:
        draw_candle(ax1, *c)

    # MB zone (LH civarindaki mumlar: 100-104)
    ax1.add_patch(mpatches.FancyBboxPatch(
        (4.7, 99.5), 2.6, 4.5,
        boxstyle="round,pad=0.15", fc="#ab47bc", ec="#ab47bc", alpha=0.2, lw=1.5))
    ax1.text(6, 105, "MB", color="#ab47bc", fontsize=11, fontweight="bold", ha="center")

    # OB zone (HL bölgesi: 96-98)
    ax1.add_patch(mpatches.FancyBboxPatch(
        (7.7, 96), 2.6, 2.0,
        boxstyle="round,pad=0.15", fc="#26a69a", ec="#26a69a", alpha=0.2, lw=1.5))
    ax1.text(9, 95, "OB", color="#26a69a", fontsize=11, fontweight="bold", ha="center")

    # Swing seviyeleri
    ax1.plot([2, 10], [94, 94], color="#555", lw=0.8, ls=":", alpha=0.5)
    ax1.plot([6, 13], [104, 104], color="#555", lw=0.8, ls=":", alpha=0.5)

    # Swing etiketleri
    ax1.text(3, 93, "LL", color="white", fontsize=11, fontweight="bold", ha="center")
    ax1.text(6, 104.8, "LH", color="white", fontsize=9, ha="center")
    ax1.text(9, 95, "HL", color="#ffeb3b", fontsize=9, ha="center")

    # Failure swing
    ax1.annotate("FAILURE SWING",
                 xy=(9, 96.5), xytext=(3, 90),
                 color="#ffeb3b", fontsize=9, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#ffeb3b", lw=2), ha="center")

    # MSB
    ax1.annotate("MSB",
                 xy=(12, 105.5), xytext=(14, 110),
                 color="#26a69a", fontsize=10, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#26a69a", lw=2), ha="center")

    # Pullback MB'den döndü annotation
    ax1.annotate("Trend guclu →\nOB'ye ulasamadi\nMB'den dondu",
                 xy=(16, 101), xytext=(18, 95),
                 color="#ab47bc", fontsize=8, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#ab47bc", lw=1.5), ha="center")

    # Entry / SL / TP
    entry1 = 100.5
    sl1 = 96.0 - 0.5  # HL alti
    tp1 = 112.0

    ax1.plot([16, 21.5], [entry1, entry1], color="#26a69a", lw=1.5, ls="--")
    ax1.text(21.7, entry1, f"Entry {entry1:.1f}", color="#26a69a", fontsize=8, fontweight="bold", va="center")
    ax1.plot([16, 21.5], [sl1, sl1], color="#ff9800", lw=1, ls=":")
    ax1.text(21.7, sl1, f"SL {sl1:.1f}", color="#ff9800", fontsize=8, va="center")
    ax1.plot([18, 21.5], [tp1, tp1], color="#42a5f5", lw=1, ls=":")
    ax1.text(21.7, tp1, f"TP {tp1:.0f}", color="#42a5f5", fontsize=8, va="center")

    risk1 = entry1 - sl1
    rr1 = (tp1 - entry1) / risk1
    ax1.text(1, 112, f"RR = {rr1:.1f}", color="#26a69a", fontsize=11, fontweight="bold",
             bbox=dict(boxstyle="round,pad=0.3", fc="#1a3a2e", ec="#26a69a", alpha=0.9))

    # ═══════════════════════════════════════════════════════════════
    # SAG: Bearish Failure Swing
    # HH → HL → LH (failure swing) → MSB asagi
    # OB = LH noktasi (supply) → ana entry
    # MB = HL civarindaki mumlar (failed leg) → guclu trend entry
    # ═══════════════════════════════════════════════════════════════
    ax2.set_title("Bearish Failure Swing", color="#ef5350", fontsize=13, pad=10)
    ax2.set_xlim(-1, 22)
    ax2.set_ylim(88, 114)

    candles2 = [
        # Uptrend
        (0, 93, 94, 92, 93.5),
        (1, 93.5, 97, 93, 96.5),
        # HH
        (2, 96.5, 104, 96, 103.5),
        (3, 103.5, 107, 103, 106.5),    # << HH = 107
        # Drop → HL
        (4, 106.5, 107, 101, 101.5),
        (5, 101.5, 102, 98, 98.5),      # ── MB mumları ──
        (6, 98.5, 99, 97, 97.5),        # ── MB mumları ── << HL = 97
        # Rally → LH (failure swing)
        (7, 97.5, 101, 97, 100.5),      # ── OB bölgesi ──
        (8, 100.5, 104, 100, 103.5),    # ── OB bölgesi ──
        (9, 103.5, 105, 103, 104.5),    # ── OB bölgesi ── << LH = 105
        # Drop → MSB
        (10, 104.5, 105, 101, 101.5),
        (11, 101.5, 102, 98, 98.5),
        (12, 98.5, 99, 95, 95.5),       # << MSB! close < HL=97
        (13, 95.5, 96, 92, 92.5),
        # Pullback → MB'den dönüş (OB'ye ulaşamadı)
        (14, 92.5, 96, 92, 95.5),
        (15, 95.5, 100, 95, 99.5),
        (16, 99.5, 100, 98.5, 99),      # << MB'de tepki (OB'ye cikmadi!)
        # Reaksiyon asagi
        (17, 99, 99.5, 95, 95.5),
        (18, 95.5, 96, 91, 91.5),
        (19, 91.5, 92, 88, 88.5),
    ]
    for c in candles2:
        draw_candle(ax2, *c)

    # MB zone (HL civarindaki mumlar: 97-101)
    ax2.add_patch(mpatches.FancyBboxPatch(
        (4.7, 97), 2.6, 4,
        boxstyle="round,pad=0.15", fc="#ab47bc", ec="#ab47bc", alpha=0.2, lw=1.5))
    ax2.text(6, 96, "MB", color="#ab47bc", fontsize=11, fontweight="bold", ha="center")

    # OB zone (LH bölgesi: 103-105)
    ax2.add_patch(mpatches.FancyBboxPatch(
        (7.7, 103), 2.6, 2.0,
        boxstyle="round,pad=0.15", fc="#ef5350", ec="#ef5350", alpha=0.2, lw=1.5))
    ax2.text(9, 106, "OB", color="#ef5350", fontsize=11, fontweight="bold", ha="center")

    # Swing seviyeleri
    ax2.plot([2, 10], [107, 107], color="#555", lw=0.8, ls=":", alpha=0.5)
    ax2.plot([6, 13], [97, 97], color="#555", lw=0.8, ls=":", alpha=0.5)

    # Swing etiketleri
    ax2.text(3, 107.8, "HH", color="white", fontsize=11, fontweight="bold", ha="center")
    ax2.text(6, 96, "HL", color="white", fontsize=9, ha="center")
    ax2.text(9, 106, "LH", color="#ffeb3b", fontsize=9, ha="center")

    # Failure swing
    ax2.annotate("FAILURE SWING",
                 xy=(9, 105), xytext=(4, 112),
                 color="#ffeb3b", fontsize=9, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#ffeb3b", lw=2), ha="center")

    # MSB
    ax2.annotate("MSB",
                 xy=(12, 95.5), xytext=(14, 91),
                 color="#ef5350", fontsize=10, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#ef5350", lw=2), ha="center")

    # Pullback MB'den döndü annotation
    ax2.annotate("Trend guclu →\nOB'ye ulasamadi\nMB'den dondu",
                 xy=(16, 99.5), xytext=(18, 105),
                 color="#ab47bc", fontsize=8, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#ab47bc", lw=1.5), ha="center")

    # Entry / SL / TP
    entry2 = 99.5
    sl2 = 105.0 + 0.5  # LH ustu
    tp2 = 89.0

    ax2.plot([16, 21.5], [entry2, entry2], color="#ef5350", lw=1.5, ls="--")
    ax2.text(21.7, entry2, f"Entry {entry2:.1f}", color="#ef5350", fontsize=8, fontweight="bold", va="center")
    ax2.plot([16, 21.5], [sl2, sl2], color="#ff9800", lw=1, ls=":")
    ax2.text(21.7, sl2, f"SL {sl2:.1f}", color="#ff9800", fontsize=8, va="center")
    ax2.plot([18, 21.5], [tp2, tp2], color="#42a5f5", lw=1, ls=":")
    ax2.text(21.7, tp2, f"TP {tp2:.0f}", color="#42a5f5", fontsize=8, va="center")

    risk2 = sl2 - entry2
    rr2 = (entry2 - tp2) / risk2
    ax2.text(1, 112, f"RR = {rr2:.1f}", color="#ef5350", fontsize=11, fontweight="bold",
             bbox=dict(boxstyle="round,pad=0.3", fc="#3a1a1e", ec="#ef5350", alpha=0.9))

    plt.tight_layout(rect=[0, 0, 1, 0.94])
    out = os.path.join(os.path.expanduser("~"), "Desktop", "failure_swing_example.png")
    fig.savefig(out, dpi=150, bbox_inches="tight", facecolor=fig.get_facecolor())
    plt.close(fig)
    print(f"Saved: {out}")


if __name__ == "__main__":
    main()
