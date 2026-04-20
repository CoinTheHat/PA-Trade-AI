---
title: strategies/algola_entries.py
tags: [entity, file, strategy]
date: 2026-04-18
status: active
related:
  - "[[concepts/fvg_retrace]]"
  - "[[concepts/ifvg_entry]]"
  - "[[concepts/breaker_block]]"
  - "[[concepts/sweep_mss]]"
  - "[[concepts/displacement_ob]]"
  - "[[entities/files/pa_engine]]"
---

# strategies/algola_entries.py

Concept matcher'ların hepsi burada. Her concept için bir matcher fonksiyonu.

## Sorumluluklar

Her matcher:
1. OHLCV'yi okur
2. Concept-specific pattern'i tespit eder (FVG, IFVG, breaker, sweep+MSS, displacement+OB)
3. Raw match dict'i döner:
   - `concept`, `direction` (long/short)
   - `entry`, `sl`, `tp1`, `tp2` (ham — PA Engine cap'ler)
   - `zone_tf`, `zone_quality`, `confirm`, vs (metadata)

## Matcher List

| Matcher | Concept | Status |
|---------|---------|--------|
| `match_fvg_retrace` | fvg_retrace | Active |
| `match_ifvg_entry` | ifvg_entry | Active |
| `match_breaker_block` | breaker_block | Active |
| `match_sweep_mss` | sweep_mss | Active |
| `match_displacement_ob` | displacement_ob | Active (near-miss only) |

## İlgili Dosyalar

- `core/fvg_detector.py` — FVG + IFVG detection primitives
- `core/pa_engine.py` — matcher'ları çağırır, scoring uygular

## Dokunuluş Frekansı

Orta — yeni concept eklenmedikçe stabil. Mevcut matcher'lar ayar (depth, confirm logic) için değişir.
