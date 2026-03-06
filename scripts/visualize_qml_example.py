"""
QML (Quasimodo) Pattern -- Alfa Crypto.
Bullish: L → H → LL(Head) → HH(MSB) → HL(Entry = left shoulder)
Bearish: H → L → HH(Head) → LL(MSB) → LH(Entry = left shoulder)
Omuzlar neckline'a yakin, head belirgin sekilde asagi/yukari.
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
    fig.suptitle("QML (Quasimodo) Pattern -- Alfa Crypto",
                 color="white", fontsize=16, fontweight="bold", y=0.97)

    for ax in (ax1, ax2):
        ax.set_facecolor("#1a1a2e")
        ax.tick_params(colors="white", labelsize=9)
        for s in ("top", "right"):
            ax.spines[s].set_visible(False)
        for s in ("left", "bottom"):
            ax.spines[s].set_color("#555")
        ax.set_xticks([])

    # ═══════════════════════════════════════════════════════════════
    # SOL: Bullish QML
    # Omuzlar yukarda (neckline'a yakin), head asagida (belirgin)
    # L(sol omuz=100) → H(neckline=103) → LL(head=95) → HH(MSB=104) → HL(entry=100)
    # ═══════════════════════════════════════════════════════════════
    ax1.set_title("Bullish QML", color="#26a69a", fontsize=14, pad=10)
    ax1.set_xlim(-1, 20)
    ax1.set_ylim(91, 112)

    bull_candles = [
        # Dusus
        (0, 106, 107, 104, 104.5),
        (1, 104.5, 105, 102, 102.5),
        # Sol omuz (L = left shoulder) — neckline'a yakin
        (2, 102.5, 103, 100, 100.5),      # << L = 100 (sol omuz)
        (3, 100.5, 102, 100, 101.5),
        # Neckline'a yukselis (H)
        (4, 101.5, 103.5, 101, 103),       # << H = 103.5 (neckline)
        # Head'e dusus — BELIRGIN asagi
        (5, 103, 103.5, 98, 98.5),
        (6, 98.5, 99, 95, 95.5),           # << LL = Head = 95 (belirgin dip)
        # Recovery
        (7, 95.5, 99, 95, 98.5),
        (8, 98.5, 102, 98, 101.5),
        # MSB — neckline'i kirar
        (9, 101.5, 105, 101, 104.5),       # << HH = MSB = 105 (H'yi asti)
        (10, 104.5, 105, 102, 102.5),
        # Pullback — sol omuz seviyesine
        (11, 102.5, 103, 100, 100.5),
        (12, 100.5, 101, 99.5, 100),       # << HL = Entry = 100 (sol omuz)
        # Reaksiyon yukari
        (13, 100, 103, 99.5, 102.5),
        (14, 102.5, 106, 102, 105.5),
        (15, 105.5, 108, 105, 107.5),
        (16, 107.5, 110, 107, 109.5),
    ]
    for c in bull_candles:
        draw_candle(ax1, *c)

    # Zigzag (yapi)
    zx = [2, 4, 6, 9, 12]
    zy = [100, 103.5, 95, 105, 100]
    ax1.plot(zx, zy, color="#aaa", lw=2, ls="--", alpha=0.4, zorder=1)

    # Neckline
    ax1.plot([2, 14], [103.5, 103.5], color="#555", lw=1, ls=":", alpha=0.4)
    ax1.text(7.5, 104, "neckline", color="#555", fontsize=7, ha="center", alpha=0.6)

    # L (sol omuz)
    ax1.annotate("L = Sol Omuz\n(100)", xy=(2, 100), xytext=(0, 96),
                 color="#aaa", fontsize=8, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#aaa", lw=1.2), ha="center")

    # H (neckline)
    ax1.annotate("H", xy=(4, 103.5), xytext=(4, 106),
                 color="#aaa", fontsize=9, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#aaa", lw=1.2), ha="center")

    # LL = Head (belirgin asagi)
    ax1.annotate("LL = HEAD\n(95)", xy=(6, 95), xytext=(3, 92.5),
                 color="#e91e63", fontsize=10, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#e91e63", lw=2), ha="center")

    # HH = MSB
    ax1.annotate("HH = MSB\n(105)", xy=(9, 105), xytext=(7, 108),
                 color="#42a5f5", fontsize=9, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#42a5f5", lw=1.5), ha="center")

    # HL = Entry (sag omuz = sol omuz seviyesi)
    ax1.annotate("HL = ENTRY\n(Sol omuz = 100)", xy=(12, 100), xytext=(15, 96),
                 color="#26a69a", fontsize=9, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#26a69a", lw=1.5), ha="center")

    # QML entry zone
    ax1.add_patch(mpatches.FancyBboxPatch(
        (11, 99.5), 3, 1.5,
        boxstyle="round,pad=0.2", fc="#26a69a", ec="#26a69a", alpha=0.15, lw=1.5))

    # Entry / SL / TP
    entry1 = 100
    sl1 = 94.5   # head alti
    tp1 = 105    # MSB
    tp2 = 109    # DOL

    ax1.plot([12, 19.5], [entry1, entry1], color="#26a69a", lw=1.5, ls="--")
    ax1.text(19.7, entry1, f"Entry {entry1}", color="#26a69a", fontsize=8, fontweight="bold", va="center")

    ax1.plot([12, 19.5], [sl1, sl1], color="#ff9800", lw=1, ls=":")
    ax1.text(19.7, sl1, f"SL {sl1}\n(head alti)", color="#ff9800", fontsize=7, va="center")

    ax1.plot([9, 19.5], [tp1, tp1], color="#42a5f5", lw=1, ls="--")
    ax1.text(19.7, tp1, f"TP1 {tp1}\n(MSB)", color="#42a5f5", fontsize=7, va="center")

    ax1.plot([15, 19.5], [tp2, tp2], color="#42a5f5", lw=1, ls=":")
    ax1.text(19.7, tp2, f"TP2 {tp2}\n(DOL)", color="#42a5f5", fontsize=7, va="center")

    risk1 = entry1 - sl1
    rr1 = (tp1 - entry1) / risk1
    rr2 = (tp2 - entry1) / risk1
    ax1.text(0, 111, f"Risk={risk1:.1f}  TP1 RR={rr1:.1f}  TP2 RR={rr2:.1f}",
             color="#26a69a", fontsize=10, fontweight="bold",
             bbox=dict(boxstyle="round,pad=0.3", fc="#1a3a2e", ec="#26a69a", alpha=0.9))

    # ═══════════════════════════════════════════════════════════════
    # SAG: Bearish QML
    # Omuzlar asagida (neckline'a yakin), head yukarida (belirgin)
    # H(sol omuz=103) → L(neckline=100) → HH(head=108) → LL(MSB=99) → LH(entry=103)
    # ═══════════════════════════════════════════════════════════════
    ax2.set_title("Bearish QML", color="#ef5350", fontsize=14, pad=10)
    ax2.set_xlim(-1, 20)
    ax2.set_ylim(91, 112)

    bear_candles = [
        # Yukselis
        (0, 96, 98, 95.5, 97.5),
        (1, 97.5, 100, 97, 99.5),
        # Sol omuz (H = left shoulder) — neckline'a yakin
        (2, 99.5, 103.5, 99, 103),        # << H = 103.5 (sol omuz)
        (3, 103, 103.5, 101, 101.5),
        # Neckline'a dusus (L)
        (4, 101.5, 102, 99.5, 100),        # << L = 99.5 (neckline)
        # Head'e yukselis — BELIRGIN yukari
        (5, 100, 105, 99.5, 104.5),
        (6, 104.5, 108.5, 104, 108),       # << HH = Head = 108.5 (belirgin tepe)
        # Recovery asagi
        (7, 108, 108.5, 104, 104.5),
        (8, 104.5, 105, 101, 101.5),
        # MSB — neckline'i kirar
        (9, 101.5, 102, 98, 98.5),         # << LL = MSB = 98 (L'yi asti)
        (10, 98.5, 101, 98, 100.5),
        # Pullback — sol omuz seviyesine
        (11, 100.5, 103, 100, 102.5),
        (12, 102.5, 103.5, 102, 103),      # << LH = Entry = 103 (sol omuz)
        # Reaksiyon asagi
        (13, 103, 103.5, 100, 100.5),
        (14, 100.5, 101, 97, 97.5),
        (15, 97.5, 98, 94, 94.5),
        (16, 94.5, 95, 92, 92.5),
    ]
    for c in bear_candles:
        draw_candle(ax2, *c)

    # Zigzag
    zx2 = [2, 4, 6, 9, 12]
    zy2 = [103.5, 99.5, 108.5, 98, 103]
    ax2.plot(zx2, zy2, color="#aaa", lw=2, ls="--", alpha=0.4, zorder=1)

    # Neckline
    ax2.plot([2, 14], [99.5, 99.5], color="#555", lw=1, ls=":", alpha=0.4)
    ax2.text(7.5, 99, "neckline", color="#555", fontsize=7, ha="center", alpha=0.6)

    # H (sol omuz)
    ax2.annotate("H = Sol Omuz\n(103.5)", xy=(2, 103.5), xytext=(0, 107),
                 color="#aaa", fontsize=8, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#aaa", lw=1.2), ha="center")

    # L (neckline)
    ax2.annotate("L", xy=(4, 99.5), xytext=(4, 97),
                 color="#aaa", fontsize=9, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#aaa", lw=1.2), ha="center")

    # HH = Head (belirgin yukari)
    ax2.annotate("HH = HEAD\n(108.5)", xy=(6, 108.5), xytext=(3, 111),
                 color="#e91e63", fontsize=10, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#e91e63", lw=2), ha="center")

    # LL = MSB
    ax2.annotate("LL = MSB\n(98)", xy=(9, 98), xytext=(7, 95),
                 color="#42a5f5", fontsize=9, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#42a5f5", lw=1.5), ha="center")

    # LH = Entry (sag omuz = sol omuz seviyesi)
    ax2.annotate("LH = ENTRY\n(Sol omuz = 103)", xy=(12, 103), xytext=(15, 107),
                 color="#ef5350", fontsize=9, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#ef5350", lw=1.5), ha="center")

    # QML entry zone
    ax2.add_patch(mpatches.FancyBboxPatch(
        (11, 102), 3, 1.5,
        boxstyle="round,pad=0.2", fc="#ef5350", ec="#ef5350", alpha=0.15, lw=1.5))

    # Entry / SL / TP
    entry2 = 103
    sl2 = 109     # head ustu
    tp1_2 = 98    # MSB
    tp2_2 = 94    # DOL

    ax2.plot([12, 19.5], [entry2, entry2], color="#ef5350", lw=1.5, ls="--")
    ax2.text(19.7, entry2, f"Entry {entry2}", color="#ef5350", fontsize=8, fontweight="bold", va="center")

    ax2.plot([12, 19.5], [sl2, sl2], color="#ff9800", lw=1, ls=":")
    ax2.text(19.7, sl2, f"SL {sl2}\n(head ustu)", color="#ff9800", fontsize=7, va="center")

    ax2.plot([9, 19.5], [tp1_2, tp1_2], color="#42a5f5", lw=1, ls="--")
    ax2.text(19.7, tp1_2, f"TP1 {tp1_2}\n(MSB)", color="#42a5f5", fontsize=7, va="center")

    ax2.plot([15, 19.5], [tp2_2, tp2_2], color="#42a5f5", lw=1, ls=":")
    ax2.text(19.7, tp2_2, f"TP2 {tp2_2}\n(DOL)", color="#42a5f5", fontsize=7, va="center")

    risk2 = sl2 - entry2
    rr1_2 = (entry2 - tp1_2) / risk2
    rr2_2 = (entry2 - tp2_2) / risk2
    ax2.text(0, 111, f"Risk={risk2:.1f}  TP1 RR={rr1_2:.1f}  TP2 RR={rr2_2:.1f}",
             color="#ef5350", fontsize=10, fontweight="bold",
             bbox=dict(boxstyle="round,pad=0.3", fc="#3a1a1e", ec="#ef5350", alpha=0.9))

    plt.tight_layout(rect=[0, 0, 1, 0.94])
    out = os.path.join(os.path.expanduser("~"), "Desktop", "qml_pattern_example.png")
    fig.savefig(out, dpi=150, bbox_inches="tight", facecolor=fig.get_facecolor())
    plt.close(fig)
    print(f"Saved: {out}")


if __name__ == "__main__":
    main()
