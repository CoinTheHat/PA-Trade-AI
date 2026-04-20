---
title: breaker_block concept
tags: [concept, strategy, active]
date: 2026-04-18
status: active
related:
  - "[[concepts/tier_system]]"
  - "[[concepts/tp_sl_caps]]"
---

# breaker_block

Order block'un karşıt yöne patlaması → patlamadan önceki OB breaker olur → retest entry.

## Parametreler

- **Base score**: 70
- **Max SL%**: %3 (diğer concept'lere göre daha esnek)
- **Active TFs**: 15m, 4h (1h henüz açık değil, veri biriksin)

## Live Performans

- Backtest: +5.1R / 19 trade (all-time, 1h TF'de)
- Live: veri az, gözlem modunda

## Açık Karar

**1h breaker_block açılsın mı?** — Karar beklemede, daha çok trade birikmesi lazım. Bkz [[index|Open Issues]].

## Kaynak

- `strategies/algola_entries.py` → matcher
- `core/pa_engine.py` → max SL% routing
