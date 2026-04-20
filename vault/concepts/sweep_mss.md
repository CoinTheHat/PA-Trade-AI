---
title: sweep_mss concept
tags: [concept, strategy, active]
date: 2026-04-18
status: active
related:
  - "[[concepts/tier_system]]"
  - "[[concepts/tp_sl_caps]]"
---

# sweep_mss

Liquidity sweep (stop run altı/üstü) + Market Structure Shift (yapı kırılması) → entry sweep sonrası yapısal dönüş noktasında.

## Parametreler

- **Base score**: 72
- **Max SL%**: %1 (en sıkı — sweep çok yakın stop'la çalışır)
- **Active TFs**: 15m, 1h, 4h

## Özellik

- En dar SL% (%1) sayesinde RR iyi çıkar ama invalidation da hızlı
- Sweep wick'i ve MSS candle'ı kritik — yanlış tespit = yanlış sinyal

## Hard Rejects

- `counter_trend_reject`
- `btc_conflict`
- `zone_touch_reject`

## Kaynak

- `strategies/algola_entries.py` → matcher
