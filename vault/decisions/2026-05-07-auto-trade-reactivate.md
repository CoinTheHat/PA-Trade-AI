---
title: Auto-trade re-aktivasyon — DOT/ADA/AVAX blacklist sonrasi tam R donus
tags: [decision, 2026-05, auto-trade, regime]
date: 2026-05-07
status: active
related:
  - "[[decisions/2026-05-06-auto-trade-defensive-pause]]"
  - "[[decisions/2026-05-07-blacklist-dot-ada-avax]]"
  - "[[syntheses/2026-05-06-volatility-regime-diagnosis]]"
  - "[[decisions/2026-04-20-r20-scale-up]]"
---

# Auto-trade re-aktivasyon — DOT/ADA/AVAX blacklist sonrasi tam R donus

**Karar:** `auto_trade.enabled: false → true`. Risk parametreleri degismedi: R=$20, leverage=20x, isolated, max 10 concurrent. Defensive pause 1 gun sonra kaldirildi.

**Commit:** `58351bd` — `chore(autotrade): re-enable — DOT/ADA/AVAX blacklist sonrasi tam R donus`. Railway autodeploy.

**Onceki durum:** Defensive pause [[decisions/2026-05-06-auto-trade-defensive-pause]] (commit `4b0e6ee`, 2026-05-06). 1 gun aktif kaldi.

**Tetikleyici:** Pair-level cerrahi mudahale [[decisions/2026-05-07-blacklist-dot-ada-avax]] (commit `1b29199`) — DOT/ADA/AVAX kayip kaynagini kapatti. Kullanici onerisi: "tum botu kapatmaktansa zarar eden pariteleri devre disi birakma taraftariyim".

---

## Why — non-BL bakisinda kriterler tutuyor

Defensive pause'un tanimladi 3 kriterden ([[decisions/2026-05-06-auto-trade-defensive-pause]]):

| Kriter | Genel | Non-BL | Verdict |
|---|---|---|---|
| 7d net ≥ +1.5R | -4.19R | **+1.81R** | ✅ PASS |
| Son 5 trade'de ≥ 2 TP | 1 TP | **2 TP** (TSLA, SOL) | ✅ PASS |
| 15m near-miss WR ≥ %5 | düşük | observation only | — bizi baglamiyor (kullanici karari) |

3. kriter near-miss observation oldugu icin live trade kararini baglamiyor; pair-level filter zaten daha guclu mudahale.

### SL kayip kaynagi yapisal

`scripts/_analyze_recent_sls.py`:
- **Son 7d SL'lerin %60'i** DOT/ADA/AVAX (6/10)
- 14d %55, 30d %39
- 60d net: genel +63.85R, BL pay -7.44R, **non-BL +71.29R**

Yani bot blacklist'siz baktiginda 60 gunde +71R kazanmisti — DOT/ADA/AVAX -7.44R'lik gurultu. Defensive pause tek bir taraftan haklidi (7d -2.94R), pair-level mudahale daha temiz cozum.

---

## What changed

```diff
"auto_trade": {
-    "enabled": false,
+    "enabled": true,
    "risk_r_usdt": 20.0,    // R=$20, ramp atlandi
    "leverage": 20,
    "margin_mode": "isolated",
    "max_concurrent_positions": 10,
    "max_notional_usdt": 4000.0,
    "max_margin_usdt": 400.0
}
```

Synthesis'in onerisi R=$10 → R=$20 ramp idi. Kullanici dogrudan R=$20'da acmayi tercih etti — non-BL bakisinin uzun vadeli gucu (60d +71R) ramp'i gereksiz kildi.

---

## Acik takipler (1 hafta gozle)

1. **4h kanali (non-BL):** 30d 8 trade -1.37R, %12.5 WR. 60d +18.93R guclu ama recent zayif. Sample kucuk — blacklist sonrasi yeniden kalibre olabilir mi gor.
2. **15m entry yapisal sorun:** Synthesis "yuksek-TF zone + 15m entry blokla" onerisi su an aktif degil. Auto donduyse de bu filtre yapisi yok. 7d gozle, kanama tekrarlarsa Faz 2 ekle.
3. **Tier A bozulmasi:** 7d 8 trade 5 SL idi (cogu DOT/ADA/AVAX'tan). Blacklist sonrasi A tier'i izle.
4. **SUI sinir vakasi:** All-time +1.21R, 30d -1.46R. Henuz blacklist disinda. 1-2 hafta gozle, kotulesirse Faz 2'ye dahil.

## Geri alma protokolu

Eger non-BL'de bile kanama olursa:
- `/autotrade off` (Telegram) — anlik
- Veya `auto_trade.enabled: false` config commit
- 7d non-BL net ≥ -2R esigi: SUI'yi blacklist'e dahil et + auto'yu kapat
- 14d non-BL net ≥ -3R esigi: Faz 3 (concept-level filtre) gec
