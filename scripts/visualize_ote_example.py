"""
OTE (Sihirli Fibo) örnek grafik.
Golden Zone (0.5-0.65) = Entry, Stop Zone (0.705-0.786) = SL
S&D confluence zorunlu.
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
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(19, 10), facecolor="#1a1a2e")
    fig.suptitle("OTE / Sihirli Fibo -- Golden Zone (0.5-0.65) + S&D Confluence",
                 color="white", fontsize=15, fontweight="bold", y=0.97)

    for ax in (ax1, ax2):
        ax.set_facecolor("#1a1a2e")
        ax.tick_params(colors="white", labelsize=9)
        for s in ("top", "right"):
            ax.spines[s].set_visible(False)
        for s in ("left", "bottom"):
            ax.spines[s].set_color("#555")

    # ═══════════════════════════════════════════════════════════════
    # SOL: Bullish OTE + OB Confluence
    # ═══════════════════════════════════════════════════════════════
    ax1.set_title("Bullish OTE + OB Confluence", color="#26a69a", fontsize=13, pad=10)
    ax1.set_xlim(-1, 19)
    ax1.set_ylim(87, 115)

    swing_low = 90.0
    swing_high = 104.0
    rng = swing_high - swing_low  # 14

    # Fib seviyeleri
    fib_50 = swing_high - rng * 0.5       # 97.0
    fib_618 = swing_high - rng * 0.618    # 95.35
    fib_65 = swing_high - rng * 0.65      # 94.90
    fib_705 = swing_high - rng * 0.705    # 94.13
    fib_786 = swing_high - rng * 0.786    # 93.00

    # Golden Zone (entry) = 0.5 - 0.65
    golden_top = fib_50      # 97.0
    golden_bot = fib_65      # 94.9

    # Stop Zone = 0.705 - 0.786
    stop_top = fib_705       # 94.13
    stop_bot = fib_786       # 93.00

    # Extensions
    ext_236 = swing_high + rng * 0.236    # 107.30
    ext_618 = swing_high + rng * 0.618    # 112.65
    ext_100 = swing_high + rng * 1.0      # 118.0

    candles = [
        (0, 93, 93.5, 90, 90.5),
        (1, 90.5, 93, 90.2, 92.5),
        (2, 92.5, 95, 92, 94.5),       # OB burada olusur (son kirmizi mum oncesi)
        (3, 94.5, 97, 94, 96.5),       # impuls yukari
        (4, 96.5, 100, 96, 99.5),
        (5, 99.5, 103, 99, 102.5),
        (6, 102.5, 104, 101, 103.5),   # swing high = 104
        (7, 103.5, 104, 101, 101.5),   # pullback
        (8, 101.5, 102, 98, 98.5),
        (9, 98.5, 99, 95.5, 96),       # golden zone'a yaklasti
        (10, 96, 96.5, 94.5, 95),      # golden zone icinde + OB ile ovrtusuyor
        (11, 95, 95.5, 94.8, 95.3),    # ENTRY noktasi - LTF reversal
        (12, 95.3, 98, 95, 97.5),      # reaksiyon yukari
        (13, 97.5, 101, 97, 100.5),
        (14, 100.5, 104, 100, 103.5),
        (15, 103.5, 107, 103, 106.5),
        (16, 106.5, 108, 106, 107.5),  # TP1 (-0.236)
    ]
    for c in candles:
        draw_candle(ax1, *c)

    # ── Fib seviyeleri ─────────────────────────────────────────
    fib_lines = [
        (swing_low, "0 (Swing Low)", "#555"),
        (fib_786, "0.786", "#ef5350"),
        (fib_705, "0.705", "#ef5350"),
        (fib_65, "0.65", "#ff9800"),
        (fib_618, "0.618", "#ff9800"),
        (fib_50, "0.5", "#ff9800"),
        (swing_high, "1 (Swing High)", "#555"),
    ]
    for level, label, color in fib_lines:
        ax1.plot([-0.5, 11], [level, level], color=color, lw=0.6, ls=":", alpha=0.5)
        ax1.text(-0.8, level, label, color=color, fontsize=7, va="center", ha="right")

    # ── Golden Zone (0.5 - 0.65) = ENTRY ──────────────────────
    ax1.add_patch(mpatches.FancyBboxPatch(
        (7, golden_bot), 11, golden_top - golden_bot,
        boxstyle="round,pad=0.2", fc="#ff9800", ec="#ff9800", alpha=0.18, lw=1.5))
    ax1.text(14, golden_top + 0.3, "ENTRY ZONE (0.5 - 0.65)",
             color="#ff9800", fontsize=9, fontweight="bold")

    # ── Stop Zone (0.705 - 0.786) = SL ────────────────────────
    ax1.add_patch(mpatches.FancyBboxPatch(
        (7, stop_bot), 11, stop_top - stop_bot,
        boxstyle="round,pad=0.2", fc="#ef5350", ec="#ef5350", alpha=0.15, lw=1.5))
    ax1.text(14, stop_bot - 0.3, "STOP ZONE (0.705 - 0.786)",
             color="#ef5350", fontsize=9, fontweight="bold", va="top")

    # ── OB zone (S&D confluence) ──────────────────────────────
    ob_top = 96.5
    ob_bot = 94.5
    ax1.add_patch(mpatches.FancyBboxPatch(
        (2, ob_bot), 10, ob_top - ob_bot,
        boxstyle="round,pad=0.2", fc="#42a5f5", ec="#42a5f5", alpha=0.15, lw=1))
    ax1.text(2.5, ob_top + 0.2, "OB (S&D Zone)", color="#42a5f5", fontsize=8)

    # Overlap vurgusu (OB + Golden Zone kesisimi)
    overlap_top = min(golden_top, ob_top)  # 96.5
    overlap_bot = max(golden_bot, ob_bot)  # 94.9
    ax1.add_patch(mpatches.FancyBboxPatch(
        (7, overlap_bot), 5, overlap_top - overlap_bot,
        boxstyle="round,pad=0.2", fc="#26a69a", ec="#26a69a", alpha=0.25, lw=2))
    ax1.annotate("CONFLUENCE\n(OB + Golden Zone)", xy=(9.5, (overlap_top + overlap_bot) / 2),
                 xytext=(14, 91), color="#26a69a", fontsize=9, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#26a69a", lw=1.5), ha="center")

    # ── Entry / SL / TP ──────────────────────────────────────
    entry = (golden_top + golden_bot) / 2  # ~95.95
    sl = stop_bot - 0.5  # 92.5
    ax1.plot([10, 18], [entry, entry], color="#26a69a", lw=1.5, ls="--", alpha=0.9)
    ax1.text(18.2, entry, f"Entry\n{entry:.1f}", color="#26a69a", fontsize=9,
             fontweight="bold", va="center")

    ax1.plot([10, 18], [sl, sl], color="#ef5350", lw=1.2, ls=":", alpha=0.8)
    ax1.text(18.2, sl, f"SL = {sl:.1f}\n(0.786 alti)", color="#ef5350", fontsize=8, va="center")

    ax1.plot([14, 18], [ext_236, ext_236], color="#42a5f5", lw=1, ls=":", alpha=0.7)
    ax1.text(18.2, ext_236, f"TP1 = {ext_236:.1f}\n(-0.236)", color="#42a5f5", fontsize=8, va="center")

    ax1.plot([15, 18], [ext_618, ext_618], color="#26a69a", lw=1, ls=":", alpha=0.5)
    ax1.text(18.2, ext_618, f"TP2 = {ext_618:.1f}\n(-0.618)", color="#26a69a", fontsize=8, va="center")

    # RR
    risk = entry - sl
    rr1 = (ext_236 - entry) / risk
    rr2 = (ext_618 - entry) / risk
    ax1.text(1, 114,
             f"Risk = {risk:.1f}  |  TP1 RR = {rr1:.1f}  |  TP2 RR = {rr2:.1f}",
             color="#26a69a", fontsize=10, fontweight="bold",
             bbox=dict(boxstyle="round,pad=0.4", fc="#1a3a2e", ec="#26a69a", alpha=0.9))

    # Swing etiketleri
    ax1.annotate("Swing Low", xy=(0, 90), xytext=(2, 88.5),
                 color="#ef5350", fontsize=8, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#ef5350", lw=1.2), ha="center")
    ax1.annotate("Swing High", xy=(6, 104), xytext=(4, 106),
                 color="#26a69a", fontsize=8, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#26a69a", lw=1.2), ha="center")

    # ═══════════════════════════════════════════════════════════════
    # SAG: OTE Confluence YOK = Islem YOK
    # ═══════════════════════════════════════════════════════════════
    ax2.set_title("OTE -- S&D Confluence YOK = Islem YOK!", color="#ef5350", fontsize=13, pad=10)
    ax2.set_xlim(-1, 19)
    ax2.set_ylim(87, 115)

    # Ayni mumlar ama OB farkli yerde (golden zone ile ortusmuyor)
    candles2 = [
        (0, 93, 93.5, 90, 90.5),
        (1, 90.5, 92, 90.2, 91.5),     # OB burada (dusuk, golden zone ile ortusmuyor)
        (2, 91.5, 95, 91, 94.5),
        (3, 94.5, 97, 94, 96.5),
        (4, 96.5, 100, 96, 99.5),
        (5, 99.5, 103, 99, 102.5),
        (6, 102.5, 104, 101, 103.5),   # swing high
        (7, 103.5, 104, 101, 101.5),
        (8, 101.5, 102, 98, 98.5),
        (9, 98.5, 99, 95.5, 96),
        (10, 96, 96.5, 94.5, 95),      # golden zone'a girmis AMA...
        (11, 95, 95.5, 94.8, 95.3),    # S&D yok burada!
        (12, 95.3, 96, 93.5, 93.8),    # STOP olmus!
        (13, 93.8, 94, 92, 92.5),      # dusus devam
        (14, 92.5, 93, 91, 91.5),
        (15, 91.5, 92, 90, 90.5),
    ]
    for c in candles2:
        draw_candle(ax2, *c)

    # Fib seviyeleri (ayni)
    for level, label, color in fib_lines:
        ax2.plot([-0.5, 11], [level, level], color=color, lw=0.6, ls=":", alpha=0.5)
        ax2.text(-0.8, level, label, color=color, fontsize=7, va="center", ha="right")

    # Golden Zone
    ax2.add_patch(mpatches.FancyBboxPatch(
        (7, golden_bot), 11, golden_top - golden_bot,
        boxstyle="round,pad=0.2", fc="#ff9800", ec="#ff9800", alpha=0.18, lw=1.5))
    ax2.text(14, golden_top + 0.3, "ENTRY ZONE (0.5 - 0.65)",
             color="#ff9800", fontsize=9, fontweight="bold")

    # Stop Zone
    ax2.add_patch(mpatches.FancyBboxPatch(
        (7, stop_bot), 11, stop_top - stop_bot,
        boxstyle="round,pad=0.2", fc="#ef5350", ec="#ef5350", alpha=0.15, lw=1.5))
    ax2.text(14, stop_bot - 0.3, "STOP ZONE (0.705 - 0.786)",
             color="#ef5350", fontsize=9, fontweight="bold", va="top")

    # OB farkli yerde (golden zone ile ortusmuyor)
    ob2_top = 92.0
    ob2_bot = 90.5
    ax2.add_patch(mpatches.FancyBboxPatch(
        (1, ob2_bot), 10, ob2_top - ob2_bot,
        boxstyle="round,pad=0.2", fc="#42a5f5", ec="#42a5f5", alpha=0.15, lw=1))
    ax2.text(1.5, ob2_top + 0.2, "OB (S&D Zone)", color="#42a5f5", fontsize=8)

    # BUYUK X isareti - islem yok
    ax2.text(9, 96, "X", color="#ef5350", fontsize=80, fontweight="bold",
             ha="center", va="center", alpha=0.3)

    # Aciklama kutusu
    ax2.text(5, 88.5,
             "Golden Zone'da S&D (OB/FVG) yok!\n"
             "OTE tek basina islem nedeni DEGIL.\n"
             "Fiyat golden zone'a girmis ama\n"
             "destek/direnc bolgesi olmadan\n"
             "islem alinmaz -> STOP!",
             color="#ef5350", fontsize=10, fontweight="bold",
             bbox=dict(boxstyle="round,pad=0.5", fc="#3a1a1e", ec="#ef5350", alpha=0.9),
             ha="center", va="top")

    # OB ile golden zone arasindaki mesafeyi goster
    ax2.annotate("", xy=(12, ob2_top), xytext=(12, golden_bot),
                 arrowprops=dict(arrowstyle="<->", color="#aaa", lw=1.5))
    ax2.text(12.5, (ob2_top + golden_bot) / 2, "Bosluk!\nOrtusme\nyok",
             color="#aaa", fontsize=8, va="center")

    plt.tight_layout(rect=[0, 0, 1, 0.94])
    out = os.path.join(os.path.expanduser("~"), "Desktop", "ote_sihirli_fibo.png")
    fig.savefig(out, dpi=150, bbox_inches="tight", facecolor=fig.get_facecolor())
    plt.close(fig)
    print(f"Saved: {out}")


if __name__ == "__main__":
    main()
