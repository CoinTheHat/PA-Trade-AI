---
title: fvg_retrace concept
tags: [concept, strategy, active]
date: 2026-04-18
status: active
related:
  - "[[concepts/tier_system]]"
  - "[[concepts/tp_sl_caps]]"
  - "[[concepts/pnl_accounting]]"
  - "[[decisions/2025-XX-score-threshold-65]]"
  - "[[decisions/2025-XX-4h-fvg-retrace-enabled]]"
  - "[[entities/files/algola_entries]]"
---

# fvg_retrace

Fair Value Gap (3-candle gap) → retrace into the gap → entry at gap edge.

## Parametreler (live, 2026-04-18)

- **Base score**: 68
- **Min RR**: 2.0 (global)
- **Entry depth**: `_fvg_entry_depth = 0.85` (gap'in %85 derinine kadar tetiklenir)
- **Entry zone buffer**: %0.15 (crypto), %0.05 (forex)
- **Max SL%**: %2
- **Active TFs**: 15m + 1h + 4h (`_4h_trade_concepts` içinde)

## Tier Davranışı

| Tier | Koşul | Aksiyon |
|------|-------|---------|
| S | trend=0 AND !ranging | Trade |
| A | trend≥2 | Trade |
| B | trend=1 | **Near-miss** (see [[decisions/2025-XX-score-threshold-65]]) |
| C | ranging | Trade |

## Live Performans

- Net PnL: **+45.3R** (2026-04-18 itibariyle)
- Ana profit driver'lardan biri

## Confirm Modifier'ları

- `pinbar` confirm: -3 score penalty (bkz [[entities/files/pa_engine]] `PA_DBG` log'ları)
- `mtf_against`: "yes" ise ek düşürme (counter trend penalty)

## Hard Rejects

Aşağıdakilerden biri tetiklenirse → near-miss (`filtered_signals` DB):
- `counter_trend_reject`
- `btc_conflict`
- `zone_touch_reject`
- `nearmiss_tier_fvg_retrace_B`

## Kaynak

- `config/config.json` → `_4h_trade_concepts`, `_fvg_entry_depth`
- `strategies/algola_entries.py` → matcher implementation
- `core/pa_engine.py` → scoring + tier routing
- Bugünkü parity log: TAO/USDT 15m fvg_retrace near_miss (B tier reject)
