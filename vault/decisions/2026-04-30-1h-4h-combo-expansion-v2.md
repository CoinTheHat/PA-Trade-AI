---
title: 1h/4h Combo Expansion v2 — ADA-sweep, SUI-breaker, LINK-4h-breaker
tags: [decision, 2026-04, combo-expansion]
date: 2026-04-30
status: active
related: [[decisions/2026-04-28-plan-b-combo-expansion]], [[concepts/sweep_mss]], [[concepts/breaker_block]], [[entities/files/market_scanner]]
---

# 1h/4h Combo Expansion v2 (2026-04-30)

Plan B (2026-04-28) sonrası near-miss DB analizi ile 3 yeni karlı combo tespit edildi ve live'a eklendi.

## Karar

`_1h_trade_combos`'a 2 ekleme + yeni `_4h_trade_combos` yapısı + 1 ekleme:

```python
"_1h_trade_combos": {
    ... (mevcut),
    "ADA/USDT":  ["sweep_mss"],     # 6 trade, 4 TP2 / 2 BE / 0 SL → +8.30R, avg +1.38R
    "SUI/USDT":  ["breaker_block"]  # 9 trade, 5 TP2 / 2 BE / 2 SL → +8.24R, avg +0.92R
},
"_4h_trade_combos": {                # ← YENİ yapı (kod değişikliği)
    "LINK/USDT": ["breaker_block"]  # 7 trade, 7 TP2 / 0 BE / 0 SL → +13.58R, avg +1.94R
}
```

## Kod Değişikliği

`scanner/market_scanner.py:1077-1102` — `_4h_trade_combos` desteği eklendi (mevcut `_1h_trade_combos` mantığını mirror'lar).

```python
_4h_trade_combos = self.config.get("_4h_trade_combos", {})
_4h_concept_ok = (ltf == "4h" and match.concept_name in _4h_whitelist)
_4h_combo_ok = (ltf == "4h" and pair in _4h_trade_combos
                and match.concept_name in _4h_trade_combos.get(pair, []))
_4h_trade_ok = _4h_concept_ok or _4h_combo_ok
```

## Kaynak (filtered_signals near-miss outcome)

DB query (`filtered_signals` outcome != 'pending', WL pair, avg ≥ 0.5R, n ≥ 5) sonucu:

| Combo | TF | n | Net R | Avg | TP2 | BE | SL |
|-------|-----|---|-------|-----|-----|-----|-----|
| LINK × breaker_block | 4h | 7 | +13.58 | +1.94 | **7** | 0 | 0 |
| ADA × sweep_mss | 1h | 6 | +8.30 | +1.38 | 4 | 2 | 0 |
| SUI × breaker_block | 1h | 9 | +8.24 | +0.92 | 5 | 2 | 2 |
| **TOPLAM** | — | **22** | **+30.12R** | **+1.37R** | **16** | **4** | **2** |

## Tahmini Kazanç (regime shift sonrası)

22 trade × $20 (R) = $440 nominal exposure. 16 TP2 × +1.94R = +31.04R, 4 BE × +0.27R = +1.08R, 2 SL × -1R = -2R → **net +30.12R = $602**. WR (TP1+TP2): 73% (16/22).

ADA Apr 24-25 cluster'ı dışında SUI 24 güne yayılı, LINK son 2 hafta sürekli. Regime shift (Apr 23) sonrası dönemde tutarlı.

## Risk

1. **Düşük örneklem** (LINK n=7, ADA n=6, SUI n=9). Plan B Apr 28'in aynı risk profili.
2. **ADA cluster** — 2 günde 6 trade, tek bir LONG dalgasına denk gelmiş.
3. **LINK 4h breaker'ın diğer pair'lerde profili bilinmiyor** — bu yüzden `_4h_trade_concepts` yerine **pair-specific** `_4h_trade_combos` yapısı tercih edildi.

## Kontrol Tarihi

**2026-05-07** — DB outcome kontrol:
- Eğer ADA + SUI + LINK net R > 0 ise: tutmaya devam
- Eğer toplam SL > 4 veya net negatif: geri al + analiz
- Plan B Apr 28 combo'larıyla aynı kontrol döngüsünde değerlendir

## İlgili

- [[decisions/2026-04-28-plan-b-combo-expansion]] — bir önceki combo expansion (8 winner)
- [[entities/files/market_scanner]] — `_4h_trade_combos` desteği eklendi
- [[concepts/sweep_mss]] — ADA combo'nun base concept'i
- [[concepts/breaker_block]] — SUI + LINK combo'ların base concept'i

## Commit

`{commit_hash}` — config + market_scanner.py + bu sayfa
