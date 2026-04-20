---
title: IFVG Entry Depth 1.0 → 0.85
tags: [decision, config, concept-tuning]
date: 2025-XX-XX
status: active
related:
  - "[[concepts/ifvg_entry]]"
---

# IFVG Entry Depth Adjustment

> 📅 Tarih reconstructed.

## Karar

`_ifvg_entry_depth` parametresi **1.0 → 0.85** yapıldı.

## Config

```json
"_ifvg_entry_depth": 0.85
```

## Anlam

IFVG entry'si inversion gap'in ne kadar derinine giderse tetiklensin?
- 1.0 = gap'in en dibi
- 0.85 = gap'in %85 derinliği (daha erken tetik)

## Gerekçe

- 1.0'da çoğu setup hiç dolmadan SL yiyor — gap'in en dibine nadiren geliyor
- 0.85 daha gerçekçi, fill oranı arttı
- `_fvg_entry_depth` de 0.85 (paralel karar)

## TODO

- {TODO: kesin git tarih}
