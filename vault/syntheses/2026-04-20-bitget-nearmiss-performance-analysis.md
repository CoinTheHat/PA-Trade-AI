---
title: Bitget Near-Miss Performance Analysis (2032 closed samples)
tags: [synthesis, analysis, near-miss, 2026-04]
date: 2026-04-20
status: active
related:
  - "[[decisions/2026-04-20-cl-1h-trade-eligibility]]"
  - "[[concepts/tier_system]]"
  - "[[concepts/fvg_retrace]]"
  - "[[concepts/ifvg_entry]]"
  - "[[concepts/breaker_block]]"
  - "[[concepts/sweep_mss]]"
---

# Bitget Near-Miss Performans Analizi

## Kapsam

- DB: Bitget `filtered_signals` (2217 record total, 2032 closed outcomes)
- Metod: outcome (tp2_hit/sl_hit/be_exit/tp1_hit) × pnl_pct breakdown
- Hedef: pozitif performans gösteren slice'ları bul, config/kod iyileştirme fırsatları çıkar
- Script: `scripts/_analyze_bitget_nearmiss_detail.py`, `scripts/_find_high_r_slices.py`, `scripts/_slices_1h.py`

**Önemli uyarı**: Near-miss = REDDEDİLEN sinyaller. Bu kayıtlar hipotetik "taken olsaydı" sonuçlarıdır, gerçek trade değil. Negatif PnL = filter doğru çalıştığının kanıtı (kötü sinyal reject edilmiş). Pozitif PnL = filter yanlış reject etmiş olabilir (kaçırılan fırsat).

## Temel İstatistikler

