"""
TT3 (Three Tap) -- Alfa Crypto style.
1. Fiyat bir seviyeye uğrar, tepki alır → likidite oluşur
2. 2. kez gelir, 1. hareketin likiditesini alır, döner
3. 3. gelişte konsept aktif → entry alınır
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
    fig.suptitle("TT3 (Three Tap) -- Alfa Crypto", color="white",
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
    # SOL: Bullish TT3 (Support - 3 tap at lows)
    # Fiyat ayni destek seviyesine 3 kez dokunuyor
    # 1. tap → likidite oluşur
    # 2. tap → 1. tap likiditesini alır
    # 3. tap → ENTRY
    # ═══════════════════════════════════════════════════════════════
    ax1.set_title("Bullish TT3 (3 Tap Destek)", color="#26a69a", fontsize=13, pad=10)
    ax1.set_xlim(-1, 22)
    ax1.set_ylim(88, 112)

    tap_level = 94.0

    candles1 = [
        # Baslangic -- dusus
        (0, 104, 105, 103, 103.5),
        (1, 103.5, 104, 100, 100.5),
        (2, 100.5, 101, 96, 96.5),
        # 1. TAP
        (3, 96.5, 97, 94, 94.5),        # << 1. tap (low=94)
        (4, 94.5, 98, 94, 97.5),        # tepki yukari
        (5, 97.5, 102, 97, 101.5),
        (6, 101.5, 103, 100, 100.5),
        # Tekrar dusus
        (7, 100.5, 101, 97, 97.5),
        (8, 97.5, 98, 95, 95.5),
        # 2. TAP -- 1. tap'in likiditesini alir
        (9, 95.5, 96, 93.5, 94),        # << 2. tap (low=93.5, 1. tap altina indi)
        (10, 94, 98, 93.5, 97.5),       # tepki yukari
        (11, 97.5, 101, 97, 100.5),
        (12, 100.5, 102, 99, 99.5),
        # Tekrar dusus
        (13, 99.5, 100, 96, 96.5),
        (14, 96.5, 97, 94.5, 95),
        # 3. TAP -- ENTRY
        (15, 95, 95.5, 94, 94.5),       # << 3. tap (low=94)
        (16, 94.5, 95, 93.8, 94.8),     # << ENTRY bolgesi
        # Reaksiyon yukari
        (17, 94.8, 99, 94.5, 98.5),
        (18, 98.5, 103, 98, 102.5),
        (19, 102.5, 107, 102, 106.5),
        (20, 106.5, 109, 106, 108.5),
    ]
    for c in candles1:
        draw_candle(ax1, *c)

    # Tap seviyesi zone
    ax1.add_patch(mpatches.FancyBboxPatch(
        (2, tap_level - 0.5), 16, 1.0,
        boxstyle="round,pad=0.1", fc="#26a69a", ec="#26a69a", alpha=0.15, lw=1))
    ax1.plot([2, 18], [tap_level, tap_level], color="#26a69a", lw=1.5, ls="--", alpha=0.7)

    # Tap numaralari
    ax1.text(3, 92.5, "1. TAP", color="#42a5f5", fontsize=9, fontweight="bold", ha="center")
    ax1.annotate("", xy=(3, 93.5), xytext=(3, 92.8),
                 arrowprops=dict(arrowstyle="->", color="#42a5f5", lw=1.5))

    ax1.text(9, 92, "2. TAP\n(likidite aldi)", color="#ff9800", fontsize=9, fontweight="bold", ha="center")
    ax1.annotate("", xy=(9, 93), xytext=(9, 92.5),
                 arrowprops=dict(arrowstyle="->", color="#ff9800", lw=1.5))

    ax1.text(15.5, 92, "3. TAP\n→ ENTRY", color="#ffeb3b", fontsize=10, fontweight="bold", ha="center")
    ax1.annotate("", xy=(15.5, 93.5), xytext=(15.5, 92.5),
                 arrowprops=dict(arrowstyle="->", color="#ffeb3b", lw=2))

    # 2. tap likidite gosterimi
    ax1.plot([3, 9], [94, 94], color="#ff9800", lw=0.8, ls=":", alpha=0.5)
    ax1.text(6, 93.2, "likidite", color="#ff9800", fontsize=7, ha="center", alpha=0.7)

    # Entry / SL / TP
    entry1 = 94.5
    sl1 = 93.0
    tp1 = 103.0
    tp2 = 108.0

    ax1.plot([16, 21.5], [entry1, entry1], color="#26a69a", lw=1.5, ls="--")
    ax1.text(21.7, entry1, f"Entry {entry1:.1f}", color="#26a69a", fontsize=8, fontweight="bold", va="center")
    ax1.plot([16, 21.5], [sl1, sl1], color="#ff9800", lw=1, ls=":")
    ax1.text(21.7, sl1, f"SL {sl1:.1f}", color="#ff9800", fontsize=8, va="center")
    ax1.plot([18, 21.5], [tp1, tp1], color="#42a5f5", lw=1, ls=":")
    ax1.text(21.7, tp1, f"TP1 {tp1:.0f}", color="#42a5f5", fontsize=8, va="center")
    ax1.plot([19, 21.5], [tp2, tp2], color="#ab47bc", lw=1, ls=":")
    ax1.text(21.7, tp2, f"TP2 {tp2:.0f}", color="#ab47bc", fontsize=8, va="center")

    risk1 = entry1 - sl1
    rr1 = (tp2 - entry1) / risk1
    ax1.text(1, 110.5, f"RR = {rr1:.1f}", color="#26a69a", fontsize=11, fontweight="bold",
             bbox=dict(boxstyle="round,pad=0.3", fc="#1a3a2e", ec="#26a69a", alpha=0.9))

    # ═══════════════════════════════════════════════════════════════
    # SAG: Bearish TT3 (Resistance - 3 tap at highs)
    # Fiyat ayni direnc seviyesine 3 kez dokunuyor
    # 3. tap'ta short entry
    # ═══════════════════════════════════════════════════════════════
    ax2.set_title("Bearish TT3 (3 Tap Direnc)", color="#ef5350", fontsize=13, pad=10)
    ax2.set_xlim(-1, 22)
    ax2.set_ylim(88, 112)

    tap2_level = 107.0

    candles2 = [
        # Baslangic -- yukselis
        (0, 96, 97, 95, 96.5),
        (1, 96.5, 100, 96, 99.5),
        (2, 99.5, 104, 99, 103.5),
        # 1. TAP
        (3, 103.5, 107, 103, 106.5),    # << 1. tap (high=107)
        (4, 106.5, 107.2, 103, 103.5),  # tepki asagi
        (5, 103.5, 104, 99, 99.5),
        (6, 99.5, 100, 98, 99),
        # Tekrar yukselis
        (7, 99, 103, 98.5, 102.5),
        (8, 102.5, 106, 102, 105.5),
        # 2. TAP -- 1. tap'in likiditesini alir
        (9, 105.5, 107.5, 105, 107),    # << 2. tap (high=107.5, 1. tap ustune cikti)
        (10, 107, 107.5, 103, 103.5),   # tepki asagi
        (11, 103.5, 104, 100, 100.5),
        (12, 100.5, 101, 99, 100),
        # Tekrar yukselis
        (13, 100, 104, 99.5, 103.5),
        (14, 103.5, 106, 103, 105.5),
        # 3. TAP -- ENTRY
        (15, 105.5, 107, 105, 106.5),   # << 3. tap (high=107)
        (16, 106.5, 107.2, 106, 106.8), # << ENTRY bolgesi
        # Reaksiyon asagi
        (17, 106.8, 107, 103, 103.5),
        (18, 103.5, 104, 99, 99.5),
        (19, 99.5, 100, 95, 95.5),
        (20, 95.5, 96, 92, 92.5),
    ]
    for c in candles2:
        draw_candle(ax2, *c)

    # Tap seviyesi zone
    ax2.add_patch(mpatches.FancyBboxPatch(
        (2, tap2_level - 0.5), 16, 1.0,
        boxstyle="round,pad=0.1", fc="#ef5350", ec="#ef5350", alpha=0.15, lw=1))
    ax2.plot([2, 18], [tap2_level, tap2_level], color="#ef5350", lw=1.5, ls="--", alpha=0.7)

    # Tap numaralari
    ax2.text(3, 108.5, "1. TAP", color="#42a5f5", fontsize=9, fontweight="bold", ha="center")
    ax2.annotate("", xy=(3, 107.5), xytext=(3, 108.2),
                 arrowprops=dict(arrowstyle="->", color="#42a5f5", lw=1.5))

    ax2.text(9, 109, "2. TAP\n(likidite aldi)", color="#ff9800", fontsize=9, fontweight="bold", ha="center")
    ax2.annotate("", xy=(9, 108), xytext=(9, 108.7),
                 arrowprops=dict(arrowstyle="->", color="#ff9800", lw=1.5))

    ax2.text(15.5, 109, "3. TAP\n→ ENTRY", color="#ffeb3b", fontsize=10, fontweight="bold", ha="center")
    ax2.annotate("", xy=(15.5, 107.5), xytext=(15.5, 108.7),
                 arrowprops=dict(arrowstyle="->", color="#ffeb3b", lw=2))

    # 1. tap likidite gosterimi
    ax2.plot([3, 9], [107, 107], color="#ff9800", lw=0.8, ls=":", alpha=0.5)
    ax2.text(6, 107.8, "likidite", color="#ff9800", fontsize=7, ha="center", alpha=0.7)

    # Entry / SL / TP
    entry2 = 106.8
    sl2 = 108.0
    tp2_1 = 100.0
    tp2_2 = 94.0

    ax2.plot([16, 21.5], [entry2, entry2], color="#ef5350", lw=1.5, ls="--")
    ax2.text(21.7, entry2, f"Entry {entry2:.1f}", color="#ef5350", fontsize=8, fontweight="bold", va="center")
    ax2.plot([16, 21.5], [sl2, sl2], color="#ff9800", lw=1, ls=":")
    ax2.text(21.7, sl2, f"SL {sl2:.1f}", color="#ff9800", fontsize=8, va="center")
    ax2.plot([18, 21.5], [tp2_1, tp2_1], color="#42a5f5", lw=1, ls=":")
    ax2.text(21.7, tp2_1, f"TP1 {tp2_1:.0f}", color="#42a5f5", fontsize=8, va="center")
    ax2.plot([19, 21.5], [tp2_2, tp2_2], color="#ab47bc", lw=1, ls=":")
    ax2.text(21.7, tp2_2, f"TP2 {tp2_2:.0f}", color="#ab47bc", fontsize=8, va="center")

    risk2 = sl2 - entry2
    rr2 = (entry2 - tp2_2) / risk2
    ax2.text(1, 110.5, f"RR = {rr2:.1f}", color="#ef5350", fontsize=11, fontweight="bold",
             bbox=dict(boxstyle="round,pad=0.3", fc="#3a1a1e", ec="#ef5350", alpha=0.9))

    plt.tight_layout(rect=[0, 0, 1, 0.94])
    out = os.path.join(os.path.expanduser("~"), "Desktop", "tt3_example.png")
    fig.savefig(out, dpi=150, bbox_inches="tight", facecolor=fig.get_facecolor())
    plt.close(fig)
    print(f"Saved: {out}")


if __name__ == "__main__":
    main()
