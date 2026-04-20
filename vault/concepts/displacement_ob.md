---
title: displacement_ob concept (NEAR-MISS ONLY)
tags: [concept, strategy, nearmiss]
date: 2026-04-18
status: deprecated_as_live
related:
  - "[[decisions/2025-XX-displacement-ob-nearmiss]]"
  - "[[concepts/fvg_retrace]]"
---

# displacement_ob

> ⚠️ **NEAR-MISS ONLY** — Bu concept live trade üretmez. `config/config.json` içinde `_nearmiss_concepts` listesinde olduğu için matcher çalışsa bile sinyal `filtered_signals` tablosuna yazılır, Telegram'a gönderilmez.

Displacement candle + Order Block → displacement yönünde OB retest.

## Neden Near-Miss?

Live performans beklentinin altında kaldı. Ayrıntı: [[decisions/2025-XX-displacement-ob-nearmiss]].

Matcher hala çalışıyor çünkü:
- Near-miss outcome tracking (DB: `filtered_signals`) ileride re-enable kararı için veri biriktiriyor
- "Ne olurdu?" analizleri için outcome takibi değerli

## Base Score (eski, referans)

- 70-72 aralığı (exact değer config'de kalmış olabilir, matcher'a bakılmalı)

## Kaynak

- `config/config.json` → `_nearmiss_concepts: ["displacement_ob"]`
- `strategies/algola_entries.py` → matcher
- `scanner/market_scanner.py` → `_save_filtered_signal()` near-miss kayıt
