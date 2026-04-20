---
title: core/pa_engine.py
tags: [entity, file, core]
date: 2026-04-18
status: active
related:
  - "[[concepts/tier_system]]"
  - "[[concepts/fvg_retrace]]"
  - "[[concepts/ifvg_entry]]"
  - "[[entities/files/market_scanner]]"
  - "[[entities/files/algola_entries]]"
---

# core/pa_engine.py

PA (Price Action) Engine — sinyal scoring, tier assignment, hard reject logic.

## Sorumluluklar

1. Concept matcher'ları çağırır (`algola_entries.py`)
2. Her raw match'i puanlar:
   - Base score (concept-level, config'den)
   - Modifier'lar (pinbar penalty, mtf_against, zone_confluence, vs)
   - Premium/discount bonus
   - Zone quality (ATR-based)
3. Tier assign: S/A/B/C
4. Hard reject check:
   - `counter_trend_reject`
   - `btc_conflict`
   - `zone_touch_reject`
   - `nearmiss_tier_*` (concept-specific tier rule)
5. RR ve score threshold check (`min_score=65`, `min_rr=2.0`)

## Output

- Valid match → `best_match` → `_handle_signal()` → trade
- Invalid (score/rr/tier/hard-reject) → `filtered_matches` → `_save_filtered_signal()` → near-miss DB

## Key Debug Log

```
PA_DBG: <pair> <concept> breakdown: {'base': 68, 'ltf_trend': 3, 'tier': 'B', ...}
PA_DBG: raw=N | ['concept(s=..,rr=..,...,REJ=...)']
PA_DBG: ALL FILTERED — min_rr=2.0, min_score=65
```

## Parametreler (config'den çekilen)

- `pa_engine_min_score`
- `tp1_cap_r`, `tp2_cap_r`
- `_fvg_entry_depth`, `_ifvg_entry_depth`
- `_nearmiss_concepts`
- `_4h_trade_concepts`

## Dokunuluş Frekansı

Yüksek — tier rule'lar, yeni concept, yeni modifier eklendikçe burası değişir.
