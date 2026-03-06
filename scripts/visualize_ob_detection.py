"""
Order Block Detection -- Alfa Crypto.
Bullish OB: impulsif yukari hareketin basindaki son RED mum (swing low civari)
Bearish OB: impulsif asagi hareketin basindaki son GREEN mum (swing high civari)
MSB = Market Structure Break ile confirm edilir.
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
    fig.suptitle("Order Block -- Alfa Crypto", color="white",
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
    # SOL: Bullish OB
    # Swing High → drop → dip (reversal) → impulsif rally → MSB
    # OB = dipteki son RED mum (impulsif rally baslamadan once)
    # ═══════════════════════════════════════════════════════════════
    ax1.set_title("Bullish Order Block (Demand)", color="#26a69a", fontsize=13, pad=10)
    ax1.set_xlim(-1, 24)
    ax1.set_ylim(88, 116)

    candles1 = [
        # Yukselis
        (0, 104, 105, 103, 104.5),
        (1, 104.5, 108, 104, 107.5),
        # Swing High olusur
        (2, 107.5, 110, 107, 109.5),
        (3, 109.5, 111, 109, 110.5),    # << Swing High = 111
        # Dusus
        (4, 110.5, 111, 107, 107.5),
        (5, 107.5, 108, 104, 104.5),
        (6, 104.5, 105, 101, 101.5),
        (7, 101.5, 102, 98, 98.5),
        # Dip -- reversal noktasi
        (8, 98.5, 99, 95, 95.5),
        (9, 95.5, 96, 93, 93.5),        # << Son RED mum = OB!
        # Impulsif rally (hepsi GREEN -- OB'den MSB'ye)
        (10, 93.5, 98, 93, 97.5),       # << Impulsif baslangiç
        (11, 97.5, 102, 97, 101.5),
        (12, 101.5, 107, 101, 106.5),
        (13, 106.5, 112, 106, 111.5),   # << MSB! close > Swing High (111)
        # Devam
        (14, 111.5, 114, 111, 113.5),
        # Pullback OB'ye
        (15, 113.5, 114, 109, 109.5),
        (16, 109.5, 110, 104, 104.5),
        (17, 104.5, 105, 96, 96.5),
        (18, 96.5, 97, 94, 94.5),       # << OB zone'a dokundu
        # Reaksiyon yukari
        (19, 94.5, 100, 94, 99.5),
        (20, 99.5, 105, 99, 104.5),
        (21, 104.5, 110, 104, 109.5),
    ]
    for c in candles1:
        draw_candle(ax1, *c)

    # Swing High seviyesi
    ax1.plot([2, 14], [111, 111], color="#555", lw=0.8, ls=":", alpha=0.5)
    ax1.text(3, 112, "Swing High", color="white", fontsize=9, fontweight="bold", ha="center")

    # OB candle highlight (candle 9: high=96, low=93)
    ax1.add_patch(mpatches.FancyBboxPatch(
        (8.7, 93), 0.6, 3,
        boxstyle="round,pad=0.1", fc="#26a69a", ec="#26a69a", alpha=0.35, lw=2))

    # OB zone projection
    ax1.add_patch(mpatches.FancyBboxPatch(
        (9.5, 93), 13, 3,
        boxstyle="round,pad=0.1", fc="#26a69a", ec="#26a69a", alpha=0.1, lw=1))
    ax1.text(9, 92, "Bu-OB", color="#26a69a", fontsize=12, fontweight="bold", ha="center")

    # OB annotation
    ax1.annotate("Son RED mum\n= Bullish OB\n(impulsif hareket oncesi)",
                 xy=(9, 93.5), xytext=(2, 90),
                 color="#ffeb3b", fontsize=8, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#ffeb3b", lw=2), ha="center")

    # Impulsif hareket gostergesi
    ax1.annotate("",
                 xy=(13, 111.5), xytext=(10, 97.5),
                 arrowprops=dict(arrowstyle="->", color="#26a69a", lw=3, alpha=0.4))
    ax1.text(11, 103, "Impulsif\nRally", color="#26a69a", fontsize=8, fontweight="bold",
             ha="center", alpha=0.7)

    # MSB
    ax1.annotate("MSB\n(close > Swing High)",
                 xy=(13, 111.5), xytext=(16, 115),
                 color="#26a69a", fontsize=9, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#26a69a", lw=2), ha="center")

    # Entry / SL / TP
    entry1 = 95.0
    sl1 = 92.5
    tp1 = 111.0

    ax1.plot([18, 23.5], [entry1, entry1], color="#26a69a", lw=1.5, ls="--")
    ax1.text(23.7, entry1, f"Entry {entry1:.1f}", color="#26a69a", fontsize=8, fontweight="bold", va="center")
    ax1.plot([18, 23.5], [sl1, sl1], color="#ff9800", lw=1, ls=":")
    ax1.text(23.7, sl1, f"SL {sl1:.1f}", color="#ff9800", fontsize=8, va="center")
    ax1.plot([20, 23.5], [tp1, tp1], color="#42a5f5", lw=1, ls=":")
    ax1.text(23.7, tp1, f"TP {tp1:.0f}", color="#42a5f5", fontsize=8, va="center")

    risk1 = entry1 - sl1
    rr1 = (tp1 - entry1) / risk1
    ax1.text(0, 115, f"RR = {rr1:.1f}", color="#26a69a", fontsize=11, fontweight="bold",
             bbox=dict(boxstyle="round,pad=0.3", fc="#1a3a2e", ec="#26a69a", alpha=0.9))

    # ═══════════════════════════════════════════════════════════════
    # SAG: Bearish OB
    # Swing Low → rally → tepe (reversal) → impulsif drop → MSB
    # OB = tepedeki son GREEN mum (impulsif drop baslamadan once)
    # ═══════════════════════════════════════════════════════════════
    ax2.set_title("Bearish Order Block (Supply)", color="#ef5350", fontsize=13, pad=10)
    ax2.set_xlim(-1, 24)
    ax2.set_ylim(88, 116)

    candles2 = [
        # Dusus
        (0, 100, 101, 99, 99.5),
        (1, 99.5, 100, 96, 96.5),
        # Swing Low olusur
        (2, 96.5, 97, 93, 93.5),
        (3, 93.5, 94, 92, 92.5),        # << Swing Low = 92
        # Yukselis
        (4, 92.5, 96, 92, 95.5),
        (5, 95.5, 99, 95, 98.5),
        (6, 98.5, 102, 98, 101.5),
        (7, 101.5, 105, 101, 104.5),
        # Tepe -- reversal noktasi
        (8, 104.5, 108, 104, 107.5),
        (9, 107.5, 110, 107, 109.5),    # << Son GREEN mum = OB!
        # Impulsif drop (hepsi RED -- OB'den MSB'ye)
        (10, 109.5, 110, 105, 105.5),   # << Impulsif baslangiç
        (11, 105.5, 106, 101, 101.5),
        (12, 101.5, 102, 96, 96.5),
        (13, 96.5, 97, 91, 91.5),       # << MSB! close < Swing Low (92)
        # Devam
        (14, 91.5, 92, 89, 89.5),
        # Pullback OB'ye
        (15, 89.5, 94, 89, 93.5),
        (16, 93.5, 99, 93, 98.5),
        (17, 98.5, 105, 98, 104.5),
        (18, 104.5, 110, 104, 109.5),   # << OB zone'a dokundu
        # Reaksiyon asagi
        (19, 109.5, 110, 104, 104.5),
        (20, 104.5, 105, 98, 98.5),
        (21, 98.5, 99, 93, 93.5),
    ]
    for c in candles2:
        draw_candle(ax2, *c)

    # Swing Low seviyesi
    ax2.plot([2, 14], [92, 92], color="#555", lw=0.8, ls=":", alpha=0.5)
    ax2.text(3, 91, "Swing Low", color="white", fontsize=9, fontweight="bold", ha="center")

    # OB candle highlight (candle 9: low=107, high=110)
    ax2.add_patch(mpatches.FancyBboxPatch(
        (8.7, 107), 0.6, 3,
        boxstyle="round,pad=0.1", fc="#ef5350", ec="#ef5350", alpha=0.35, lw=2))

    # OB zone projection
    ax2.add_patch(mpatches.FancyBboxPatch(
        (9.5, 107), 13, 3,
        boxstyle="round,pad=0.1", fc="#ef5350", ec="#ef5350", alpha=0.1, lw=1))
    ax2.text(9, 111, "Be-OB", color="#ef5350", fontsize=12, fontweight="bold", ha="center")

    # OB annotation
    ax2.annotate("Son GREEN mum\n= Bearish OB\n(impulsif hareket oncesi)",
                 xy=(9, 109.5), xytext=(2, 114),
                 color="#ffeb3b", fontsize=8, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#ffeb3b", lw=2), ha="center")

    # Impulsif hareket gostergesi
    ax2.annotate("",
                 xy=(13, 91.5), xytext=(10, 105.5),
                 arrowprops=dict(arrowstyle="->", color="#ef5350", lw=3, alpha=0.4))
    ax2.text(11, 99, "Impulsif\nDrop", color="#ef5350", fontsize=8, fontweight="bold",
             ha="center", alpha=0.7)

    # MSB
    ax2.annotate("MSB\n(close < Swing Low)",
                 xy=(13, 91.5), xytext=(16, 89),
                 color="#ef5350", fontsize=9, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#ef5350", lw=2), ha="center")

    # Entry / SL / TP
    entry2 = 108.0
    sl2 = 110.5
    tp2 = 92.0

    ax2.plot([18, 23.5], [entry2, entry2], color="#ef5350", lw=1.5, ls="--")
    ax2.text(23.7, entry2, f"Entry {entry2:.1f}", color="#ef5350", fontsize=8, fontweight="bold", va="center")
    ax2.plot([18, 23.5], [sl2, sl2], color="#ff9800", lw=1, ls=":")
    ax2.text(23.7, sl2, f"SL {sl2:.1f}", color="#ff9800", fontsize=8, va="center")
    ax2.plot([20, 23.5], [tp2, tp2], color="#42a5f5", lw=1, ls=":")
    ax2.text(23.7, tp2, f"TP {tp2:.0f}", color="#42a5f5", fontsize=8, va="center")

    risk2 = sl2 - entry2
    rr2 = (entry2 - tp2) / risk2
    ax2.text(0, 115, f"RR = {rr2:.1f}", color="#ef5350", fontsize=11, fontweight="bold",
             bbox=dict(boxstyle="round,pad=0.3", fc="#3a1a1e", ec="#ef5350", alpha=0.9))

    plt.tight_layout(rect=[0, 0, 1, 0.94])
    out = os.path.join(os.path.expanduser("~"), "Desktop", "ob_detection_example.png")
    fig.savefig(out, dpi=150, bbox_inches="tight", facecolor=fig.get_facecolor())
    plt.close(fig)
    print(f"Saved: {out}")


if __name__ == "__main__":
    main()
