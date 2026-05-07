---
title: Pariteleri devre disi birakma — DOT, ADA, AVAX blacklist
tags: [decision, 2026-05, pair-filter, regime]
date: 2026-05-07
status: active
related:
  - "[[decisions/2026-05-06-auto-trade-defensive-pause]]"
  - "[[syntheses/2026-05-06-volatility-regime-diagnosis]]"
  - "[[concepts/tier_system]]"
---

# Pariteleri devre disi birakma — DOT, ADA, AVAX blacklist

**Karar:** Iki katmanli devre disi birakma:

1. **Birincil mekanizma (etkili olan):** Railway env `PAIR_WHITELIST` env var'indan DOT/ADA/AVAX cikarildi (kullanici manuel, dashboard). WL-only mode aktif oldugu icin (`pair_fetcher.py:98`) sadece WL pair'leri taraniyor; non-WL = hic taranmiyor.
2. **Ikincil (defense-in-depth, redundant):** `pair_filter.blacklist` listesine de 3 parite eklendi (commit `1b29199`). WL boslarsa devreye girer.

`_1h_trade_combos`'tan ADA (`sweep_mss`) ve AVAX (`breaker_block`) entry'leri de temizlendi (artik scope disi pariteler icin combo gereksiz).

Mevcut WL (17 pair, 2026-05-07): `BTC, ETH, SOL, XRP, TAO, HYPE, DOGE, SUI, TSLA, BNB, LINK, BCH, APT, NVDA, NEAR, AAVE, CL`.

**Commit:** `1b29199` — `chore(pairs): blacklist DOT/ADA/AVAX — kanayan pariteleri devre disi`. Railway autodeploy.

**Yaklasim:** Auto-trade'i toptan kapatmaktansa ([[decisions/2026-05-06-auto-trade-defensive-pause]]), kanayan pariteleri cerrahi olarak devre disi birak. Bu yaklasimi kullanici onceledi: "tum botu kapatmaktansa zarar eden pariteleri devre disi birakma taraftariyim".

---

## Why — all-time live data (2026-03-13..2026-05-07)

`scripts/_analyze_pair_alltime.py` cikitisi:

| Parite | n | totR | WR | 30d R | 7d R |
|---|---|---|---|---|---|
| **DOT/USDT** | 13 | **-4.99** | **%7.7** | -4.46 | -3.00 |
| **ADA/USDT** | 7 | -1.92 | **%0** | -0.73 | -1.00 |
| **AVAX/USDT** | 6 | -0.53 | %16.7 | -3.00 | -2.00 |

### DOT — kesin kanit
13 trade, %7.7 WR, **tum pencerelerde** negatif (90d/30d/7d hepsi). En kotu konsept: `DOT × fvg_retrace × long` 5/0/3, -2.46R. Sample yeterli, regime-bagimsiz yapisal sorun.

### ADA — %0 WR alarmi
7 trade hic TP yok. Cekirdek zarar `ADA × ifvg_entry × short` 3/0/2, -1.73R. `_1h_trade_combos`'taki `sweep_mss` entry'si de calismadi (5/1/2 stats yeterli degildi).

### AVAX — regime drift
All-time -0.53R (neredeyse breakeven) ama son 30d -3.00R, son 7d -2.00R. `AVAX × fvg_retrace × short` 30d 2/0/2, -2.00R. Auto-trade donerse 7d net ≥ 0 olunca tekrar acilmali (gecici kara liste).

---

## Korunan kazananlar (referans)

Top 5 net pozitif (all-time): ETH +8.66R / XRP +8.29R / SOL +7.45R / APT +6.47R / AAVE +6.43R. Bu 5 parite tek basina **+37.30R** tasiyor — DOT+ADA+AVAX'in **-7.44R** kaybini katladi.

---

## What changed

```diff
"_1h_trade_combos": {
    ...
-   "AVAX/USDT": ["breaker_block"],
-   "ADA/USDT":  ["sweep_mss"],
    "SUI/USDT":  ["breaker_block"]
},
"pair_filter": {
    "blacklist": [
        ...
-       "TRUMP/USDT"
+       "TRUMP/USDT",
+       "DOT/USDT",
+       "ADA/USDT",
+       "AVAX/USDT"
    ],
}
```

`scanner/pair_fetcher.py:165` — clean_symbol blacklist'te ise scope disi. WL-only mode aktif degil (`whitelist` set bos), normal akis. Bu 3 pair artik hic taranmiyor: signal yok, near-miss yok, AI commentary yok.

---

## Etkilesimler

- **Auto-trade:** Zaten kapali ([[decisions/2026-05-06-auto-trade-defensive-pause]]). Bu karar yeniden actigimizda da gecerli kalir. Reactivasyon sirasinda tier filtresine ek olarak pair filter da koruyacak.
- **Filtered_signals tracking:** Bu 3 pair icin durur (scanner taramiyor). Regime degismesi 30 gun sonra blacklist revizyonu gerektirebilir → `_analyze_pair_alltime.py` ile periyodik check.
- **SUI:** All-time +1.21R ama 30d -1.46R. Sinir vakasi, **henuz blacklist degil**. 1-2 hafta gozle, son 30d hala negatifse 2. faza dahil edilebilir.

## Re-aktivasyon kriterleri (parite bazli)

Bir paritenin blacklist'ten cikmasi icin:
1. Pair regime sinyali: ait oldugu sektor/grupta (L1, meme, AI, DePIN) genel iyilesme
2. Manuel near-miss test: 14 gun signal-only modda izlenip net ≥ 0 olmali
3. Iyi konsept tespit: hangi yon/timeframe combo calisiyor, sadece o acilir (`_1h_trade_combos` tipinde)

DOT icin saglam evidence cok daha yuksek esik gerektirir — 13 trade verisi var, regime tek basina aciklamiyor.

## Onceki ilgili kararlar

- [[decisions/2026-04-28-pepe-remove-and-3bot-port]] — PEPE de benzer sebeple cikarildi (10 trade, -3.58R, %10 WR). Ayni metodoloji.
- [[decisions/2026-04-28-wl-only-mode]] — WL-only mode tasarlandi ama aktif degil. Su an blacklist akisinda calisiyoruz.
- [[decisions/2026-05-06-auto-trade-defensive-pause]] — toptan kapanma. Bu karar onun cerrahi alternatifi.
