---
title: Monday Range Sweep + CISD — Internet Research Summary
tags: [synthesis, research, ict, monday-range, cisd, 2026-04]
date: 2026-04-22
status: active
related:
  - "[[concepts/monday_range_cisd]]"
  - "[[concepts/sweep_mss]]"
---

# Monday Range Sweep + CISD — Research Summary

## Bağlam

2026-04-22, kullanıcı Twitter'dan bir stratejiyi paylaştı: "Pazartesi range işaretle, Salı sweep + CISD ile karşı taraf hedefle, haftada 1 trade, 2 yılda kesintisiz %80 WR, FX+Stocks+Crypto hepsinde çalışır." Kullanıcı BTC+ETH için uygulamak istiyor, önce internetten araştırma talep etti.

## Ana Bulgular

### 1. Strateji, ICT "Weekly Range Expansion Model"ın basitleştirilmiş versiyonu

ICT literatürü bu pattern'i detaylı tanımlıyor:
- **Monday**: Range formation / consolidation
- **Tuesday**: Range expansion başlangıcı, **Tuesday reversal** yaygın pattern
  - Bullish hafta: Tue LOW weekly low olur (discount array'e iner, toparlanır)
  - Bearish hafta: Tue-Wed HIGH weekly high olur (premium array'e çıkar, döner)
- **Wednesday-Thursday**: Range expansion devam
- **Friday**: Range closure / consolidation

Kaynak: [InnerCircleTrader Weekly Range Profiles](https://innercircletrader.net/tutorials/ict-weekly-range-profiles/), [TradingFinder Weekly Profiles](https://tradingfinder.com/education/forex/ict-weekly-profiles/)

### 2. CISD (Change in State of Delivery) — MSS'ten AYRI konsept

**CISD** bizim mevcut `sweep_mss` konseptindeki MSS'ten **gerçekten farklı**:

| Özellik | CISD | MSS |
|---------|------|-----|
| Dayanak | Open/Close (wick ignore) | High/Low (swing points) |
| Sinyal timing | Erken (first alert) | Geç (confirmation) |
| Güvenilirlik | Düşük (false signals olabilir) | Yüksek (geç ama sağlam) |
| Kullanım | Short-term price correction | Medium-term trend change |

**Teknik tanım**: CISD, liquidity sweep'in hemen ardından gelen bar'ın O/C'sinin karşı tarafta kapanmasıdır. Wick'ler ignore edilir, sadece body göz önünde tutulur.

Kaynaklar:
- [InnerCircleTrader CISD vs MSS](https://innercircletrader.net/tutorials/ict-cisd-and-ict-mss/)
- [FluxCharts CISD Explained](https://www.fluxcharts.com/articles/change-in-state-of-delivery-cisd-explained-how-to-identify-and-trade-it)
- [TradingFinder MSS vs CISD](https://tradingfinder.com/education/forex/mss-vs-cisd/)
- [Medium: Projjal K Roy](https://medium.com/@projjalkroy/difference-between-mss-and-cisd-886a2c3b501f)

### 3. Backtest Benchmark

Literatürde en yakın backtest:
- **ICT Liquidity Sweep / Turtle Soup** strategy, 1h TF → **75% WR** (YouTube [High Win Rate ICT Liquidity Sweep Strategy](https://www.youtube.com/watch?v=xzSFYcgKiao))
- Benzer setup'larda **60-75% WR aralığı** literatürde yaygın
- Önemli: *"Reliability rises when the swept level belongs to a higher time frame (daily/weekly)"* — [Equiti](https://www.equiti.com/sc-en/news/trading-ideas/liquidity-sweeps-explained-how-to-identify-and-trade-them/)

Monday H/L = **daily/weekly seviye** → güvenilirlik yüksek tarafta. Twitter'ın **%80 WR** iddiası abartılı ama **%65-72 range** gerçekçi.

### 4. Liquidity Sweep temel mekaniği

*"A liquidity sweep is a fast probe beyond an obvious high or low to trigger clustered orders, followed by either a sharp rejection back into the range or clean acceptance beyond the level."*

Bizim sweep tanımımızla uyumlu. Monday range edge'leri = obvious high/low + HTF confluence = high-probability sweep seviyeleri.

## Twitter Stratejisinin Kritiği

### ✅ Sağlam noktalar
- ICT Weekly Profile dokümantasyonu pattern'i destekliyor
- Monday H/L HTF liquidity pool olarak geçerli
- Sweep + CISD sıralaması ICT methodology'ye uygun
- Haftada 1 trade disiplini overtrading'e karşı değerli

### 🚩 Şüpheli noktalar
1. **"2 yıl kesintisiz %80 WR"** — cherry picking işareti, gerçek backtest gerekli
2. **"FX+Stocks+Crypto aynı model"** — mikroyapılar farklı, WR bire bir aynı olmaz
3. **Pazartesi referansı belirsiz** — crypto 24/7, UTC mi NY mi? Strateji yazarı netleştirmemiş
4. **Holiday/macro week exclusion yok** — FOMC, CPI haftalarında Monday range bozuluyor
5. **CISD subjektifliği** — kaybeden trade sonrası "geçerli CISD değildi" deme tuzağı mekanik kurallarla önlenmeli

## Bizim Bota Entegrasyon Stratejisi

### Yeni concept: `monday_range_cisd`

[[concepts/monday_range_cisd]] sayfası detay. Özet:
- Bitget + Lighter (+ yakında HL) matcher port edilecek
- İlk aşama: **near-miss only** (`_nearmiss_concepts`)
- BTC + ETH sadece
- Haftada 1 trade cooldown

### Uygulama Sırası

1. **Backtest ZORUNLU önce** (Hetzner)
   - 2 yıl BTC + ETH 1m data
   - Monday H/L hesapla, sweep + CISD kurallarını mekanik olarak uygula
   - WR, RR, avg trade count, max drawdown ölç
2. **Karar**:
   - WR ≥ %60 ve RR ≥ 2.0 → near-miss olarak canlıya al
   - %55 ≤ WR < %60 → fine-tune (CISD bar window, SL buffer)
   - WR < %55 → abandon, vault'a "test edildi, çalışmadı" decision
3. Near-miss olarak canlıya alındıktan sonra 1-2 hafta gözlem
4. Near-miss'te pozitif performans gösterirse `active_concepts`'e promote
5. Başarılı olursa → SOL/XRP/diğer WL pair'lere yay

### Kod tahminleri

- Backtest script (Hetzner): **3-4 saat** — `scripts/bt_monday_range_cisd.py` tarzı
- Bot integration (matcher + near-miss path): **4-6 saat**
- Test + deploy: **1-2 saat**
- **Toplam backtest + entegrasyon**: **~1-2 gün**

## Yarın/Sonra Yapılacak

- ☐ Hetzner backtest script yazma (user çalıştıracak)
- ☐ Sonuçları [[syntheses/2026-04-2X-monday-range-backtest-results]] sayfasına raporla
- ☐ WR ≥ %60 ise concept kodla (iki bot: Bitget + Lighter)
- ☐ Near-miss olarak deploy
- ☐ 1 hafta gözlem

## Kaynaklar (özet)

- [ICT Change in State of Delivery](https://innercircletrader.net/tutorials/ict-change-in-the-state-of-delivery/)
- [ICT Weekly Range Profiles](https://innercircletrader.net/tutorials/ict-weekly-range-profiles/)
- [CISD vs MSS Difference](https://innercircletrader.net/tutorials/ict-cisd-and-ict-mss/)
- [FluxCharts CISD Article](https://www.fluxcharts.com/articles/change-in-state-of-delivery-cisd-explained-how-to-identify-and-trade-it)
- [TradingFinder Weekly Profiles](https://tradingfinder.com/education/forex/ict-weekly-profiles/)
- [MindMathMoney Liquidity Sweep](https://www.mindmathmoney.com/articles/liquidity-sweep-trading-strategy-how-smart-money-hunts-stop-losses-for-profit)
- [Equiti Liquidity Sweeps](https://www.equiti.com/sc-en/news/trading-ideas/liquidity-sweeps-explained-how-to-identify-and-trade-them/)
- [TradingFinder MSS vs CISD](https://tradingfinder.com/education/forex/mss-vs-cisd/)
- [Medium: CISD vs MSS](https://medium.com/@projjalkroy/difference-between-mss-and-cisd-886a2c3b501f)
- [ICT Weekly Range Expansion Model](https://tradingfinder.com/education/forex/ict-weekly-range-expansion-model/)
