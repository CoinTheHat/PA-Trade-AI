"""
Supply & Demand Zone -- Alfa Crypto.
S&D = Balance (denge) bölgesi + kırılım yönü.
- Kırılım yukarı → Demand (alıcılar baskın)
- Kırılım aşağı → Supply (satıcılar baskın)

Güç kriterleri:
1. Ayrılış hızı (imbalans mumları = güçlü)
2. Bölgede geçirilen süre (kısa = güçlü)
3. Tazelik (az ziyaret = güçlü)
4. Uzaklık (fiyatı uzağa göndermek = güçlü)

Flip Zone: Demand kırılırsa Supply olur.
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
    fig, axes = plt.subplots(1, 3, figsize=(24, 9), facecolor="#1a1a2e")
    fig.suptitle("Supply & Demand Zone -- Alfa Crypto", color="white",
                 fontsize=16, fontweight="bold", y=0.97)

    for ax in axes:
        ax.set_facecolor("#1a1a2e")
        ax.tick_params(colors="white", labelsize=8)
        for s in ("top", "right"):
            ax.spines[s].set_visible(False)
        for s in ("left", "bottom"):
            ax.spines[s].set_color("#555")
        ax.set_xticks([])

    ax1, ax2, ax3 = axes

    # ═══════════════════════════════════════════════════════════════
    # 1: Demand Zone (Talep) — balance + yukari kirilim
    # ═══════════════════════════════════════════════════════════════
    ax1.set_title("Demand Zone (Talep Bolgesi)", color="#26a69a", fontsize=12, pad=10)
    ax1.set_xlim(-1, 26)
    ax1.set_ylim(90, 118)

    candles1 = [
        # Dusus
        (0, 110, 111, 108, 108.5),
        (1, 108.5, 109, 105, 105.5),
        (2, 105.5, 106, 102, 102.5),
        # Balance (denge) bolgesine giris — sikisma
        (3, 102.5, 103.5, 100, 100.5),
        (4, 100.5, 103, 100, 102.5),
        (5, 102.5, 103.5, 100.5, 101),
        (6, 101, 103, 100, 102.5),
        (7, 102.5, 103, 100.5, 101),
        # Kirilim YUKARI — imbalans mumlari (hizli ayrilma = guclu)
        (8, 101, 105, 100.5, 104.5),      # << displacement candle
        (9, 104.5, 108, 104, 107.5),      # << FVG olusur (hizli ayrilma)
        (10, 107.5, 110, 107, 109.5),
        (11, 109.5, 113, 109, 112.5),
        # Pullback — demand zone'a donus (1. ziyaret)
        (12, 112.5, 113, 109, 109.5),
        (13, 109.5, 110, 105, 105.5),
        (14, 105.5, 106, 102, 102.5),
        (15, 102.5, 103, 100.5, 101),     # << zone'a dokundu
        # Reaksiyon — bounce (demand calisiyor)
        (16, 101, 105, 100.5, 104.5),
        (17, 104.5, 108, 104, 107.5),
        (18, 107.5, 111, 107, 110.5),
        (19, 110.5, 114, 110, 113.5),
        (20, 113.5, 117, 113, 116.5),
    ]
    for c in candles1:
        draw_candle(ax1, *c)

    # Demand zone (balance bolgesi)
    zone_top = 103.5
    zone_bot = 100.0
    ax1.add_patch(mpatches.FancyBboxPatch(
        (2.5, zone_bot), 23, zone_top - zone_bot,
        boxstyle="round,pad=0.1", fc="#26a69a", ec="#26a69a", alpha=0.12, lw=1.5))
    ax1.plot([2.5, 25.5], [zone_top, zone_top], color="#26a69a", lw=1, ls="--", alpha=0.4)
    ax1.plot([2.5, 25.5], [zone_bot, zone_bot], color="#26a69a", lw=1, ls="--", alpha=0.4)

    ax1.text(5, 101.5, "BALANCE\n(denge)", color="#ffeb3b", fontsize=10, fontweight="bold",
             ha="center", alpha=0.7)
    ax1.text(5, 99, "DEMAND", color="#26a69a", fontsize=12, fontweight="bold", ha="center")

    # Kirilim oku
    ax1.annotate("Kirilim yukari\n(imbalans mumlari)",
                 xy=(9, 107.5), xytext=(13, 114),
                 color="#26a69a", fontsize=8, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#26a69a", lw=2), ha="center")

    # Ziyaret sayisi
    ax1.annotate("1. ziyaret\n(hala guclu)",
                 xy=(15, 101), xytext=(18, 96),
                 color="#ffeb3b", fontsize=8, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#ffeb3b", lw=1.5), ha="center")

    # Guc bilgisi
    ax1.text(0, 117, "Guc: Hizli ayrilma + taze (1 ziyaret)", color="#26a69a", fontsize=9,
             fontweight="bold",
             bbox=dict(boxstyle="round,pad=0.3", fc="#1a3a2e", ec="#26a69a", alpha=0.9))

    # ═══════════════════════════════════════════════════════════════
    # 2: Supply Zone (Arz) — balance + asagi kirilim + guc karsilastirmasi
    # ═══════════════════════════════════════════════════════════════
    ax2.set_title("Supply Zone (Arz Bolgesi) + Guc", color="#ef5350", fontsize=12, pad=10)
    ax2.set_xlim(-1, 26)
    ax2.set_ylim(86, 114)

    candles2 = [
        # Yukselis
        (0, 93, 95, 92, 94.5),
        (1, 94.5, 97, 94, 96.5),
        (2, 96.5, 100, 96, 99.5),
        # Balance (denge) bolgesine giris
        (3, 99.5, 103, 99, 102.5),
        (4, 102.5, 103, 100, 100.5),
        (5, 100.5, 103, 100, 102.5),
        (6, 102.5, 103.5, 100.5, 101),
        (7, 101, 103, 100, 102.5),
        # Kirilim ASAGI — imbalans mumlari (hizli ayrilma)
        (8, 102.5, 103, 99, 99.5),        # << displacement candle
        (9, 99.5, 100, 96, 96.5),         # << FVG (hizli ayrilma)
        (10, 96.5, 97, 93, 93.5),
        (11, 93.5, 94, 90, 90.5),
        # Pullback — supply zone'a donus (1. ziyaret)
        (12, 90.5, 94, 90, 93.5),
        (13, 93.5, 97, 93, 96.5),
        (14, 96.5, 100, 96, 99.5),
        (15, 99.5, 103, 99, 102.5),       # << zone'a dokundu
        # Reaksiyon — rejection (supply calisiyor)
        (16, 102.5, 103, 99, 99.5),
        # Tekrar pullback (2. ziyaret — zayifliyor)
        (17, 99.5, 102, 99, 101.5),
        (18, 101.5, 103, 101, 102.5),     # << 2. ziyaret
        # Zayif reaksiyon
        (19, 102.5, 103, 100, 100.5),
        # 3. ziyaret — zone kirilabilir
        (20, 100.5, 103, 100, 102.5),
        (21, 102.5, 104, 102, 103.5),     # << 3. ziyaret — zone zayifladi
    ]
    for c in candles2:
        draw_candle(ax2, *c)

    # Supply zone
    zone_top2 = 103.5
    zone_bot2 = 100.0
    ax2.add_patch(mpatches.FancyBboxPatch(
        (2.5, zone_bot2), 23, zone_top2 - zone_bot2,
        boxstyle="round,pad=0.1", fc="#ef5350", ec="#ef5350", alpha=0.12, lw=1.5))
    ax2.plot([2.5, 25.5], [zone_top2, zone_top2], color="#ef5350", lw=1, ls="--", alpha=0.4)
    ax2.plot([2.5, 25.5], [zone_bot2, zone_bot2], color="#ef5350", lw=1, ls="--", alpha=0.4)

    ax2.text(5, 101.5, "BALANCE\n(denge)", color="#ffeb3b", fontsize=10, fontweight="bold",
             ha="center", alpha=0.7)
    ax2.text(5, 104.5, "SUPPLY", color="#ef5350", fontsize=12, fontweight="bold", ha="center")

    # Kirilim oku
    ax2.annotate("Kirilim asagi\n(imbalans mumlari)",
                 xy=(9, 96.5), xytext=(13, 89),
                 color="#ef5350", fontsize=8, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#ef5350", lw=2), ha="center")

    # Ziyaret sayilari
    ax2.annotate("1. ziyaret\n(guclu)",
                 xy=(15, 102.5), xytext=(14, 107),
                 color="#26a69a", fontsize=7, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#26a69a", lw=1), ha="center")
    ax2.annotate("2. ziyaret\n(zayifliyor)",
                 xy=(18, 102.5), xytext=(18, 107),
                 color="#ffeb3b", fontsize=7, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#ffeb3b", lw=1), ha="center")
    ax2.annotate("3. ziyaret\n(kirilabiir!)",
                 xy=(21, 103.5), xytext=(22, 107),
                 color="#ef5350", fontsize=7, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#ef5350", lw=1), ha="center")

    # Guc skalasi
    ax2.text(0, 113, "Tazelik: 0=taze 1=guclu 2=zayif 3=kirilabiir", color="#ef5350", fontsize=8,
             fontweight="bold",
             bbox=dict(boxstyle="round,pad=0.3", fc="#3a1a1e", ec="#ef5350", alpha=0.9))

    # ═══════════════════════════════════════════════════════════════
    # 3: Flip Zone — Demand → kirilir → Supply olur
    # ═══════════════════════════════════════════════════════════════
    ax3.set_title("Flip Zone (Rol Degisimi)", color="#ab47bc", fontsize=12, pad=10)
    ax3.set_xlim(-1, 30)
    ax3.set_ylim(86, 118)

    candles3 = [
        # Dusus → balance → yukari kirilim → DEMAND
        (0, 97, 98, 95, 95.5),
        (1, 95.5, 96, 93, 93.5),
        # Balance bolgesi
        (2, 93.5, 95, 92, 94.5),
        (3, 94.5, 96, 93, 93.5),
        (4, 93.5, 95.5, 93, 95),
        (5, 95, 96, 93, 93.5),
        # Yukari kirilim → bu bolge DEMAND oldu
        (6, 93.5, 98, 93, 97.5),
        (7, 97.5, 101, 97, 100.5),
        (8, 100.5, 104, 100, 103.5),
        (9, 103.5, 107, 103, 106.5),
        # Pullback demand'e — reaksiyon (calisti)
        (10, 106.5, 107, 103, 103.5),
        (11, 103.5, 104, 99, 99.5),
        (12, 99.5, 100, 95, 95.5),
        (13, 95.5, 96, 93, 93.5),          # << demand'e dokundu
        (14, 93.5, 98, 93, 97.5),          # << bounce
        (15, 97.5, 101, 97, 100.5),
        (16, 100.5, 103, 100, 102.5),
        # KIRILIM ASAGI — demand artik SUPPLY oldu (FLIP!)
        (17, 102.5, 103, 99, 99.5),
        (18, 99.5, 100, 96, 96.5),
        (19, 96.5, 97, 92, 92.5),          # << demand kirildi!
        (20, 92.5, 93, 89, 89.5),
        (21, 89.5, 90, 87, 87.5),
        # Pullback — artik SUPPLY zone olarak calisiyor
        (22, 87.5, 91, 87, 90.5),
        (23, 90.5, 94, 90, 93.5),          # << eski demand'e donus
        # Rejection — supply olarak calisiyor
        (24, 93.5, 94, 90, 90.5),
        (25, 90.5, 91, 87, 87.5),
    ]
    for c in candles3:
        draw_candle(ax3, *c)

    # Zone: once DEMAND (yesil), sonra SUPPLY (kirmizi)
    zone_top3 = 96.0
    zone_bot3 = 93.0

    # DEMAND fazi (candle 2-13)
    ax3.add_patch(mpatches.FancyBboxPatch(
        (1.5, zone_bot3), 13, zone_top3 - zone_bot3,
        boxstyle="round,pad=0.1", fc="#26a69a", ec="#26a69a", alpha=0.12, lw=1.5))
    ax3.text(4, 97, "DEMAND", color="#26a69a", fontsize=10, fontweight="bold", ha="center")

    # FLIP noktasi
    ax3.annotate("FLIP!\nDemand → Supply",
                 xy=(19, 92.5), xytext=(17, 87),
                 color="#ab47bc", fontsize=9, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#ab47bc", lw=2), ha="center")

    # Kirilim gostergesi
    ax3.plot([14.5, 14.5], [zone_bot3, zone_top3], color="#ab47bc", lw=2, ls="-", alpha=0.5)

    # SUPPLY fazi (candle 19 sonrasi)
    ax3.add_patch(mpatches.FancyBboxPatch(
        (14.5, zone_bot3), 14, zone_top3 - zone_bot3,
        boxstyle="round,pad=0.1", fc="#ef5350", ec="#ef5350", alpha=0.12, lw=1.5))
    ax3.text(22, 97, "SUPPLY\n(flip zone)", color="#ef5350", fontsize=10, fontweight="bold", ha="center")

    # Zone cizgileri
    ax3.plot([1.5, 28.5], [zone_top3, zone_top3], color="#555", lw=1, ls="--", alpha=0.4)
    ax3.plot([1.5, 28.5], [zone_bot3, zone_bot3], color="#555", lw=1, ls="--", alpha=0.4)

    # Kirilim yukarı (demand olusum)
    ax3.annotate("Yukari kirilim\n→ DEMAND",
                 xy=(7, 97.5), xytext=(10, 107),
                 color="#26a69a", fontsize=8, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#26a69a", lw=1.5), ha="center")

    # Demand calisti
    ax3.annotate("Demand calisti\n(bounce)",
                 xy=(14, 97.5), xytext=(10, 101),
                 color="#26a69a", fontsize=7, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#26a69a", lw=1), ha="center")

    # Asagi kirilim (supply oldu)
    ax3.annotate("Asagi kirilim\n→ SUPPLY",
                 xy=(19, 92.5), xytext=(22, 89),
                 color="#ef5350", fontsize=8, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#ef5350", lw=1.5), ha="center")

    # Supply calisti (rejection)
    ax3.annotate("Supply calisti\n(rejection)",
                 xy=(23, 93.5), xytext=(26, 99),
                 color="#ef5350", fontsize=7, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#ef5350", lw=1), ha="center")

    # Info box
    ax3.text(0, 117, "Demand kirilirsa → Supply olur\nSupply kirilirsa → Demand olur",
             color="#ab47bc", fontsize=9, fontweight="bold",
             bbox=dict(boxstyle="round,pad=0.3", fc="#2a1a3e", ec="#ab47bc", alpha=0.9))

    plt.tight_layout(rect=[0, 0, 1, 0.94])
    out = os.path.join(os.path.expanduser("~"), "Desktop", "supply_demand_zones.png")
    fig.savefig(out, dpi=150, bbox_inches="tight", facecolor=fig.get_facecolor())
    plt.close(fig)
    print(f"Saved: {out}")


if __name__ == "__main__":
    main()
