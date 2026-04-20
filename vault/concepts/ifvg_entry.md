---
title: ifvg_entry concept
tags: [concept, strategy, active]
date: 2026-04-18
status: active
related:
  - "[[concepts/tier_system]]"
  - "[[concepts/tp_sl_caps]]"
  - "[[decisions/2025-XX-ifvg-depth-085]]"
  - "[[entities/files/algola_entries]]"
---

# ifvg_entry

Inverted Fair Value Gap — bir FVG oluşur, sonra karşıt yönde başka bir FVG ters çevirir ("inversion"). Entry, inversion FVG'sinin içinden alınır.

## Parametreler (live, 2026-04-18)

- **Base score**: 75 (en yüksek)
- **Entry depth**: `_ifvg_entry_depth = 0.85`
- **Min inversion quality (ATR)**: `_ifvg_min_inv_quality_atr = 0.0` (her quality kabul)
- **Max SL%**: %2

## Tier Davranışı

| Tier | Koşul | Aksiyon |
|------|-------|---------|
| S | trend=0 AND !ranging | Trade |
| A | trend≥2 → eskiden Trade, şimdi **Near-miss** | Near-miss |
| C | ranging → eskiden Trade, şimdi **Near-miss** | Near-miss |

**Detay**: [[decisions/2025-XX-displacement-ob-nearmiss]] zamanında ifvg de sıkılaştırılmıştı. Sadece **S tier** live kalıyor (+ bazı legacy A).

## Live Performans

- Net PnL: **+14.1R**
- Daha selektif ama yüksek base score karşılığında iyi WR

## Hard Rejects

- `counter_trend_reject`
- `btc_conflict`
- `zone_touch_reject`
- Tier filter: A(trend≥2), C(ranging) → near-miss

## Kaynak

- `config/config.json` → `_ifvg_entry_depth`, `_ifvg_min_inv_quality_atr`
- `core/fvg_detector.py` → FVG + IFVG detection
- `strategies/algola_entries.py` → matcher
