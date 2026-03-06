"""
SFP (Swing Failure Pattern) örnek grafik.
Rejection ratio filtresini görsel olarak açıklar.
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
    body_h = max(body_top - body_bot, 0.08)
    ax.plot([x, x], [l, body_bot], color=color, lw=1.3)
    ax.plot([x, x], [body_top, h], color=color, lw=1.3)
    ax.add_patch(mpatches.FancyBboxPatch(
        (x - width / 2, body_bot), width, body_h,
        boxstyle="round,pad=0.02", fc=color, ec=color, lw=1))


def main():
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(17, 9), facecolor="#1a1a2e")
    fig.suptitle("SFP (Swing Failure Pattern) — Rejection Ratio Filtresi",
                 color="white", fontsize=16, fontweight="bold", y=0.97)

    for ax in (ax1, ax2):
        ax.set_facecolor("#1a1a2e")
        ax.tick_params(colors="white", labelsize=9)
        for s in ("top", "right"):
            ax.spines[s].set_visible(False)
        for s in ("left", "bottom"):
            ax.spines[s].set_color("#555")
        ax.set_xlim(-1, 12)

    liq = 95.0  # likidite seviyesi (A bacağı low)

    # ═══════════════════════════════════════════════════════════════
    # SOL: Geçerli SFP — büyük fitil, güçlü rejection
    # B mumu: H=98, L=94, O=95.5, C=97 → fitil=1, aralık=4, ratio=%25
    # ═══════════════════════════════════════════════════════════════
    ax1.set_title("Gecerli SFP — Rejection Ratio %25", color="#26a69a", fontsize=13, pad=10)
    ax1.set_ylim(91, 103)

    left = [
        (0, 100, 101, 99.5, 99.8),
        (1, 99.8, 100.2, 98, 98.3),
        (2, 98.3, 98.5, 96.5, 96.8),
        (3, 96.8, 97, 95, 95.3),     # A bacagi — swing low = 95
        (4, 95.3, 96.5, 95.2, 96),
        (5, 96, 98, 95.8, 97.5),
        (6, 97.5, 98.2, 97, 97.8),
        (7, 95.5, 98, 94, 97),       # B bacagi (SFP) — fitil 94'e, close 97
        (8, 97, 99, 96.5, 98.5),     # reaksiyon yukari
        (9, 98.5, 100, 98, 99.5),
        (10, 99.5, 101, 99, 100.5),
    ]
    for c in left:
        draw_candle(ax1, *c)

    # Likidite seviyesi
    ax1.plot([2, 11], [liq, liq], color="#ff9800", lw=1, ls="--", alpha=0.8)
    ax1.text(11.1, liq, "Likidite = 95\n(A bacagi low)", color="#ff9800",
             fontsize=8.5, va="center")

    # A bacagi ok
    ax1.annotate("A bacagi\n(Swing Low)", xy=(3, 95), xytext=(1, 92.5),
                 color="#ff9800", fontsize=9, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#ff9800", lw=1.5), ha="center")

    # B bacagi ok
    ax1.annotate("B bacagi\n(SFP Mumu)", xy=(7, 94), xytext=(9.5, 92),
                 color="#e91e63", fontsize=9, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#e91e63", lw=1.5), ha="center")

    # B mumu degerleri
    bH, bL, bO, bC = 98, 94, 95.5, 97
    rng = bH - bL         # 4
    wick = liq - bL        # 1
    ratio = wick / rng     # 0.25

    # Fitil ötesi ok
    ax1.annotate("", xy=(7.9, bL), xytext=(7.9, liq),
                 arrowprops=dict(arrowstyle="<->", color="#e91e63", lw=2))
    ax1.text(8.5, (bL + liq) / 2, f"Fitil = {wick:.0f}", color="#e91e63",
             fontsize=10, fontweight="bold", va="center")

    # Toplam aralik ok
    ax1.annotate("", xy=(6.1, bL), xytext=(6.1, bH),
                 arrowprops=dict(arrowstyle="<->", color="#aaa", lw=1.5))
    ax1.text(5.3, (bL + bH) / 2, f"Aralik = {rng:.0f}", color="#aaa",
             fontsize=10, va="center", ha="right")

    # Sonuc kutusu
    ax1.text(5.5, 91.5,
             f"Rejection = {wick:.0f} / {rng:.0f} = %{ratio*100:.0f}\n>= %15 -> GECERLI SFP",
             color="#26a69a", fontsize=11, fontweight="bold",
             bbox=dict(boxstyle="round,pad=0.4", fc="#1a3a2e", ec="#26a69a", alpha=0.9),
             ha="center", va="top")

    # SL ve Entry cizgileri
    sl = bL - 0.5
    ax1.plot([7, 11], [sl, sl], color="#ef5350", lw=1, ls=":", alpha=0.7)
    ax1.text(11.1, sl, f"SL = {sl:.1f}\n(fitil ucu\n- buffer)", color="#ef5350", fontsize=8, va="center")

    ax1.plot([8, 11], [bC, bC], color="#26a69a", lw=1, ls=":", alpha=0.5)
    ax1.text(11.1, bC, f"Entry = {bC:.0f}", color="#26a69a", fontsize=8, va="center")

    # ═══════════════════════════════════════════════════════════════
    # SAG: Gecersiz — kucuk fitil, buyuk govde, ratio dusuk
    # B mumu: H=99.5, L=94.7, O=99, C=95.2 → fitil=0.3, aralik=4.8, ratio=%6
    # Govde cok buyuk, seviyeyi tik kadar gecmis
    # ═══════════════════════════════════════════════════════════════
    ax2.set_title("Gecersiz — Rejection Ratio %6", color="#ef5350", fontsize=13, pad=10)
    ax2.set_ylim(91, 103)

    right = [
        (0, 100, 101, 99.5, 99.8),
        (1, 99.8, 100.2, 98, 98.3),
        (2, 98.3, 98.5, 96.5, 96.8),
        (3, 96.8, 97, 95, 95.3),       # A bacagi — swing low = 95
        (4, 95.3, 96.5, 95.2, 96),
        (5, 96, 98, 95.8, 97.5),
        (6, 97.5, 98.2, 97, 97.8),
        (7, 99, 99.5, 94.7, 95.2),     # B mumu — buyuk kirmizi govde, kucuk fitil
        (8, 95.2, 96, 94.5, 95.8),     # belirsiz hareket
        (9, 95.8, 96.2, 95, 95.5),
        (10, 95.5, 96, 94.8, 95.2),
    ]
    for c in right:
        draw_candle(ax2, *c)

    # Likidite seviyesi
    ax2.plot([2, 11], [liq, liq], color="#ff9800", lw=1, ls="--", alpha=0.8)
    ax2.text(11.1, liq, "Likidite = 95\n(A bacagi low)", color="#ff9800",
             fontsize=8.5, va="center")

    # A bacagi
    ax2.annotate("A bacagi\n(Swing Low)", xy=(3, 95), xytext=(1, 92.5),
                 color="#ff9800", fontsize=9, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#ff9800", lw=1.5), ha="center")

    # B mumu
    ax2.annotate("B mumu\n(Zayif fitil)", xy=(7, 94.7), xytext=(9.5, 92),
                 color="#ef5350", fontsize=9, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#ef5350", lw=1.5), ha="center")

    b2H, b2L = 99.5, 94.7
    rng2 = b2H - b2L       # 4.8
    wick2 = liq - b2L      # 0.3
    ratio2 = wick2 / rng2   # 0.0625

    # Fitil ok
    ax2.annotate("", xy=(7.9, b2L), xytext=(7.9, liq),
                 arrowprops=dict(arrowstyle="<->", color="#e91e63", lw=2))
    ax2.text(8.5, (b2L + liq) / 2, f"Fitil = {wick2:.1f}", color="#e91e63",
             fontsize=10, fontweight="bold", va="center")

    # Aralik ok
    ax2.annotate("", xy=(6.1, b2L), xytext=(6.1, b2H),
                 arrowprops=dict(arrowstyle="<->", color="#aaa", lw=1.5))
    ax2.text(5.3, (b2L + b2H) / 2, f"Aralik = {rng2:.1f}", color="#aaa",
             fontsize=10, va="center", ha="right")

    # Sonuc kutusu
    ax2.text(5.5, 91.5,
             f"Rejection = {wick2:.1f} / {rng2:.1f} = %{ratio2*100:.0f}\n< %15 -> GECERSIZ (sinyal yok)",
             color="#ef5350", fontsize=11, fontweight="bold",
             bbox=dict(boxstyle="round,pad=0.4", fc="#3a1a1e", ec="#ef5350", alpha=0.9),
             ha="center", va="top")

    # "Sinyal yok" etiketi
    ax2.text(9, 99, "Islem girilmez!\nHer sweep = SFP degil",
             color="#ef5350", fontsize=10, fontweight="bold",
             bbox=dict(boxstyle="round,pad=0.3", fc="#3a1a1e", ec="#ef5350", alpha=0.8),
             ha="center")

    plt.tight_layout(rect=[0, 0, 1, 0.94])

    out = os.path.join(os.path.expanduser("~"), "Desktop", "sfp_rejection_ratio.png")
    fig.savefig(out, dpi=150, bbox_inches="tight", facecolor=fig.get_facecolor())
    plt.close(fig)
    print(f"Saved: {out}")


if __name__ == "__main__":
    main()
