---
title: Score Threshold 70 → 65
tags: [decision, config, scoring]
date: 2025-XX-XX
status: active
related:
  - "[[concepts/fvg_retrace]]"
  - "[[concepts/ifvg_entry]]"
  - "[[concepts/tier_system]]"
---

# Score Threshold 70 → 65

> 📅 Kesin tarih kayıp — reconstructed from MEMORY.md (2026-04-18 itibariyle).

## Karar

PA Engine min score threshold'u 70'ten **65**'e düşürüldü.

## Config

`config/config.json`:
```json
"pa_engine_min_score": 65
```

## Gerekçe

- Backtest: 70 çok selektif, valid setup'ları kaçırıyor
- 65'e düşürünce frequency arttı, WR kabul edilebilir seviyede kaldı
- Tier sistemi ile birlikte çalışıyor: 65 geçen ama tier'ı reddedilen setup → near-miss

## Side Effect

- B-tier fvg_retrace'ler skor 65+ olsa da artık near-miss (tier rule preempts score)
- Daha çok veri near-miss DB'sine → ileride tier revize için input

## Related Değişiklikler

- `fvg_retrace B → near-miss` aynı dönemde alınmış olabilir (ayrı karar — veri yetersiz, birleştirilmedi)
- `ifvg_entry` tier sıkılaştırması: [[decisions/2025-XX-displacement-ob-nearmiss]] ile aynı dalga

## TODO

- {TODO: git log'dan kesin tarih çıkar — `git log --all -p config/config.json | grep pa_engine_min_score`}
