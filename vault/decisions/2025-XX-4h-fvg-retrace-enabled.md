---
title: 4h fvg_retrace Enabled
tags: [decision, config, timeframe]
date: 2025-XX-XX
status: active
related:
  - "[[concepts/fvg_retrace]]"
---

# 4h TF'de fvg_retrace Açıldı

> 📅 Tarih reconstructed.

## Karar

`fvg_retrace` concept'i 4h timeframe'de trade için açıldı.

## Config

```json
"_4h_trade_concepts": ["fvg_retrace"]
```

## Gerekçe

- 15m + 1h'de iyi perform ediyor, 4h'de de test edilmek istendi
- 4h setup'ları daha az ama higher-RR tendency
- Backtest desteği vardı

## Neden Sadece fvg_retrace?

- `ifvg_entry` 4h'de çok nadir (default dışı)
- `breaker_block` ve `sweep_mss` henüz 4h açılmadı — veri biriksin

## TODO

- {TODO: 4h fvg_retrace'in live perf'i nasıl? Ayrı analiz yapılmalı}
