---
title: CL/USDT 1h LTF Trade Eligibility (_1h_trade_pairs whitelist)
tags: [decision, bitget, concept, pair-routing, 2026-04]
date: 2026-04-20
status: active
related:
  - "[[syntheses/2026-04-20-bitget-nearmiss-performance-analysis]]"
  - "[[entities/files/market_scanner]]"
  - "[[entities/exchanges/bitget]]"
---

# CL/USDT 1h LTF Trade Eligibility

## Karar

1h ltf hierarchy (`1d/4h/1h`) daha önce **tüm sinyalleri observation-only** olarak near-miss'e yönlendiriyordu. Bu kural gevşetildi — **yalnızca CL/USDT pair'i için** 1h trade eligible yapıldı.

Commit: `63af8d2` (master).

## Neden

Bitget filtered_signals'te CL/USDT 1h slice muhteşem performans gösterdi:

| Metrik | Değer |
|--------|-------|
| Closed near-miss | 10 |
| TP2 hit | 6 |
| SL hit | **0** |
| Ortalama PnL | **+1.27R** |
| Toplam | **+12.72R** |

En güçlü kombinasyonlar:
- fvg_retrace short × pinbar: 5/5 pozitif, avg +1.27R
- breaker_block short × zone_touch: 2/2 TP2, avg +1.94R
- breaker_block long × engulfing: 1/2 TP2, avg +1.10R

Hepsi observation modunda kaldı — yani **+12.72R bu eldedinden kaçmış**.

## Değişiklikler

### `config/config.json` (yeni alan)
```json
"_4h_trade_concepts": ["fvg_retrace"],
"_1h_trade_pairs": ["CL/USDT"],
```

### `scanner/market_scanner.py:1077-1088`
```python
# Exception 1: 4h concepts in _4h_trade_concepts allowed through
# Exception 2: specific pairs in _1h_trade_pairs allowed on 1h ltf
_4h_whitelist = self.config.get("_4h_trade_concepts", [])
_1h_trade_pairs = self.config.get("_1h_trade_pairs", [])
_1h_trade_ok = (ltf == "1h" and pair in _1h_trade_pairs)
_4h_trade_ok = (ltf == "4h" and match.concept_name in _4h_whitelist)
if ltf in ("1h", "4h") and not (_4h_trade_ok or _1h_trade_ok):
    # → near-miss (observation)
```

## Davranış Matrisi

| ltf | pair | concept | Eski | Yeni |
|-----|------|---------|------|------|
| 15m | * | * | Trade | Trade |
| 4h | * | fvg_retrace | Trade | Trade |
| 4h | * | diğer | Near-miss | Near-miss |
| 1h | **CL/USDT** | * | Near-miss | **Trade** ← yeni |
| 1h | diğer | * | Near-miss | Near-miss |

## Alternatif Seçenekler (Uygulanmadı)

- **A** `_1h_trade_concepts` (genel concept whitelist) — reddedildi, 1h concept performansı concept-level -107R
- **C** `_1h_trade_combos` (pair × concept list) — reddedildi, kod daha kompleks, örneklem yeterli değil

## İzlenecek

- Deploy sonrası CL 1h setup tetiklenirse log'da `SETUP STORED: CL/USDT ...` görünmeli (`1h_OBSERVATION` satırı artık yok)
- İlk 1-2 hafta istatistikler tutarlı mı kontrol
- Başka pair de (TSLA, NVDA vb) +0.5R üstünde 1h performans gösterirse adaya eklenir

## Kaynak

- Near-miss analiz: `scripts/_slices_1h.py` çıktısı
- Detaylı bulgular: [[syntheses/2026-04-20-bitget-nearmiss-performance-analysis]]
