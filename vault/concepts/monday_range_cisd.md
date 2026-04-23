---
title: monday_range_cisd (ICT Weekly Profile + Change in State of Delivery)
tags: [concept, candidate, backtest-done, planning, 2026-04]
date: 2026-04-22
status: planning
related:
  - "[[concepts/sweep_mss]]"
  - "[[syntheses/2026-04-22-monday-range-cisd-research]]"
  - "[[decisions/2026-04-22-monday-range-cisd-near-miss-plan]]"
---

# monday_range_cisd — Concept Proposal

## Kavram

ICT **Weekly Profile** + **CISD** (Change in State of Delivery) birleşimi. Twitter-sourced strateji, ICT literatüründen doğrulanmış.

### Dayanağı
- ICT Weekly Range Expansion Model: Monday = range formation, Tuesday onwards = expansion
- Monday H/L = HTF liquidity pool
- CISD = price delivery shift (O/C based, earlier than MSS)

## Mekaniği

**Ön-koşul** (1D TF):
- UTC Mon 00:00 → Tue 00:00 arasında Monday High (MonH) ve Monday Low (MonL) hesapla
- Now > Tue 00:00 UTC (24/7 crypto)
- Pair-haftalık cooldown: bu pair için bu hafta trade alındıysa skip

**Entry trigger** (M15 TF):
1. **Sweep**: 
   - Long: `bar.low < MonL AND bar.close > MonL` (alt taraf sweep)
   - Short: `bar.high > MonH AND bar.close < MonH` (üst taraf sweep)
2. **CISD confirmation** (sweep'i takip eden 1-3 bar içinde):
   - Body close karşı tarafta (wick ignore)
   - Long: sonraki bar `close > open` (bullish body)
   - Short: sonraki bar `close < open` (bearish body)
3. **Entry**: CISD close price VEYA FVG retrace (eğer gap oluştuysa)
4. **SL**: Sweep extreme + küçük buffer (ATR-based veya %0.15)
5. **TP**: Monday range'in karşı tarafı (long sweep → TP = MonH, short sweep → TP = MonL)

## CISD vs MSS farkı (kritik)

CISD (**bu konsept**) — O/C based:
```
Long örnek:
  Bar1: sweep (low < MonL, close > MonL)
  Bar2: close > open  ← CISD (O/C shift, wick önemli değil)
```

MSS (`sweep_mss` kullanıyor) — H/L based:
```
Long örnek:
  Swing low oluşur, fiyat o swing low'u kırmadan önceki swing high'ı kırmalı
  Daha geç, daha güvenilir
```

CISD daha erken sinyal, daha fazla noise. Bu yüzden Monday range filter zorunlu — HTF context gerektirir.

## Pair Restriction (başlangıç)

- `BTC/USDT` ve `ETH/USDT` sadece
- Kanıtlanana kadar genişletme yok
- 24/7 piyasa uyumu (FX/stock versiyonları farklı ele alınmalı)

## Base Score & Tier

- Base score: **72** (sweep_mss ile aynı, CISD risk'i dengelemek için yüksek)
- Tier system: normal (S/A/B/C)
- İlk aşama: **near-miss only** (`_nearmiss_concepts` listesine ekle)

## TP/SL Caps

- Max SL%: %1.5 (sweep_mss %1'den biraz gevşek, Monday range genellikle daha geniş)
- Min SL%: %0.5 (standard)
- TP1 cap: 0.8R (standard)
- TP2 cap: 2.5R (standard) — ama gerçek target Monday range karşı tarafı, R'ye sığmazsa cap devreye girer

## Realistik WR Beklentisi

- **%60-72** target (Twitter'ın %80'i değil)
- ICT literatürü benzer setup'larda %65-75 raporluyor
- [[syntheses/2026-04-22-monday-range-cisd-research]] detay

## Implementation Path

1. Backtest ÖNCE (Hetzner, 2 yıl BTC+ETH 1m data)
2. WR ≥ %60 ise near-miss olarak canlıya al
3. 1-2 hafta near-miss pozitif ise concept'i promote et (`active_concepts`'e ekle)
4. Başarılıysa ETH genişlet, sonra SOL/kalanlar

## Kaynaklar

- Twitter tweet (kullanıcı paylaştı, 2026-04-22)
- ICT Weekly Profile docs: [InnerCircleTrader.net](https://innercircletrader.net/tutorials/ict-weekly-range-profiles/)
- CISD definition: [FluxCharts](https://www.fluxcharts.com/articles/change-in-state-of-delivery-cisd-explained-how-to-identify-and-trade-it)
- Backtest benchmark: 75% WR on similar ICT Liquidity Sweep (1h TF)
