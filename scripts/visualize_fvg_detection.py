"""
Fair Value Gap (FVG) Detection -- Alfa Crypto.
Bullish FVG: 3 mumlu pattern — 3. mum low > 1. mum high (arada bosluk)
Bearish FVG: 3 mumlu pattern — 1. mum low > 3. mum high (arada bosluk)
FVG = orta mum (2. mum) uzerinde isaretlenir.
Mitigation = fiyat FVG zone'una geri donerse gap kapanir.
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
    fig.suptitle("Fair Value Gap (FVG) -- Alfa Crypto", color="white",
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
    # SOL: Bullish FVG
    # Candle 1 (i-2): high = FVG bottom
    # Candle 2 (i-1): orta mum (FVG burada isaretlenir)
    # Candle 3 (i):   low  = FVG top
    # Gap = candle3.low - candle1.high > 0
    # ═══════════════════════════════════════════════════════════════
    ax1.set_title("Bullish FVG (Demand Gap)", color="#26a69a", fontsize=13, pad=10)
    ax1.set_xlim(-1, 22)
    ax1.set_ylim(90, 118)

    candles1 = [
        # Yukselis oncesi
        (0, 96, 97, 95, 96.5),
        (1, 96.5, 98, 96, 97.5),
        (2, 97.5, 99, 97, 98.5),
        # FVG olusan 3 mum
        (3, 98.5, 100, 98, 99.5),        # << Candle 1 (i-2): high = 100 → FVG bottom
        (4, 99.5, 104, 99, 103.5),       # << Candle 2 (i-1): impulsif yukari (FVG burada)
        (5, 103.5, 107, 102, 106.5),     # << Candle 3 (i): low = 102 → FVG top
        # Devam yukari
        (6, 106.5, 109, 106, 108.5),
        (7, 108.5, 111, 108, 110.5),
        (8, 110.5, 112, 109, 109.5),
        # Pullback — FVG'ye donus (mitigation)
        (9, 109.5, 110, 106, 106.5),
        (10, 106.5, 107, 103, 103.5),
        (11, 103.5, 104, 101, 101.5),    # << FVG zone'a girdi (low=101 < FVG top=102)
        # FVG'den reaksiyon — bounce
        (12, 101.5, 105, 101, 104.5),    # << FVG midpoint'ten yukari dondu
        (13, 104.5, 108, 104, 107.5),
        (14, 107.5, 111, 107, 110.5),
        (15, 110.5, 114, 110, 113.5),
    ]
    for c in candles1:
        draw_candle(ax1, *c)

    # FVG zone: top=102 (candle3 low), bottom=100 (candle1 high)
    fvg_top = 102.0
    fvg_bot = 100.0
    fvg_mid = (fvg_top + fvg_bot) / 2

    # FVG zone projection
    ax1.add_patch(mpatches.FancyBboxPatch(
        (3.5, fvg_bot), 14, fvg_top - fvg_bot,
        boxstyle="round,pad=0.1", fc="#ab47bc", ec="#ab47bc", alpha=0.15, lw=1))

    # FVG highlight on 3 candles
    ax1.add_patch(mpatches.FancyBboxPatch(
        (2.5, fvg_bot), 3.5, fvg_top - fvg_bot,
        boxstyle="round,pad=0.1", fc="#ab47bc", ec="#ab47bc", alpha=0.3, lw=2))

    # Midpoint line
    ax1.plot([3.5, 17.5], [fvg_mid, fvg_mid], color="#ab47bc", lw=1, ls=":", alpha=0.6)

    # Labels
    ax1.text(6, fvg_mid - 0.3, "FVG", color="#ab47bc", fontsize=12, fontweight="bold", ha="center")

    # Candle annotations
    ax1.annotate("Candle 1 (i-2)\nhigh = FVG bottom",
                 xy=(3, 100), xytext=(0, 93),
                 color="#ffeb3b", fontsize=8, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#ffeb3b", lw=1.5), ha="center")

    ax1.annotate("Candle 2 (i-1)\nFVG burada isaretlenir",
                 xy=(4, 103.5), xytext=(1, 107),
                 color="#ffeb3b", fontsize=8, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#ffeb3b", lw=1.5), ha="center")

    ax1.annotate("Candle 3 (i)\nlow = FVG top",
                 xy=(5, 102), xytext=(8, 94),
                 color="#ffeb3b", fontsize=8, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#ffeb3b", lw=1.5), ha="center")

    # FVG top/bottom labels
    ax1.text(18, fvg_top, f"FVG top = {fvg_top:.0f}", color="#ab47bc", fontsize=8, va="center")
    ax1.text(18, fvg_bot, f"FVG bot = {fvg_bot:.0f}", color="#ab47bc", fontsize=8, va="center")
    ax1.text(18, fvg_mid, f"mid = {fvg_mid:.0f}", color="#ab47bc", fontsize=7, va="center", alpha=0.7)

    # Mitigation annotation
    ax1.annotate("Pullback FVG'ye\n(mitigation / entry zone)",
                 xy=(11, 101.5), xytext=(15, 96),
                 color="#26a69a", fontsize=8, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#26a69a", lw=1.5), ha="center")

    # Gap arrows showing the void
    ax1.annotate("", xy=(3.2, fvg_top), xytext=(3.2, fvg_bot),
                 arrowprops=dict(arrowstyle="<->", color="#ab47bc", lw=2))
    ax1.text(2.5, fvg_mid, "GAP", color="#ab47bc", fontsize=7, fontweight="bold", ha="center",
             rotation=90)

    # Info box
    ax1.text(0, 117, "Bullish FVG = candle3.low - candle1.high > 0",
             color="#26a69a", fontsize=9, fontweight="bold",
             bbox=dict(boxstyle="round,pad=0.3", fc="#1a3a2e", ec="#26a69a", alpha=0.9))

    # ═══════════════════════════════════════════════════════════════
    # SAG: Bearish FVG
    # Candle 1 (i-2): low = FVG top
    # Candle 2 (i-1): orta mum (FVG burada isaretlenir)
    # Candle 3 (i):   high = FVG bottom
    # Gap = candle1.low - candle3.high > 0
    # ═══════════════════════════════════════════════════════════════
    ax2.set_title("Bearish FVG (Supply Gap)", color="#ef5350", fontsize=13, pad=10)
    ax2.set_xlim(-1, 22)
    ax2.set_ylim(90, 118)

    candles2 = [
        # Dusus oncesi
        (0, 113, 114, 112, 113.5),
        (1, 113.5, 114, 112, 112.5),
        (2, 112.5, 113, 111, 111.5),
        # FVG olusan 3 mum
        (3, 111.5, 112, 110, 110.5),     # << Candle 1 (i-2): low = 110 → FVG top
        (4, 110.5, 111, 106, 106.5),     # << Candle 2 (i-1): impulsif asagi (FVG burada)
        (5, 106.5, 108, 103, 103.5),     # << Candle 3 (i): high = 108 → FVG bottom
        # Devam asagi
        (6, 103.5, 104, 101, 101.5),
        (7, 101.5, 102, 99, 99.5),
        (8, 99.5, 101, 99, 100.5),
        # Pullback — FVG'ye donus (mitigation)
        (9, 100.5, 104, 100, 103.5),
        (10, 103.5, 107, 103, 106.5),
        (11, 106.5, 109, 106, 108.5),    # << FVG zone'a girdi (high=109 > FVG bottom=108)
        # FVG'den reaksiyon — rejection
        (12, 108.5, 109, 105, 105.5),    # << FVG zone'dan asagi dondu
        (13, 105.5, 106, 102, 102.5),
        (14, 102.5, 103, 99, 99.5),
        (15, 99.5, 100, 96, 96.5),
    ]
    for c in candles2:
        draw_candle(ax2, *c)

    # FVG zone: top=110 (candle1 low), bottom=108 (candle3 high)
    fvg_top2 = 110.0
    fvg_bot2 = 108.0
    fvg_mid2 = (fvg_top2 + fvg_bot2) / 2

    # FVG zone projection
    ax2.add_patch(mpatches.FancyBboxPatch(
        (3.5, fvg_bot2), 14, fvg_top2 - fvg_bot2,
        boxstyle="round,pad=0.1", fc="#ab47bc", ec="#ab47bc", alpha=0.15, lw=1))

    # FVG highlight on 3 candles
    ax2.add_patch(mpatches.FancyBboxPatch(
        (2.5, fvg_bot2), 3.5, fvg_top2 - fvg_bot2,
        boxstyle="round,pad=0.1", fc="#ab47bc", ec="#ab47bc", alpha=0.3, lw=2))

    # Midpoint line
    ax2.plot([3.5, 17.5], [fvg_mid2, fvg_mid2], color="#ab47bc", lw=1, ls=":", alpha=0.6)

    # Labels
    ax2.text(6, fvg_mid2 + 0.3, "FVG", color="#ab47bc", fontsize=12, fontweight="bold", ha="center")

    # Candle annotations
    ax2.annotate("Candle 1 (i-2)\nlow = FVG top",
                 xy=(3, 110), xytext=(0, 115),
                 color="#ffeb3b", fontsize=8, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#ffeb3b", lw=1.5), ha="center")

    ax2.annotate("Candle 2 (i-1)\nFVG burada isaretlenir",
                 xy=(4, 106.5), xytext=(1, 102),
                 color="#ffeb3b", fontsize=8, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#ffeb3b", lw=1.5), ha="center")

    ax2.annotate("Candle 3 (i)\nhigh = FVG bottom",
                 xy=(5, 108), xytext=(8, 114),
                 color="#ffeb3b", fontsize=8, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#ffeb3b", lw=1.5), ha="center")

    # FVG top/bottom labels
    ax2.text(18, fvg_top2, f"FVG top = {fvg_top2:.0f}", color="#ab47bc", fontsize=8, va="center")
    ax2.text(18, fvg_bot2, f"FVG bot = {fvg_bot2:.0f}", color="#ab47bc", fontsize=8, va="center")
    ax2.text(18, fvg_mid2, f"mid = {fvg_mid2:.0f}", color="#ab47bc", fontsize=7, va="center", alpha=0.7)

    # Mitigation annotation
    ax2.annotate("Pullback FVG'ye\n(mitigation / entry zone)",
                 xy=(11, 108.5), xytext=(15, 113),
                 color="#ef5350", fontsize=8, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#ef5350", lw=1.5), ha="center")

    # Gap arrows
    ax2.annotate("", xy=(3.2, fvg_top2), xytext=(3.2, fvg_bot2),
                 arrowprops=dict(arrowstyle="<->", color="#ab47bc", lw=2))
    ax2.text(2.5, fvg_mid2, "GAP", color="#ab47bc", fontsize=7, fontweight="bold", ha="center",
             rotation=90)

    # Info box
    ax2.text(0, 117, "Bearish FVG = candle1.low - candle3.high > 0",
             color="#ef5350", fontsize=9, fontweight="bold",
             bbox=dict(boxstyle="round,pad=0.3", fc="#3a1a1e", ec="#ef5350", alpha=0.9))

    plt.tight_layout(rect=[0, 0, 1, 0.94])
    out = os.path.join(os.path.expanduser("~"), "Desktop", "fvg_detection_example.png")
    fig.savefig(out, dpi=150, bbox_inches="tight", facecolor=fig.get_facecolor())
    plt.close(fig)
    print(f"Saved: {out}")


if __name__ == "__main__":
    main()