- Yalnız %4 trade pnl ≥ +0.5R (2032'de 88 trade)
- **Genel ortalama**: -0.014R/trade (nötr'e yakın, filter mantıklı çalışıyor)

### Concept Performansı (tüm TF'ler)

| Concept | N | TP2 | SL | BE | Avg | Toplam |
|---------|---|-----|-----|-----|-----|--------|
| 🟢 **breaker_block** | 317 | 26 | 87 | 204 | +0.06R | **+18.52R** |
| 🔴 sweep_mss | 111 | 4 | 44 | 63 | -0.17R | -19.23R |
| 🔴 fvg_retrace | 713 | 27 | 232 | 454 | -0.08R | -57.04R |
| 🔴 displacement_ob | 285 | 10 | 137 | 138 | -0.28R | -80.34R |
| 🔴 ifvg_entry | 606 | 21 | 250 | 334 | -0.20R | **-118.81R** |

**breaker_block tek net pozitif concept.** Near-miss'te olmasına rağmen kazanan tek concept.

### Direction

| Dir | N | Avg | Toplam |
|-----|---|-----|--------|
| long | 1084 | -0.08R | -87.11R |
| **short** | 948 | -0.18R | **-169.79R** |

Short yönü 2x daha kötü.

### Concept × Direction (en kritik kırılım)

| Concept | Dir | N | Toplam |
|---------|-----|---|--------|
| 🟢 breaker_block long | 170 | **+14.20R** |
| 🟢 breaker_block short | 147 | +4.32R |
| 🔴 sweep_mss long | 65 | -4.11R |
| 🔴 fvg_retrace long | 382 | -12.45R |
| 🔴 sweep_mss short | 46 | -15.12R |
| 🔴 displacement_ob short | 125 | -37.44R |
| 🔴 ifvg_entry long | 307 | -41.85R |
| 🔴 displacement_ob long | 160 | -42.90R |
| 🔴 fvg_retrace short | 331 | -44.59R |
| 🔴 **ifvg_entry short** | 299 | **-76.96R** |

### Confirmation

| Confirmation | N | Avg | Toplam |
|-------------|---|-----|--------|
| zone_touch | 470 | -0.07R | -32.34R |
| engulfing | 632 | -0.14R | -87.87R |
| **pinbar** | 907 | -0.14R | **-130.20R** |

### Timeframe

| TF | N | Avg | Toplam |
|----|---|-----|--------|
| 🟢 **4h** | 45 | +0.01R | **+0.65R** ← tek pozitif |
| 1h | 828 | -0.13R | -107.83R |
| 🔴 **15m** | 1157 | -0.13R | **-147.72R** |

### Score Bands

| Band | N | Toplam |
|------|---|--------|
| 0-30 | 612 | -93.53R |
| 50-65 | 23 | +3.60R ← küçük örneklem |
| 65-75 | 574 | -95.30R |
| 75-85 | 645 | **-47.20R** (en iyi) |
| 85+ | 178 | -24.47R |

## Yüksek Performanslı Slice'lar (avg ≥ +0.5R, N ≥ 3)

### Pair
- **CL/USDT**: N=21, avg +0.57R, toplam +11.88R

### Concept × Pair
- breaker_block × **CL/USDT**: N=5, avg **+1.27R**
- ifvg_entry × **NVDA/USDT**: N=6, avg +0.89R
- displacement_ob × **NEAR/USDT**: N=9, avg +0.54R
- fvg_retrace × **CL/USDT**: N=9, avg +0.54R
- breaker_block × **TSLA/USDT**: N=7, avg +0.51R

### Concept × Direction × Pair
- displacement_ob long × NEAR: +1.10R (N=6)
- fvg_retrace long × TSLA: +0.83R (N=6)
- fvg_retrace short × CL: +0.74R (N=8)
- breaker_block short × LINK: +0.69R (N=12)
- breaker_block long × AVAX / TSLA / PEPE: ~+0.53R
- breaker_block short × HYPE: +0.55R (N=12)

### 1h Timeframe Specific

1h toplam -107.83R ama belirli kombinasyonlar çok güçlü:

| Slice | N | TP2 | SL | Avg | Toplam |
|-------|---|-----|-----|-----|--------|
| **CL/USDT (pair bazlı)** | 10 | **6** | **0** | **+1.27R** | +12.72R |
| breaker_block × CL | 4 | - | - | +1.52R | +6.1R |
| fvg_retrace × CL | 6 | - | - | +1.10R | +6.6R |
| **ifvg_entry × NVDA** | 6 | - | - | +0.89R | +5.4R |
| breaker_block × HYPE | 7 | - | - | +0.75R | +5.2R |
| ifvg_entry × APT | 7 | - | - | +0.75R | +5.2R |
| breaker_block × PEPE | 5 | - | - | +0.68R | +3.4R |

**1h breaker_block +14.4R toplam (tek pozitif concept).**

## Aksiyon Alınan Sonuçlar

1. ✅ **CL/USDT Bitget WL'ye eklendi** (Railway env var, kullanıcı tarafı)
2. ✅ **CL/USDT 1h trade eligibility** (commit `63af8d2`, [[decisions/2026-04-20-cl-1h-trade-eligibility]])

## Aksiyon Alınmayan Bulgular

1. **ifvg_entry short için kısıtlama** — -77R, tek başına en büyük kayıp. Near-miss zaten filter'lıyor, gerçek trade'de problem değil.
2. **pinbar confirmation penalty** — -130R, mevcut -3 penalty yetersiz. Değerlendirmek gerek.
3. **Short yönü için ayrı threshold** — long 65, short 70-75 olabilir.
4. **15m TF eleme veya threshold yükseltme** — -147R tek başına en büyük kayıp kaynağı.
5. **Score threshold 65 → 70-75** — 65-75 bandı -95R, 75-85 -47R.
6. **Pair × concept boost** (NVDA×ifvg, APT×ifvg, NEAR×displacement) — kod gerek, örneklem küçük.

**Neden uygulanmadı**: Örneklem zayıf (N=3-7), bot R=$20'a yeni scale edildi, iki değişikliği üst üste koymak karmaşa çıkarır. 2-4 hafta sonra tekrar bakılacak (veri birikince).

## BE Kuralı Araştırması

Ayrı soru: "BE olan trade'leri SL'ye kadar takip edersek ne olur?" (tier × BE retroactive analiz, 58 closed).

Bulgular:
| Tier | N | TP2% | SL% | AvgNoBE | AvgBE | Delta |
|------|---|------|-----|---------|-------|-------|
| A | 23 | 34% | 65% | +0.36R | +0.27R | **+0.09R** |
| S | 4 | 25% | 75% | +0.11R | +0.27R | -0.16R |
| B | 17 | 23% | 76% | +0.10R | +0.27R | -0.17R |
| C | 14 | 21% | 78% | +0.03R | +0.27R | -0.24R |

**Karar**: BE kuralı KALSIN. A-tier'da marjinal avantaj (+0.09R) fee ve SL taker fee'siyle eriyor. B/C/S'de BE net koruyucu. 23 örneklem istatistiksel güven zayıf.

## Sonraki İterasyon

- 2-3 hafta sonra aynı script'leri tekrar çalıştır
- Tutarlı +0.5R slice'lar için pair-specific rule'ları değerlendir
- ifvg_entry/pinbar/15m kısıtlamaları için veri bekle
