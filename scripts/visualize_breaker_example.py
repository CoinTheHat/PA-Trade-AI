"""
Breaker Block -- basit ve net gorsel.
Breaker mum = D->E bacaginda ilk trend mumundan onceki ters renk mum.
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
    fig.suptitle("Breaker Block", color="white", fontsize=16, fontweight="bold", y=0.97)

    for ax in (ax1, ax2):
        ax.set_facecolor("#1a1a2e")
        ax.tick_params(colors="white", labelsize=9)
        for s in ("top", "right"):
            ax.spines[s].set_visible(False)
        for s in ("left", "bottom"):
            ax.spines[s].set_color("#555")
        ax.set_xticks([])

    # ═══════════════════════════════════════════════════════════════
    # SOL: Bearish Breaker (referans gorsele benzer)
    # C(tepe) -> D(dip) -> E(higher high) -> MSS asagi
    # Breaker = D->E yukselisinde ilk YESIL mumdan onceki KIRMIZI mum
    # ═══════════════════════════════════════════════════════════════
    ax1.set_title("Bearish Breaker Block", color="#ef5350", fontsize=13, pad=10)
    ax1.set_xlim(-1, 21)
    ax1.set_ylim(88, 114)

    candles1 = [
        # C = Swing High = 110
        (0, 109, 110, 108.5, 109.5),
        (1, 109.5, 110, 107, 107.5),
        (2, 107.5, 108, 105, 105.5),
        (3, 105.5, 106, 103, 103.5),
        (4, 103.5, 104, 100, 100.5),
        # D = Swing Low = 93
        (5, 100.5, 101, 95, 95.5),
        (6, 95.5, 96, 93, 93.5),    # D bolgesi (dip)
        # ── D→E yukselisi: son KIRMIZI mum = BREAKER ──
        (7, 94, 94.5, 93, 93.5),    # << BREAKER MUM (kirmizi O=94>C=93.5)
        (8, 93.5, 97, 93.2, 96.5),  # ilk YESIL mum (yukselis basliyor)
        (9, 96.5, 100, 96, 99.5),
        (10, 99.5, 103, 99, 102.5),
        (11, 102.5, 106, 102, 105.5),
        # E = Higher High = 111 (> C=110)
        (12, 105.5, 111, 105, 110.5),
        # MSS: Tek impulsive mumda D'yi (93) kirar
        (13, 110.5, 111, 106, 106.5),
        (14, 106.5, 107, 101, 101.5),
        (15, 101.5, 102, 92, 92.5),  # << MSS! close=92.5 < D=93
        # Retest
        (16, 92.5, 95, 92, 94.5),
        (17, 94.5, 94.8, 93.2, 94),  # << ENTRY (breaker retest)
        (18, 94, 94.5, 90, 90.5),    # reaksiyon asagi
        (19, 90.5, 91, 88.5, 89),
    ]
    for c in candles1:
        draw_candle(ax1, *c)

    # Breaker zone (kirmizi mumun zone'u: H=94.5, L=93)
    brk_top = 94.5
    brk_bot = 93.0
    ax1.add_patch(mpatches.FancyBboxPatch(
        (7, brk_bot), 12, brk_top - brk_bot,
        boxstyle="round,pad=0.15", fc="#ef5350", ec="#ef5350", alpha=0.18, lw=1.5))
    ax1.text(13, brk_top + 0.3, "BREAKER ZONE (direnc)", color="#ef5350",
             fontsize=9, fontweight="bold")

    # Breaker mum isareti
    ax1.annotate("BREAKER MUM\n(son kirmizi,\nilk yesilden once)",
                 xy=(7, 93.8), xytext=(3, 97),
                 color="#ff9800", fontsize=8.5, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#ff9800", lw=2), ha="center")

    # C, D, E etiketleri
    ax1.text(0, 110.5, "C", color="white", fontsize=12, fontweight="bold", ha="center")
    ax1.text(6.5, 92, "D", color="white", fontsize=12, fontweight="bold", ha="center")
    ax1.text(12, 111.5, "E", color="white", fontsize=12, fontweight="bold", ha="center")
    ax1.text(0, 111.3, "(Swing High)", color="#aaa", fontsize=7, ha="center")
    ax1.text(6.5, 91.2, "(Swing Low)", color="#aaa", fontsize=7, ha="center")
    ax1.text(12, 112.3, "(Higher High)", color="#26a69a", fontsize=7, ha="center")

    # D→E bacagi ok
    ax1.annotate("", xy=(12, 109), xytext=(7, 94.5),
                 arrowprops=dict(arrowstyle="->", color="#26a69a", lw=1.5, ls="--"))
    ax1.text(10, 101, "D→E\nyukselis", color="#26a69a", fontsize=7.5, ha="center", alpha=0.7)

    # MSS ok
    ax1.annotate("MSS!\n(impulsive)", xy=(15, 92.5), xytext=(18, 96),
                 color="#ffeb3b", fontsize=10, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#ffeb3b", lw=2), ha="center")

    # D seviyesi cizgisi
    ax1.plot([-0.5, 16], [93, 93], color="#555", lw=0.8, ls=":", alpha=0.5)
    ax1.text(-0.8, 93, "D=93", color="#555", fontsize=7, va="center", ha="right")

    # Entry / SL / TP
    entry = (brk_top + brk_bot) / 2
    sl = brk_top + 0.8
    tp1 = 90

    ax1.plot([17, 20], [entry, entry], color="#ef5350", lw=1.5, ls="--")
    ax1.text(20.2, entry, f"Entry {entry:.1f}", color="#ef5350", fontsize=8, fontweight="bold", va="center")
    ax1.plot([17, 20], [sl, sl], color="#ff9800", lw=1, ls=":")
    ax1.text(20.2, sl, f"SL {sl:.1f}", color="#ff9800", fontsize=8, va="center")
    ax1.plot([18, 20], [tp1, tp1], color="#42a5f5", lw=1, ls=":")
    ax1.text(20.2, tp1, f"TP {tp1}", color="#42a5f5", fontsize=8, va="center")

    risk = sl - entry
    rr = (entry - tp1) / risk
    ax1.text(1, 113, f"RR = {rr:.1f}", color="#ef5350", fontsize=11, fontweight="bold",
             bbox=dict(boxstyle="round,pad=0.3", fc="#3a1a1e", ec="#ef5350", alpha=0.9))

    # ═══════════════════════════════════════════════════════════════
    # SAG: Bullish Breaker
    # C(dip) -> D(tepe) -> E(lower low) -> MSS yukari
    # Breaker = D->E dususunde ilk KIRMIZI mumdan onceki YESIL mum
    # ═══════════════════════════════════════════════════════════════
    ax2.set_title("Bullish Breaker Block", color="#26a69a", fontsize=13, pad=10)
    ax2.set_xlim(-1, 21)
    ax2.set_ylim(88, 114)

    candles2 = [
        # C = Swing Low = 91
        (0, 92, 92.5, 91, 91.5),
        (1, 91.5, 94, 91, 93.5),
        (2, 93.5, 96, 93, 95.5),
        (3, 95.5, 99, 95, 98.5),
        (4, 98.5, 102, 98, 101.5),
        (5, 101.5, 105, 101, 104.5),
        # D = Swing High = 108
        (6, 104.5, 108, 104, 107.5),
        # ── D→E dususu: son YESIL mum = BREAKER ──
        (7, 106.5, 108, 106, 107.5),  # << BREAKER MUM (yesil O=106.5<C=107.5)
        (8, 107.5, 108, 103, 103.5),  # ilk KIRMIZI mum (dusus basliyor)
        (9, 103.5, 104, 100, 100.5),
        (10, 100.5, 101, 97, 97.5),
        (11, 97.5, 98, 94, 94.5),
        # E = Lower Low = 90 (< C=91)
        (12, 94.5, 95, 90, 90.5),
        # MSS: Tek impulsive mumda D'yi (108) kirar
        (13, 90.5, 94, 90, 93.5),
        (14, 93.5, 98, 93, 97.5),
        (15, 97.5, 109, 97, 108.5),   # << MSS! close=108.5 > D=108
        # Retest
        (16, 108.5, 109, 106.5, 107),
        (17, 107, 107.5, 106.5, 107.2), # << ENTRY (breaker retest)
        (18, 107.2, 111, 107, 110.5),   # reaksiyon yukari
        (19, 110.5, 113, 110, 112.5),
    ]
    for c in candles2:
        draw_candle(ax2, *c)

    # Breaker zone (yesil mumun zone'u: H=108, L=106.5)
    brk2_top = 108
    brk2_bot = 106.5
    ax2.add_patch(mpatches.FancyBboxPatch(
        (7, brk2_bot), 12, brk2_top - brk2_bot,
        boxstyle="round,pad=0.15", fc="#26a69a", ec="#26a69a", alpha=0.18, lw=1.5))
    ax2.text(13, brk2_bot - 0.3, "BREAKER ZONE (destek)", color="#26a69a",
             fontsize=9, fontweight="bold", va="top")

    # Breaker mum isareti
    ax2.annotate("BREAKER MUM\n(son yesil,\nilk kirmizidan once)",
                 xy=(7, 107), xytext=(3, 103),
                 color="#ff9800", fontsize=8.5, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#ff9800", lw=2), ha="center")

    # C, D, E etiketleri
    ax2.text(0, 90.2, "C", color="white", fontsize=12, fontweight="bold", ha="center")
    ax2.text(6, 108.8, "D", color="white", fontsize=12, fontweight="bold", ha="center")
    ax2.text(12, 89.2, "E", color="white", fontsize=12, fontweight="bold", ha="center")
    ax2.text(0, 89.3, "(Swing Low)", color="#aaa", fontsize=7, ha="center")
    ax2.text(6, 109.5, "(Swing High)", color="#aaa", fontsize=7, ha="center")
    ax2.text(12, 88.4, "(Lower Low)", color="#ef5350", fontsize=7, ha="center")

    # D→E bacagi ok
    ax2.annotate("", xy=(12, 91), xytext=(7, 106.5),
                 arrowprops=dict(arrowstyle="->", color="#ef5350", lw=1.5, ls="--"))
    ax2.text(10, 99, "D→E\ndusus", color="#ef5350", fontsize=7.5, ha="center", alpha=0.7)

    # MSS ok
    ax2.annotate("MSS!\n(impulsive)", xy=(15, 108.5), xytext=(18, 104),
                 color="#ffeb3b", fontsize=10, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#ffeb3b", lw=2), ha="center")

    # D seviyesi cizgisi
    ax2.plot([-0.5, 16], [108, 108], color="#555", lw=0.8, ls=":", alpha=0.5)
    ax2.text(-0.8, 108, "D=108", color="#555", fontsize=7, va="center", ha="right")

    # Entry / SL / TP
    entry2 = (brk2_top + brk2_bot) / 2
    sl2 = brk2_bot - 0.8
    tp1_2 = 112

    ax2.plot([17, 20], [entry2, entry2], color="#26a69a", lw=1.5, ls="--")
    ax2.text(20.2, entry2, f"Entry {entry2:.1f}", color="#26a69a", fontsize=8, fontweight="bold", va="center")
    ax2.plot([17, 20], [sl2, sl2], color="#ff9800", lw=1, ls=":")
    ax2.text(20.2, sl2, f"SL {sl2:.1f}", color="#ff9800", fontsize=8, va="center")
    ax2.plot([18, 20], [tp1_2, tp1_2], color="#42a5f5", lw=1, ls=":")
    ax2.text(20.2, tp1_2, f"TP {tp1_2}", color="#42a5f5", fontsize=8, va="center")

    risk2 = entry2 - sl2
    rr2 = (tp1_2 - entry2) / risk2
    ax2.text(1, 113, f"RR = {rr2:.1f}", color="#26a69a", fontsize=11, fontweight="bold",
             bbox=dict(boxstyle="round,pad=0.3", fc="#1a3a2e", ec="#26a69a", alpha=0.9))

    plt.tight_layout(rect=[0, 0, 1, 0.94])
    out = os.path.join(os.path.expanduser("~"), "Desktop", "breaker_block_example.png")
    fig.savefig(out, dpi=150, bbox_inches="tight", facecolor=fig.get_facecolor())
    plt.close(fig)
    print(f"Saved: {out}")


if __name__ == "__main__":
    main()
