"""
FTR (Failure to Return) -- Alfa Crypto style.
Impuls -> bekleme mumu (kucuk, ters yon) -> devam = FTR zone.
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
    fig.suptitle("FTR (Failure to Return) -- Alfa Crypto", color="white",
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
    # SOL: Bullish FTR
    # Bullish impuls (2-3 buyuk yesil) -> kucuk kirmizi bekleme -> devam yukari
    # FTR zone = bekleme mumunun body'si (destek)
    # ═══════════════════════════════════════════════════════════════
    ax1.set_title("Bullish FTR (Destek)", color="#26a69a", fontsize=13, pad=10)
    ax1.set_xlim(-1, 20)
    ax1.set_ylim(88, 112)

    candles1 = [
        # Baslangic
        (0, 92, 93, 91.5, 92.5),
        (1, 92.5, 93, 91, 91.5),
        # IMPULS: 3 buyuk yesil mum (imbalance)
        (2, 91.5, 95, 91, 94.5),      # impuls 1 (buyuk body)
        (3, 94.5, 98, 94, 97.5),      # impuls 2 (buyuk body)
        (4, 97.5, 101, 97, 100.5),    # impuls 3 (buyuk body)
        # BEKLEME MUMU: kucuk kirmizi (ters yon, geri donemedi)
        (5, 100.5, 101, 99.5, 100),   # << FTR MUM (kirmizi, kucuk body)
        # DEVAM: yesil mumlarla yukselis devam
        (6, 100, 103, 99.5, 102.5),   # devam 1
        (7, 102.5, 105, 102, 104.5),  # devam 2
        (8, 104.5, 106, 104, 105.5),
        # Geri cekilme
        (9, 105.5, 106, 103, 103.5),
        (10, 103.5, 104, 101, 101.5),
        # FTR zone'a RETEST (FTB = First Time Back)
        (11, 101.5, 102, 99.5, 100),
        (12, 100, 100.5, 99.5, 100.2),  # << ENTRY (FTR zone'da)
        # Reaksiyon yukari
        (13, 100.2, 103, 100, 102.5),
        (14, 102.5, 106, 102, 105.5),
        (15, 105.5, 108, 105, 107.5),
    ]
    for c in candles1:
        draw_candle(ax1, *c)

    # FTR Zone (bekleme mumunun body'si: 100-100.5)
    ftr_top = 100.5
    ftr_bot = 100.0
    ax1.add_patch(mpatches.FancyBboxPatch(
        (5, ftr_bot), 9, ftr_top - ftr_bot,
        boxstyle="round,pad=0.15", fc="#ffeb3b", ec="#ffeb3b", alpha=0.25, lw=1.5))
    ax1.text(9, ftr_top + 0.3, "FTR ZONE", color="#ffeb3b",
             fontsize=10, fontweight="bold")

    # Impuls isareti
    ax1.annotate("", xy=(4, 100.5), xytext=(2, 91.5),
                 arrowprops=dict(arrowstyle="->", color="#26a69a", lw=2.5))
    ax1.text(3, 95, "IMPULS\n(3 buyuk\nyesil)", color="#26a69a",
             fontsize=8, fontweight="bold", ha="center")

    # Bekleme mumu isareti
    ax1.annotate("BEKLEME MUMU\n(kucuk kirmizi,\ngeri donemedi!)",
                 xy=(5, 100.2), xytext=(1, 104),
                 color="#ff9800", fontsize=8.5, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#ff9800", lw=2), ha="center")

    # Devam isareti
    ax1.annotate("DEVAM", xy=(7, 104.5), xytext=(9, 108),
                 color="#26a69a", fontsize=8, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#26a69a", lw=1.5), ha="center")

    # FTB isareti
    ax1.annotate("FTB\n(First Time Back)", xy=(12, 100.2), xytext=(16, 97),
                 color="#ffeb3b", fontsize=9, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#ffeb3b", lw=2), ha="center")

    # Entry / SL / TP
    entry1 = (ftr_top + ftr_bot) / 2
    sl1 = ftr_bot - 0.8
    tp1 = 108

    ax1.plot([12, 19], [entry1, entry1], color="#26a69a", lw=1.5, ls="--")
    ax1.text(19.2, entry1, f"Entry {entry1:.1f}", color="#26a69a", fontsize=8, fontweight="bold", va="center")
    ax1.plot([12, 19], [sl1, sl1], color="#ff9800", lw=1, ls=":")
    ax1.text(19.2, sl1, f"SL {sl1:.1f}", color="#ff9800", fontsize=8, va="center")
    ax1.plot([15, 19], [tp1, tp1], color="#42a5f5", lw=1, ls=":")
    ax1.text(19.2, tp1, f"TP {tp1}", color="#42a5f5", fontsize=8, va="center")

    risk1 = entry1 - sl1
    rr1 = (tp1 - entry1) / risk1
    ax1.text(14, 89.5, f"RR = {rr1:.1f}", color="#26a69a", fontsize=11, fontweight="bold",
             bbox=dict(boxstyle="round,pad=0.3", fc="#1a3a2e", ec="#26a69a", alpha=0.9))

    # ═══════════════════════════════════════════════════════════════
    # SAG: Bearish FTR
    # Bearish impuls (2-3 buyuk kirmizi) -> kucuk yesil bekleme -> devam asagi
    # FTR zone = bekleme mumunun body'si (direnc)
    # ═══════════════════════════════════════════════════════════════
    ax2.set_title("Bearish FTR (Direnc)", color="#ef5350", fontsize=13, pad=10)
    ax2.set_xlim(-1, 20)
    ax2.set_ylim(88, 112)

    candles2 = [
        # Baslangic
        (0, 108, 109, 107.5, 108.5),
        (1, 108.5, 109, 107, 108),
        # IMPULS: 3 buyuk kirmizi mum
        (2, 108, 108.5, 105, 105.5),   # impuls 1
        (3, 105.5, 106, 102, 102.5),   # impuls 2
        (4, 102.5, 103, 99, 99.5),     # impuls 3
        # BEKLEME MUMU: kucuk yesil (ters yon, geri donemedi)
        (5, 99.5, 100.5, 99, 100),     # << FTR MUM (yesil, kucuk body)
        # DEVAM: kirmizi mumlarla dusus devam
        (6, 100, 100.5, 97, 97.5),     # devam 1
        (7, 97.5, 98, 95, 95.5),       # devam 2
        (8, 95.5, 96, 94, 94.5),
        # Geri cekilme yukari
        (9, 94.5, 97, 94, 96.5),
        (10, 96.5, 99, 96, 98.5),
        # FTR zone'a RETEST (FTB)
        (11, 98.5, 100, 98, 99.8),
        (12, 99.8, 100.2, 99.5, 99.7), # << ENTRY (FTR zone'da)
        # Reaksiyon asagi
        (13, 99.7, 100, 97, 97.5),
        (14, 97.5, 98, 94, 94.5),
        (15, 94.5, 95, 91, 91.5),
    ]
    for c in candles2:
        draw_candle(ax2, *c)

    # FTR Zone (bekleme mumunun body'si: 99.5-100)
    ftr2_top = 100.0
    ftr2_bot = 99.5
    ax2.add_patch(mpatches.FancyBboxPatch(
        (5, ftr2_bot), 9, ftr2_top - ftr2_bot,
        boxstyle="round,pad=0.15", fc="#ffeb3b", ec="#ffeb3b", alpha=0.25, lw=1.5))
    ax2.text(9, ftr2_bot - 0.3, "FTR ZONE", color="#ffeb3b",
             fontsize=10, fontweight="bold", va="top")

    # Impuls isareti
    ax2.annotate("", xy=(4, 99.5), xytext=(2, 108),
                 arrowprops=dict(arrowstyle="->", color="#ef5350", lw=2.5))
    ax2.text(3, 104, "IMPULS\n(3 buyuk\nkirmizi)", color="#ef5350",
             fontsize=8, fontweight="bold", ha="center")

    # Bekleme mumu isareti
    ax2.annotate("BEKLEME MUMU\n(kucuk yesil,\ngeri donemedi!)",
                 xy=(5, 99.8), xytext=(1, 96),
                 color="#ff9800", fontsize=8.5, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#ff9800", lw=2), ha="center")

    # Devam isareti
    ax2.annotate("DEVAM", xy=(7, 95.5), xytext=(9, 92),
                 color="#ef5350", fontsize=8, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#ef5350", lw=1.5), ha="center")

    # FTB isareti
    ax2.annotate("FTB\n(First Time Back)", xy=(12, 99.7), xytext=(16, 103),
                 color="#ffeb3b", fontsize=9, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#ffeb3b", lw=2), ha="center")

    # Entry / SL / TP
    entry2 = (ftr2_top + ftr2_bot) / 2
    sl2 = ftr2_top + 0.8
    tp1_2 = 92

    ax2.plot([12, 19], [entry2, entry2], color="#ef5350", lw=1.5, ls="--")
    ax2.text(19.2, entry2, f"Entry {entry2:.1f}", color="#ef5350", fontsize=8, fontweight="bold", va="center")
    ax2.plot([12, 19], [sl2, sl2], color="#ff9800", lw=1, ls=":")
    ax2.text(19.2, sl2, f"SL {sl2:.1f}", color="#ff9800", fontsize=8, va="center")
    ax2.plot([14, 19], [tp1_2, tp1_2], color="#42a5f5", lw=1, ls=":")
    ax2.text(19.2, tp1_2, f"TP {tp1_2}", color="#42a5f5", fontsize=8, va="center")

    risk2 = sl2 - entry2
    rr2 = (entry2 - tp1_2) / risk2
    ax2.text(14, 111, f"RR = {rr2:.1f}", color="#ef5350", fontsize=11, fontweight="bold",
             bbox=dict(boxstyle="round,pad=0.3", fc="#3a1a1e", ec="#ef5350", alpha=0.9))

    plt.tight_layout(rect=[0, 0, 1, 0.94])
    out = os.path.join(os.path.expanduser("~"), "Desktop", "ftr_example.png")
    fig.savefig(out, dpi=150, bbox_inches="tight", facecolor=fig.get_facecolor())
    plt.close(fig)
    print(f"Saved: {out}")


if __name__ == "__main__":
    main()
