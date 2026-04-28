---
title: displacement_ob Retire — Safi Zarar Kanıtlandı
tags: [decision, concept, retire, displacement_ob, 2026-04]
date: 2026-04-28
status: active
related:
  - "[[concepts/displacement_ob]]"
  - "[[entities/files/pa_engine]]"
  - "[[syntheses/2026-04-20-bitget-nearmiss-performance-analysis]]"
---

# displacement_ob Retire — Tamamen Sistemden Çıkar

## Karar

`displacement_ob` concept'i scanner'dan **tamamen** çıkartıldı:
- `active_concepts` listesinden çıkarıldı → matcher iteration `pa_engine.py:344` üzerinden bypass eder
- `_nearmiss_concepts` listesi boşaltıldı → hard reject yolu da kapalı
- Scanner artık disp_ob'u hiç hesaplamıyor, DB'ye yazmıyor, log'da görmüyor

User onay (2026-04-28): "disp ob de safi zarar sanırım"

Commit: `d59bdc5`

## Kanıt — 90 Günlük Bitget Near-Miss Outcome Verisi

```sql
SELECT outcome, COUNT(*) as n, AVG(pnl_pct) as avg_r, SUM(pnl_pct) as net_r
FROM filtered_signals
WHERE concept='displacement_ob'
  AND outcome NOT IN ('pending','entry_reached')
GROUP BY outcome;
```

| Outcome | n | avg | net |
|---------|---:|---:|---:|
| BE | 202 | +0.27R | +54.54R |
| SL | **171** | -1.00R | **-171.00R** |
| TP2 | 16 | +1.94R | +31.04R |
| TP1 | 5 | +0.27R | +1.35R |
| **TOPLAM** | **394** | | **-84.07R** ❌ |

**TP2 oranı: %4.1** — istatistiksel çöp.

### TF/Direction Kırılımı

| TF/Dir | n | tp2 | sl | be | net |
|--------|---:|---:|---:|---:|---:|
| 15m long | 228 | 11 (%4.8) | 102 | 0 | -49.61R |
| 15m short | 144 | 5 (%3.5) | 59 | 5 | -27.70R |
| 1h long | 15 | 0 | 8 | 0 | -6.11R |

Tüm TF/direction kombinasyonları negatif. Hiçbir yerde çalışmıyor.

## Tarih — Neden Vardı?

- **Backtest** (240 gün): 85.6% WR, çok pozitif görünüyordu
- **Live** (90 gün, 394 sample): -84.07R safi zarar
- **Backtest-live divergence** klasik örneği: hindsight bias, look-ahead, ya da tier sisteminin gerçek piyasa rejimini yansıtmaması

## Önceki Durum

```json
"active_concepts": [
    "fvg_retrace",
    "displacement_ob",   // ← çıkarıldı
    "breaker_block",
    "sweep_mss"
],
"_nearmiss_concepts": [
    "displacement_ob"    // ← boşaltıldı
]
```

## Yeni Durum

```json
"active_concepts": [
    "fvg_retrace",
    "breaker_block",
    "sweep_mss"
],
"_nearmiss_concepts": []
```

## Etki

### Performance
- 394 boşa scan/cycle → DB yazımı/log → sıfırlandı
- ~%X cycle latency düşüşü (sample concept az olduğu için ölçülebilir)

### Risk
- Sıfır — disp_ob zaten near-miss'teydi (canlıya geçmiyordu), live PnL etkisi yok
- En kötü senaryoda piyasa rejim değişirse (volatilite artışı, vs) disp_ob tekrar pozitif olabilir → **veri tekrar gerekirse** geri açılabilir

## Geri Alma

Eğer ileride disp_ob tekrar test edilmek istenirse:

```json
"active_concepts": [..., "displacement_ob"],
"_nearmiss_concepts": ["displacement_ob"]
```

VEYA git revert `d59bdc5`.

⚠️ Geri açma kararı için **rejim değişikliği kanıtı** gerekir (BTC volatility regime change, market structure shift, vs). Sadece "tekrar deneyelim" yetmez — 394 sample'ın gücü çok yüksek.

## İzleme

Yarın+1 hafta:
- Scanner cycle latency log'da gör
- DB filtered_signals yazma rate'i kontrol (concept='displacement_ob' = 0 olmalı)
- Total signal stream az pozitif/nötr olmalı (live disp_ob zaten yoktu, sadece near-miss spam azaldı)

## Kaynak

- 90 günlük near-miss outcome verisi (Bitget Railway DB, 2026-04-28 sorgu)
- User talebi: "disp ob de safi zarar sanırım"
- 240d backtest vs live divergence pattern
- Vault: [[syntheses/2026-04-20-bitget-nearmiss-performance-analysis]]
