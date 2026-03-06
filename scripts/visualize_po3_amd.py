"""
PO3 (Power of Three) / AMD -- Alfa Crypto.
Range sapma konseptidir:
1 = Range (konsolidasyon)
2 = Sapma (manipulation -- likidasyon, POI temas)
3 = Genişleme (expansion -- range diğer tarafına hareket)

Entry: Sapma sonrası fiyat range içine geri girdiğinde
SL: Range sınırı (sweep tarafı) — range'den çıkarsa setup bozulmuş
TP: Range'in diğer tarafı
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
    fig.suptitle("PO3 (Power of Three) -- Alfa Crypto", color="white",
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
    # SOL: Bullish PO3
    # ═══════════════════════════════════════════════════════════════
    ax1.set_title("Bullish PO3 (Sapma Asagi → Genisleme Yukari)", color="#26a69a", fontsize=12, pad=10)
    ax1.set_xlim(-1, 22)
    ax1.set_ylim(93, 116)

    box_high = 104.0
    box_low = 100.0

    candles1 = [
        # 1 — Range
        (0, 101, 103, 100.5, 102.5),
        (1, 102.5, 103.5, 101, 101.5),
        (2, 101.5, 104, 101, 103.5),
        (3, 103.5, 104, 100.5, 101),
        (4, 101, 103, 100.5, 102.5),
        (5, 102.5, 103.5, 100, 100.5),
        (6, 100.5, 104, 100, 103),
        (7, 103, 103.5, 100, 100.5),
        # 2 — Sapma aşağı
        (8, 100.5, 101, 97, 97.5),
        (9, 97.5, 98, 95.5, 96),
        (10, 96, 100.5, 95.5, 100),      # << recovery
        # 3 — Genişleme
        (11, 100, 102, 99.5, 101.5),     # << ENTRY (close > box_low)
        (12, 101.5, 104, 101, 103.5),
        (13, 103.5, 106, 103, 105.5),    # << box_high geçildi → TP
        (14, 105.5, 108, 105, 107.5),
        (15, 107.5, 110, 107, 109.5),
        (16, 109.5, 112, 109, 111.5),
    ]
    for c in candles1:
        draw_candle(ax1, *c)

    # Range box
    ax1.add_patch(mpatches.FancyBboxPatch(
        (-0.5, box_low), 8.5, box_high - box_low,
        boxstyle="round,pad=0.1", fc="#ffeb3b", ec="#ffeb3b", alpha=0.1, lw=1.5))
    ax1.plot([-0.5, 18], [box_high, box_high], color="#42a5f5", lw=1, ls="--", alpha=0.5)
    ax1.plot([-0.5, 18], [box_low, box_low], color="#42a5f5", lw=1, ls="--", alpha=0.5)
    ax1.text(3.5, 102, "1\nRANGE", color="#ffeb3b", fontsize=14, fontweight="bold", ha="center", alpha=0.7)

    # Sapma bölgesi
    ax1.add_patch(mpatches.FancyBboxPatch(
        (7.5, 95), 3.5, 5,
        boxstyle="round,pad=0.1", fc="#ef5350", ec="#ef5350", alpha=0.1, lw=1))
    ax1.text(9.2, 94, "2 SAPMA", color="#ef5350", fontsize=11, fontweight="bold", ha="center", alpha=0.7)

    # Entry / SL / TP
    entry1 = 101.0   # inside box after recovery
    sl1 = 99.5       # just below box_low (range sınırı)
    tp1 = box_high    # 104 — range diğer ucu

    ax1.annotate("ENTRY\n(range icine donus)",
                 xy=(11, 101.5), xytext=(15, 97),
                 color="#26a69a", fontsize=9, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#26a69a", lw=2), ha="center")

    ax1.plot([11, 21.5], [entry1, entry1], color="#26a69a", lw=2, ls="--")
    ax1.text(21.7, entry1, f"Entry {entry1:.1f}", color="#26a69a", fontsize=9, fontweight="bold", va="center")

    ax1.plot([11, 21.5], [sl1, sl1], color="#ff9800", lw=1.5, ls=":")
    ax1.text(21.7, sl1, f"SL {sl1:.1f}\n(range alti)", color="#ff9800", fontsize=8, va="center")

    ax1.plot([13, 21.5], [tp1, tp1], color="#42a5f5", lw=1.5, ls="--")
    ax1.text(21.7, tp1, f"TP {tp1:.0f}\n(range diger ucu)", color="#42a5f5", fontsize=8, va="center")

    # Genişleme label
    ax1.text(14, 110, "3 GENISLEME", color="#26a69a", fontsize=12, fontweight="bold", ha="center", alpha=0.7)

    risk1 = entry1 - sl1
    rr1 = (tp1 - entry1) / risk1
    ax1.text(0, 115, f"RR = {rr1:.1f}", color="#26a69a", fontsize=11, fontweight="bold",
             bbox=dict(boxstyle="round,pad=0.3", fc="#1a3a2e", ec="#26a69a", alpha=0.9))

    # ═══════════════════════════════════════════════════════════════
    # SAG: Bearish PO3
    # ═══════════════════════════════════════════════════════════════
    ax2.set_title("Bearish PO3 (Sapma Yukari → Genisleme Asagi)", color="#ef5350", fontsize=12, pad=10)
    ax2.set_xlim(-1, 22)
    ax2.set_ylim(88, 111)

    box_high2 = 104.0
    box_low2 = 100.0

    candles2 = [
        # 1 — Range
        (0, 102.5, 103, 100, 100.5),
        (1, 100.5, 103.5, 100, 103),
        (2, 103, 104, 100, 100.5),
        (3, 100.5, 103, 100, 102.5),
        (4, 102.5, 104, 101, 101.5),
        (5, 101.5, 103.5, 100.5, 103),
        (6, 103, 104, 100.5, 101),
        (7, 101, 104, 100.5, 103.5),
        # 2 — Sapma yukarı
        (8, 103.5, 107, 103, 106.5),
        (9, 106.5, 109, 106, 108.5),
        (10, 108.5, 109, 104, 104.5),    # << recovery
        # 3 — Genişleme
        (11, 104.5, 105, 102.5, 103),    # << ENTRY (close < box_high)
        (12, 103, 103.5, 100, 100.5),
        (13, 100.5, 101, 97.5, 98),      # << box_low geçildi → TP
        (14, 98, 98.5, 95.5, 96),
        (15, 96, 96.5, 93.5, 94),
        (16, 94, 94.5, 91, 91.5),
    ]
    for c in candles2:
        draw_candle(ax2, *c)

    # Range box
    ax2.add_patch(mpatches.FancyBboxPatch(
        (-0.5, box_low2), 8.5, box_high2 - box_low2,
        boxstyle="round,pad=0.1", fc="#ffeb3b", ec="#ffeb3b", alpha=0.1, lw=1.5))
    ax2.plot([-0.5, 18], [box_high2, box_high2], color="#42a5f5", lw=1, ls="--", alpha=0.5)
    ax2.plot([-0.5, 18], [box_low2, box_low2], color="#42a5f5", lw=1, ls="--", alpha=0.5)
    ax2.text(3.5, 102, "1\nRANGE", color="#ffeb3b", fontsize=14, fontweight="bold", ha="center", alpha=0.7)

    # Sapma bölgesi
    ax2.add_patch(mpatches.FancyBboxPatch(
        (7.5, 104), 3.5, 5.5,
        boxstyle="round,pad=0.1", fc="#ef5350", ec="#ef5350", alpha=0.1, lw=1))
    ax2.text(9.2, 110, "2 SAPMA", color="#ef5350", fontsize=11, fontweight="bold", ha="center", alpha=0.7)

    # Entry / SL / TP
    entry2 = 103.0   # inside box after recovery
    sl2 = 104.5      # just above box_high (range sınırı)
    tp12 = box_low2   # 100 — range diğer ucu

    ax2.annotate("ENTRY\n(range icine donus)",
                 xy=(11, 103), xytext=(15, 107),
                 color="#ef5350", fontsize=9, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#ef5350", lw=2), ha="center")

    ax2.plot([11, 21.5], [entry2, entry2], color="#ef5350", lw=2, ls="--")
    ax2.text(21.7, entry2, f"Entry {entry2:.1f}", color="#ef5350", fontsize=9, fontweight="bold", va="center")

    ax2.plot([11, 21.5], [sl2, sl2], color="#ff9800", lw=1.5, ls=":")
    ax2.text(21.7, sl2, f"SL {sl2:.1f}\n(range ustu)", color="#ff9800", fontsize=8, va="center")

    ax2.plot([13, 21.5], [tp12, tp12], color="#42a5f5", lw=1.5, ls="--")
    ax2.text(21.7, tp12, f"TP {tp12:.0f}\n(range diger ucu)", color="#42a5f5", fontsize=8, va="center")

    # Genişleme label
    ax2.text(14, 93, "3 GENISLEME", color="#ef5350", fontsize=12, fontweight="bold", ha="center", alpha=0.7)

    risk2 = sl2 - entry2
    rr12 = (entry2 - tp12) / risk2
    ax2.text(0, 110, f"RR = {rr12:.1f}", color="#ef5350", fontsize=11, fontweight="bold",
             bbox=dict(boxstyle="round,pad=0.3", fc="#3a1a1e", ec="#ef5350", alpha=0.9))

    plt.tight_layout(rect=[0, 0, 1, 0.94])
    out = os.path.join(os.path.expanduser("~"), "Desktop", "po3_amd_example.png")
    fig.savefig(out, dpi=150, bbox_inches="tight", facecolor=fig.get_facecolor())
    plt.close(fig)
    print(f"Saved: {out}")


if __name__ == "__main__":
    main()
