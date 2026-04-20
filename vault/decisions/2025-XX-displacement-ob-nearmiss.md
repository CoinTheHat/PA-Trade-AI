---
title: displacement_ob → Near-Miss Only
tags: [decision, concept-status]
date: 2025-XX-XX
status: active
related:
  - "[[concepts/displacement_ob]]"
  - "[[concepts/tier_system]]"
---

# displacement_ob Live'dan Near-Miss'e

> 📅 Tarih reconstructed.

## Karar

`displacement_ob` concept'i live sinyal üretmekten çıkarıldı, sadece near-miss (observation) olarak kaldı.

## Config

```json
"_nearmiss_concepts": ["displacement_ob"]
```

`active_concepts` listesinde kaldı — matcher hala çalışır — ama sinyal `_save_filtered_signal()` route'una gider.

## Gerekçe

- Live performans beklentinin altında
- SL oranı yüksek, WR düşük
- Ama matcher kaldırılmadı çünkü near-miss outcome takibi → "acaba re-enable etmeli miyim?" sorusu için veri biriktirmek değerli

## Aynı Dalga'daki Diğer Karar

Aynı dönem `ifvg_entry` de sıkılaştırıldı:
- Eski: S/A/C hepsi trade
- Yeni: S kesin, A(trend≥2) ve C(ranging) → near-miss

Bkz [[concepts/ifvg_entry]].

## TODO

- {TODO: kesin git tarih + kayıp performans raporu}
