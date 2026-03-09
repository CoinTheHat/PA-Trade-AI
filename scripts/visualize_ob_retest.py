"""
OB Retest -- ICT / Alfa Crypto style schematic.
MSB = önceki swing high/low kırılması. OB = kırılım öncesi son ters mum.

Bullish akış:
  Downtrend (HH→HL→LH→LL) → swing high seviyesi belli
  → Impulse yukarı → Swing High KIRILIR = MSB
  → OB = impulse öncesi son bearish mum
  → Pullback → OB retest → Entry

Bearish akış:
  Uptrend (LL→LH→HL→HH) → swing low seviyesi belli
  → Impulse aşağı → Swing Low KIRILIR = MSB
  → OB = impulse öncesi son bullish mum
  → Pullback → OB retest → Entry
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
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(20, 10), facecolor="#1a1a2e")
    fig.suptitle("OB Retest -- ICT / Alfa Crypto",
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
    # SOL: Bullish OB Retest
    #
    # Yapı:  High(112) → Low(97) → Lower High(107) → Lower Low(92)
    #        Swing High = 107 (LH) ← BU KIRILACAK
    #        Impulse 107'yi kırar = MSB
    #        OB = impulse öncesi son bearish mum
    # ═══════════════════════════════════════════════════════════════
    ax1.set_title("Bullish OB Retest", color="#26a69a", fontsize=14, pad=10)
    ax1.set_xlim(-1, 26)
    ax1.set_ylim(86, 120)

    # -- MSB seviyesi (bu kırılacak) --
    msb_level = 107.0

    candles1 = [
        # ── Downtrend başlangıcı ──
        (0, 115, 116, 113, 113.5),        # High bölgesi
        (1, 113.5, 114, 111, 111.5),
        # HH = 116
        (2, 111.5, 112, 108, 108.5),
        (3, 108.5, 109, 97, 97.5),        # Düşüş → Low = 97

        # ── Bounce → Lower High (bu swing high MSB seviyesi) ──
        (4, 97.5, 101, 97, 100.5),
        (5, 100.5, 105, 100, 104.5),
        (6, 104.5, 107, 104, 106.5),      # LH = 107 ← SWING HIGH (MSB seviyesi)

        # ── Düşüş devam → Lower Low ──
        (7, 106.5, 107, 103, 103.5),
        (8, 103.5, 104, 99, 99.5),
        (9, 99.5, 100, 95, 95.5),
        (10, 95.5, 96, 92, 92.5),         # LL = 92

        # ── OB = Son bearish mum (impulse öncesi) ──
        (11, 92.5, 94, 91.5, 92),         # << BEARISH OB MUM

        # ── İMPULS: büyük yeşil mumlar → 107'yi KIRAR ──
        (12, 92, 97, 91.5, 96.5),         # İmpuls 1 (büyük body)
        (13, 96.5, 102, 96, 101.5),       # İmpuls 2 (imbalance)
        (14, 101.5, 108, 101, 107.5),     # İmpuls 3 → 107 KIRILDI! = MSB
        (15, 107.5, 112, 107, 111.5),     # Devam yukarı

        # ── Pullback → OB'ye retest ──
        (16, 111.5, 112, 108, 108.5),
        (17, 108.5, 109, 104, 104.5),
        (18, 104.5, 105, 98, 98.5),
        (19, 98.5, 99, 93, 93.5),
        (20, 93.5, 94, 91.5, 92.5),       # << OB zone'a RETEST (low=91.5)
        (21, 92.5, 93, 91.5, 92.8),       # << ENTRY (OB'de tutuluyor)

        # ── Reaksiyon yukarı ──
        (22, 92.8, 98, 92.5, 97.5),
        (23, 97.5, 104, 97, 103.5),
        (24, 103.5, 112, 103, 111.5),     # TP'ye doğru
    ]
    for c in candles1:
        draw_candle(ax1, *c)

    # ── Zigzag yapı ──
    zx = [0, 3, 6, 10, 15, 20, 24]
    zy = [115, 97, 107, 92, 112, 92, 112]
    ax1.plot(zx, zy, color="#00BCD4", lw=2, ls="-", alpha=0.5, zorder=0)

    # ── Swing noktaları ──
    ax1.text(0, 116.5, "HH", color="white", fontsize=10, fontweight="bold", ha="center")
    ax1.text(3, 96, "HL", color="white", fontsize=10, fontweight="bold", ha="center")
    ax1.text(6, 108, "LH", color="#ffeb3b", fontsize=10, fontweight="bold", ha="center")
    ax1.text(10, 91, "LL", color="white", fontsize=10, fontweight="bold", ha="center")

    # ── MSB SEVİYESİ: kalın yatay çizgi ──
    ax1.plot([4, 16], [msb_level, msb_level], color="#42a5f5", lw=2.5, ls="--", alpha=0.8)
    ax1.text(4.5, msb_level + 0.8, "SWING HIGH = 107", color="#42a5f5",
             fontsize=9, fontweight="bold")

    # MSB kırılım noktası (X ile işaretle)
    ax1.annotate("MSB!\n(107 KIRILDI)",
                 xy=(14, 107.5), xytext=(17, 115),
                 color="#42a5f5", fontsize=11, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#42a5f5", lw=2.5), ha="center")

    # Kırılım noktasında daire
    ax1.plot(14, msb_level, "o", color="#42a5f5", markersize=12, alpha=0.5, zorder=5)

    # ── OB Zone ──
    ob_top = 94.0
    ob_bot = 91.5
    ax1.add_patch(mpatches.FancyBboxPatch(
        (10.5, ob_bot), 12, ob_top - ob_bot,
        boxstyle="round,pad=0.15", fc="#26a69a", ec="#26a69a", alpha=0.2, lw=2))
    ax1.text(16, ob_top + 0.5, "OB ZONE (Demand)", color="#26a69a",
             fontsize=9, fontweight="bold")

    # OB mum işareti
    ax1.annotate("OB\n(son bearish)",
                 xy=(11, 92), xytext=(8, 88),
                 color="#ff9800", fontsize=9, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#ff9800", lw=2), ha="center")

    # İmpuls oku
    ax1.annotate("IMPULS\n(imbalance)", xy=(14, 107), xytext=(10, 102),
                 color="#26a69a", fontsize=8, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#26a69a", lw=2), ha="center")

    # Retest oku
    ax1.annotate("RETEST",
                 xy=(20.5, 92), xytext=(23, 88),
                 color="#ffeb3b", fontsize=10, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#ffeb3b", lw=2), ha="center")

    # ── Entry / SL / TP ──
    entry1 = 93.0
    sl1 = 91.0
    tp1 = msb_level      # 107
    tp2 = 115.0

    ax1.plot([21, 25.5], [entry1, entry1], color="#26a69a", lw=2, ls="--")
    ax1.text(25.7, entry1, f"Entry {entry1:.0f}", color="#26a69a",
             fontsize=9, fontweight="bold", va="center")
    ax1.plot([21, 25.5], [sl1, sl1], color="#ff9800", lw=1.5, ls=":")
    ax1.text(25.7, sl1, f"SL {sl1:.0f}", color="#ff9800", fontsize=8, va="center")
    ax1.plot([23, 25.5], [tp1, tp1], color="#42a5f5", lw=1, ls="--")
    ax1.text(25.7, tp1, f"TP1 {tp1:.0f}\n(MSB)", color="#42a5f5", fontsize=8, va="center")
    ax1.plot([24, 25.5], [tp2, tp2], color="#ab47bc", lw=1, ls=":")
    ax1.text(25.7, tp2, f"TP2 {tp2:.0f}", color="#ab47bc", fontsize=8, va="center")

    risk1 = entry1 - sl1
    rr1 = (tp1 - entry1) / risk1
    rr2 = (tp2 - entry1) / risk1
    ax1.text(0.5, 119, f"Risk={risk1:.0f}  TP1 RR={rr1:.1f}  TP2 RR={rr2:.1f}",
             color="#26a69a", fontsize=10, fontweight="bold",
             bbox=dict(boxstyle="round,pad=0.3", fc="#1a3a2e", ec="#26a69a", alpha=0.9))

    # ═══════════════════════════════════════════════════════════════
    # SAĞ: Bearish OB Retest
    #
    # Yapı:  Low(88) → High(103) → Higher Low(93) → Higher High(108)
    #        Swing Low = 93 (HL) ← BU KIRILACAK
    #        Impulse 93'ü kırar = MSB
    #        OB = impulse öncesi son bullish mum
    # ═══════════════════════════════════════════════════════════════
    ax2.set_title("Bearish OB Retest", color="#ef5350", fontsize=14, pad=10)
    ax2.set_xlim(-1, 26)
    ax2.set_ylim(80, 114)

    msb_level2 = 93.0

    candles2 = [
        # ── Uptrend başlangıcı ──
        (0, 86, 87, 85, 86.5),
        (1, 86.5, 89, 86, 88.5),
        (2, 88.5, 92, 88, 91.5),
        (3, 91.5, 103, 91, 102.5),        # Yükseliş → High = 103

        # ── Pullback → Higher Low (bu swing low MSB seviyesi) ──
        (4, 102.5, 103, 99, 99.5),
        (5, 99.5, 100, 95, 95.5),
        (6, 95.5, 96, 93, 93.5),          # HL = 93 ← SWING LOW (MSB seviyesi)

        # ── Yükseliş devam → Higher High ──
        (7, 93.5, 97, 93, 96.5),
        (8, 96.5, 101, 96, 100.5),
        (9, 100.5, 105, 100, 104.5),
        (10, 104.5, 108, 104, 107.5),     # HH = 108

        # ── OB = Son bullish mum (impulse öncesi) ──
        (11, 107.5, 109, 107, 108.5),     # << BULLISH OB MUM

        # ── İMPULS: büyük kırmızı mumlar → 93'ü KIRAR ──
        (12, 108.5, 109, 104, 104.5),     # İmpuls 1
        (13, 104.5, 105, 99, 99.5),       # İmpuls 2 (imbalance)
        (14, 99.5, 100, 92, 92.5),        # İmpuls 3 → 93 KIRILDI! = MSB
        (15, 92.5, 93, 88, 88.5),         # Devam aşağı

        # ── Pullback → OB'ye retest ──
        (16, 88.5, 92, 88, 91.5),
        (17, 91.5, 96, 91, 95.5),
        (18, 95.5, 102, 95, 101.5),
        (19, 101.5, 107, 101, 106.5),
        (20, 106.5, 109, 106, 108),       # << OB zone'a RETEST
        (21, 108, 109, 107.5, 107.8),     # << ENTRY (OB'de rejection)

        # ── Reaksiyon aşağı ──
        (22, 107.8, 108, 103, 103.5),
        (23, 103.5, 104, 96, 96.5),
        (24, 96.5, 97, 88, 88.5),         # TP'ye doğru
    ]
    for c in candles2:
        draw_candle(ax2, *c)

    # ── Zigzag yapı ──
    zx2 = [0, 3, 6, 10, 15, 20, 24]
    zy2 = [86, 103, 93, 108, 88, 109, 88]
    ax2.plot(zx2, zy2, color="#00BCD4", lw=2, ls="-", alpha=0.5, zorder=0)

    # ── Swing noktaları ──
    ax2.text(0, 84.5, "LL", color="white", fontsize=10, fontweight="bold", ha="center")
    ax2.text(3, 104, "LH", color="white", fontsize=10, fontweight="bold", ha="center")
    ax2.text(6, 92, "HL", color="#ffeb3b", fontsize=10, fontweight="bold", ha="center")
    ax2.text(10, 109, "HH", color="white", fontsize=10, fontweight="bold", ha="center")

    # ── MSB SEVİYESİ: kalın yatay çizgi ──
    ax2.plot([4, 16], [msb_level2, msb_level2], color="#42a5f5", lw=2.5, ls="--", alpha=0.8)
    ax2.text(4.5, msb_level2 - 1.2, "SWING LOW = 93", color="#42a5f5",
             fontsize=9, fontweight="bold")

    # MSB kırılım noktası
    ax2.annotate("MSB!\n(93 KIRILDI)",
                 xy=(14, 92.5), xytext=(17, 85),
                 color="#42a5f5", fontsize=11, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#42a5f5", lw=2.5), ha="center")

    # Kırılım noktasında daire
    ax2.plot(14, msb_level2, "o", color="#42a5f5", markersize=12, alpha=0.5, zorder=5)

    # ── OB Zone ──
    ob2_top = 109.0
    ob2_bot = 107.0
    ax2.add_patch(mpatches.FancyBboxPatch(
        (10.5, ob2_bot), 12, ob2_top - ob2_bot,
        boxstyle="round,pad=0.15", fc="#ef5350", ec="#ef5350", alpha=0.2, lw=2))
    ax2.text(16, ob2_bot - 0.8, "OB ZONE (Supply)", color="#ef5350",
             fontsize=9, fontweight="bold", va="top")

    # OB mum işareti
    ax2.annotate("OB\n(son bullish)",
                 xy=(11, 108.5), xytext=(8, 113),
                 color="#ff9800", fontsize=9, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#ff9800", lw=2), ha="center")

    # İmpuls oku
    ax2.annotate("IMPULS\n(imbalance)", xy=(14, 93), xytext=(10, 98),
                 color="#ef5350", fontsize=8, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#ef5350", lw=2), ha="center")

    # Retest oku
    ax2.annotate("RETEST",
                 xy=(20.5, 108.5), xytext=(23, 113),
                 color="#ffeb3b", fontsize=10, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#ffeb3b", lw=2), ha="center")

    # ── Entry / SL / TP ──
    entry2 = 108.0
    sl2 = 110.0
    tp1_2 = msb_level2    # 93
    tp2_2 = 86.0

    ax2.plot([21, 25.5], [entry2, entry2], color="#ef5350", lw=2, ls="--")
    ax2.text(25.7, entry2, f"Entry {entry2:.0f}", color="#ef5350",
             fontsize=9, fontweight="bold", va="center")
    ax2.plot([21, 25.5], [sl2, sl2], color="#ff9800", lw=1.5, ls=":")
    ax2.text(25.7, sl2, f"SL {sl2:.0f}", color="#ff9800", fontsize=8, va="center")
    ax2.plot([23, 25.5], [tp1_2, tp1_2], color="#42a5f5", lw=1, ls="--")
    ax2.text(25.7, tp1_2, f"TP1 {tp1_2:.0f}\n(MSB)", color="#42a5f5", fontsize=8, va="center")
    ax2.plot([24, 25.5], [tp2_2, tp2_2], color="#ab47bc", lw=1, ls=":")
    ax2.text(25.7, tp2_2, f"TP2 {tp2_2:.0f}", color="#ab47bc", fontsize=8, va="center")

    risk2 = sl2 - entry2
    rr1_2 = (entry2 - tp1_2) / risk2
    rr2_2 = (entry2 - tp2_2) / risk2
    ax2.text(0.5, 113, f"Risk={risk2:.0f}  TP1 RR={rr1_2:.1f}  TP2 RR={rr2_2:.1f}",
             color="#ef5350", fontsize=10, fontweight="bold",
             bbox=dict(boxstyle="round,pad=0.3", fc="#3a1a1e", ec="#ef5350", alpha=0.9))

    # ── Alt bilgi kutusu ──
    info = (
        "Akış:  Trend yapısı → Swing High/Low belirlenir → İmpuls bu seviyeyi KIRAR (MSB)\n"
        "       OB = Kırılım impulsu öncesi son ters mum → Pullback → OB'ye retest = ENTRY"
    )
    fig.text(0.5, 0.01, info, color="white", fontsize=9.5, ha="center",
             va="bottom", family="monospace",
             bbox=dict(boxstyle="round,pad=0.5", fc="#1a1a2e", ec="#555", alpha=0.95))

    plt.tight_layout(rect=[0, 0.06, 1, 0.94])
    out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "visuals", "ob_retest_visual.png")
    fig.savefig(out, dpi=150, bbox_inches="tight", facecolor=fig.get_facecolor())
    plt.close(fig)
    print(f"Saved: {out}")


if __name__ == "__main__":
    main()
