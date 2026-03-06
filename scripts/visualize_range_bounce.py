"""
Range Bounce -- Alfa Crypto style.
Range high/low'dan tepki -> entry.
TP1 = midpoint (range ortasi), TP2 = karsi sinir.
Midpoint ayni zamanda destek/direnc gibi calisir.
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
    fig.suptitle("Range Bounce -- Alfa Crypto", color="white",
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
    # SOL: Range Low'dan Long
    # Fiyat range icinde saliniyor, range low'a gelince tepki aliyor
    # TP1 = midpoint, TP2 = range high
    # ═══════════════════════════════════════════════════════════════
    ax1.set_title("Range Low → Long", color="#26a69a", fontsize=13, pad=10)
    ax1.set_xlim(-1, 22)
    ax1.set_ylim(88, 114)

    r_top = 108.0
    r_low = 94.0
    midpoint = (r_top + r_low) / 2  # 101

    candles1 = [
        # Range olusumu
        (0, 100, 102, 99, 101.5),
        (1, 101.5, 107, 101, 106.5),    # range high'a dokunu
        (2, 106.5, 108, 105, 105.5),    # tepki
        (3, 105.5, 106, 103, 103.5),
        (4, 103.5, 104, 100, 100.5),
        (5, 100.5, 101, 94.5, 95),      # range low'a dokunu → tepki
        (6, 95, 99, 94.5, 98.5),        # bounce
        (7, 98.5, 103, 98, 102.5),
        (8, 102.5, 107.5, 102, 107),    # range high'a dokunu
        (9, 107, 108, 104, 104.5),      # tepki asagi
        (10, 104.5, 105, 101, 101.5),
        (11, 101.5, 102, 95, 95.5),     # range low'a dokunu → tepki
        (12, 95.5, 99, 95, 98.5),
        (13, 98.5, 103, 98, 102.5),
        (14, 102.5, 108, 102, 107.5),   # range high'a dokunu
        # Dusus -- range low'a entry gelis
        (15, 107.5, 108, 105, 105.5),
        (16, 105.5, 106, 101, 101.5),   # midpoint'ten gecis
        (17, 101.5, 102, 95, 95.5),     # range low'a 3. dokunu
        # ENTRY: range low'da tepki
        (18, 95.5, 96, 94, 95),         # << range low'da taban mumu
        (19, 95, 99, 94.5, 98.5),       # << ENTRY bounce basladi
        (20, 98.5, 103, 98, 102.5),     # yukselis → midpoint'e dogru
    ]
    for c in candles1:
        draw_candle(ax1, *c)

    # Range High zone (pembe)
    ax1.add_patch(mpatches.FancyBboxPatch(
        (-0.5, r_top - 1.5), 21, 1.5,
        boxstyle="round,pad=0.1", fc="#ef5350", ec="#ef5350", alpha=0.15, lw=1))

    # Range Low zone (yesil)
    ax1.add_patch(mpatches.FancyBboxPatch(
        (-0.5, r_low), 21, 1.5,
        boxstyle="round,pad=0.1", fc="#26a69a", ec="#26a69a", alpha=0.15, lw=1))

    # Range High cizgisi
    ax1.plot([-0.5, 21], [r_top, r_top], color="#ef5350", lw=1.5, ls="--", alpha=0.7)
    ax1.text(-0.8, r_top, "Range High", color="#ef5350", fontsize=8, va="center", ha="right")

    # Range Low cizgisi
    ax1.plot([-0.5, 21], [r_low, r_low], color="#26a69a", lw=1.5, ls="--", alpha=0.7)
    ax1.text(-0.8, r_low, "Range Low", color="#26a69a", fontsize=8, va="center", ha="right")

    # Midpoint (destek/direnc)
    ax1.plot([-0.5, 21], [midpoint, midpoint], color="#ffeb3b", lw=1.2, ls=":", alpha=0.7)
    ax1.text(-0.8, midpoint, "Midpoint", color="#ffeb3b", fontsize=8, va="center", ha="right")

    # Range high tepki oklari (kirmizi asagi)
    for x_pos in [2, 9, 15]:
        ax1.annotate("", xy=(x_pos, r_top - 2), xytext=(x_pos, r_top),
                     arrowprops=dict(arrowstyle="->", color="#ef5350", lw=1.5))

    # Range low tepki oklari (yesil yukari)
    for x_pos in [5, 11, 17]:
        ax1.annotate("", xy=(x_pos + 1, r_low + 3), xytext=(x_pos + 1, r_low),
                     arrowprops=dict(arrowstyle="->", color="#26a69a", lw=1.5))

    # Entry annotation
    ax1.annotate("LONG ENTRY\n(Range Low'da\ntepki)",
                 xy=(19, 96), xytext=(15, 90),
                 color="#26a69a", fontsize=9, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#26a69a", lw=2), ha="center")

    # Entry / SL / TP
    entry1 = 95.0
    sl1 = r_low - 1.5  # 92.5
    tp1_1 = midpoint    # 101
    tp1_2 = r_top       # 108

    ax1.plot([19, 21.5], [entry1, entry1], color="#26a69a", lw=1.5, ls="--")
    ax1.text(21.7, entry1, f"Entry {entry1:.0f}", color="#26a69a", fontsize=8, fontweight="bold", va="center")
    ax1.plot([18, 21.5], [sl1, sl1], color="#ff9800", lw=1, ls=":")
    ax1.text(21.7, sl1, f"SL {sl1:.1f}", color="#ff9800", fontsize=8, va="center")

    # TP1 ok (midpoint'e)
    ax1.annotate("", xy=(20, tp1_1 - 0.5), xytext=(20, entry1 + 0.5),
                 arrowprops=dict(arrowstyle="->", color="#42a5f5", lw=2, ls="--"))
    ax1.text(21.7, tp1_1, f"TP1 {tp1_1:.0f}", color="#42a5f5", fontsize=8, fontweight="bold", va="center")

    # TP2 ok (range high'a) - daha uzakta
    ax1.text(21.7, tp1_2, f"TP2 {tp1_2:.0f}", color="#ab47bc", fontsize=8, fontweight="bold", va="center")

    risk1 = entry1 - sl1
    rr1 = (tp1_2 - entry1) / risk1
    ax1.text(1, 112, f"RR = {rr1:.1f}", color="#26a69a", fontsize=11, fontweight="bold",
             bbox=dict(boxstyle="round,pad=0.3", fc="#1a3a2e", ec="#26a69a", alpha=0.9))

    # ═══════════════════════════════════════════════════════════════
    # SAG: Range High'dan Short
    # Range high'a gelince tepki → short entry
    # TP1 = midpoint, TP2 = range low
    # ═══════════════════════════════════════════════════════════════
    ax2.set_title("Range High → Short", color="#ef5350", fontsize=13, pad=10)
    ax2.set_xlim(-1, 22)
    ax2.set_ylim(88, 114)

    r2_top = 108.0
    r2_low = 94.0
    mid2 = (r2_top + r2_low) / 2

    candles2 = [
        # Range olusumu
        (0, 101, 102, 99, 99.5),
        (1, 99.5, 100, 94.5, 95),       # range low'a dokunu
        (2, 95, 95.5, 94, 95.2),        # tepki
        (3, 95.2, 99, 95, 98.5),
        (4, 98.5, 103, 98, 102.5),
        (5, 102.5, 108, 102, 107.5),    # range high'a dokunu → tepki
        (6, 107.5, 108, 104, 104.5),    # rejection
        (7, 104.5, 105, 99, 99.5),
        (8, 99.5, 100, 94.5, 95),       # range low'a dokunu
        (9, 95, 99, 94.5, 98.5),        # tepki yukari
        (10, 98.5, 103, 98, 102.5),
        (11, 102.5, 107.5, 102, 107),   # range high'a dokunu → tepki
        (12, 107, 107.5, 103, 103.5),   # rejection
        (13, 103.5, 104, 95, 95.5),     # range low'a
        # Yukselis -- range high'a entry gelis
        (14, 95.5, 99, 95, 98.5),
        (15, 98.5, 103, 98, 102.5),     # midpoint'ten gecis
        (16, 102.5, 107, 102, 106.5),
        (17, 106.5, 108, 106, 107.5),   # range high'a 3. dokunu
        # ENTRY: range high'da tepki
        (18, 107.5, 108.2, 106.5, 107), # << range high'da tavan mumu
        (19, 107, 107.5, 103, 103.5),   # << ENTRY rejection basladi
        (20, 103.5, 104, 99, 99.5),     # dusus → midpoint'e dogru
    ]
    for c in candles2:
        draw_candle(ax2, *c)

    # Range High zone (pembe)
    ax2.add_patch(mpatches.FancyBboxPatch(
        (-0.5, r2_top - 1.5), 21, 1.5,
        boxstyle="round,pad=0.1", fc="#ef5350", ec="#ef5350", alpha=0.15, lw=1))

    # Range Low zone (yesil)
    ax2.add_patch(mpatches.FancyBboxPatch(
        (-0.5, r2_low), 21, 1.5,
        boxstyle="round,pad=0.1", fc="#26a69a", ec="#26a69a", alpha=0.15, lw=1))

    # Range High cizgisi
    ax2.plot([-0.5, 21], [r2_top, r2_top], color="#ef5350", lw=1.5, ls="--", alpha=0.7)
    ax2.text(-0.8, r2_top, "Range High", color="#ef5350", fontsize=8, va="center", ha="right")

    # Range Low cizgisi
    ax2.plot([-0.5, 21], [r2_low, r2_low], color="#26a69a", lw=1.5, ls="--", alpha=0.7)
    ax2.text(-0.8, r2_low, "Range Low", color="#26a69a", fontsize=8, va="center", ha="right")

    # Midpoint (destek/direnc)
    ax2.plot([-0.5, 21], [mid2, mid2], color="#ffeb3b", lw=1.2, ls=":", alpha=0.7)
    ax2.text(-0.8, mid2, "Midpoint", color="#ffeb3b", fontsize=8, va="center", ha="right")

    # Range low tepki oklari (yesil yukari)
    for x_pos in [1, 8, 13]:
        ax2.annotate("", xy=(x_pos + 1, r2_low + 3), xytext=(x_pos + 1, r2_low),
                     arrowprops=dict(arrowstyle="->", color="#26a69a", lw=1.5))

    # Range high tepki oklari (kirmizi asagi)
    for x_pos in [5, 11, 17]:
        ax2.annotate("", xy=(x_pos + 1, r2_top - 2), xytext=(x_pos + 1, r2_top),
                     arrowprops=dict(arrowstyle="->", color="#ef5350", lw=1.5))

    # Entry annotation
    ax2.annotate("SHORT ENTRY\n(Range High'da\ntepki)",
                 xy=(18, 107.5), xytext=(14, 112),
                 color="#ef5350", fontsize=9, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#ef5350", lw=2), ha="center")

    # Entry / SL / TP
    entry2 = 107.5
    sl2 = r2_top + 1.5  # 109.5
    tp2_1 = mid2         # 101
    tp2_2 = r2_low       # 94

    ax2.plot([19, 21.5], [entry2, entry2], color="#ef5350", lw=1.5, ls="--")
    ax2.text(21.7, entry2, f"Entry {entry2:.1f}", color="#ef5350", fontsize=8, fontweight="bold", va="center")
    ax2.plot([18, 21.5], [sl2, sl2], color="#ff9800", lw=1, ls=":")
    ax2.text(21.7, sl2, f"SL {sl2:.1f}", color="#ff9800", fontsize=8, va="center")

    # TP1 ok (midpoint'e)
    ax2.annotate("", xy=(20, tp2_1 + 0.5), xytext=(20, entry2 - 0.5),
                 arrowprops=dict(arrowstyle="->", color="#42a5f5", lw=2, ls="--"))
    ax2.text(21.7, tp2_1, f"TP1 {tp2_1:.0f}", color="#42a5f5", fontsize=8, fontweight="bold", va="center")

    # TP2
    ax2.text(21.7, tp2_2, f"TP2 {tp2_2:.0f}", color="#ab47bc", fontsize=8, fontweight="bold", va="center")

    risk2 = sl2 - entry2
    rr2 = (entry2 - tp2_2) / risk2
    ax2.text(1, 112, f"RR = {rr2:.1f}", color="#ef5350", fontsize=11, fontweight="bold",
             bbox=dict(boxstyle="round,pad=0.3", fc="#3a1a1e", ec="#ef5350", alpha=0.9))

    # Midpoint aciklamasi
    ax1.text(10, midpoint + 1.2, "Destek & Direnc gibi calisir",
             color="#ffeb3b", fontsize=7.5, fontstyle="italic", ha="center", alpha=0.8)
    ax2.text(10, mid2 + 1.2, "Destek & Direnc gibi calisir",
             color="#ffeb3b", fontsize=7.5, fontstyle="italic", ha="center", alpha=0.8)

    plt.tight_layout(rect=[0, 0, 1, 0.94])
    out = os.path.join(os.path.expanduser("~"), "Desktop", "range_bounce_example.png")
    fig.savefig(out, dpi=150, bbox_inches="tight", facecolor=fig.get_facecolor())
    plt.close(fig)
    print(f"Saved: {out}")


if __name__ == "__main__":
    main()
