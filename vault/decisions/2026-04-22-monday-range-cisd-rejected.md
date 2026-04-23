---
title: Monday Range + CISD — Research In Progress (NOT yet rejected)
tags: [decision, wip, backtest, monday-range, 2026-04]
date: 2026-04-22
status: wip
related:
  - "[[concepts/monday_range_cisd]]"
  - "[[syntheses/2026-04-22-monday-range-cisd-research]]"
---

# Monday Range + CISD — Testing Devam Ediyor

## Durum

Konsept backtest aşamasında. İlk local quick-test'ler karışık çıktı:

| Pair | CISD Win | SL Buffer | TP | Tuesday | Trades | WR | Avg R |
|------|:-------:|:---------:|:--:|:-------:|:------:|:--:|:-----:|
| BTC | 3 | 0.15% | 2.5R | all days | 47 | 29.8% | -0.10R |
| ETH | 3 | 0.15% | 2.5R | all days | 48 | 29.2% | +0.005R |
| BTC | 5 | 0.30% | 2.5R | all days | 47 | 40.4% | **+0.26R** |
| ETH | 5 | 0.30% | 2.5R | all days | 48 | 22.9% | -0.22R |
| BTC | 5 | 0.30% | 2.0R | Tue only | 37 | 37.8% | +0.017R |

## Sonuç: ERKEN vardığım "reject" kararını geri çektim

İlk 4 deneyle "Twitter yalanladı, abandon" demek yanlıştı. BTC'de zaten +0.26R/trade pozitifti. Parametre sweep gerekiyor.

Kullanıcı **Hetzner'de tam grid sweep** yapacak (432 kombinasyon, ~20-30 dk).

## Backtest Script

`scripts/bt_monday_range_cisd.py` — tüm parametreler CLI'dan alınıyor:

- `--cisd-window` (int): CISD onay penceresi bar sayısı
- `--sl-buffer` (float): sweep extreme beyond SL buffer (%)
- `--max-tp-r` (float): TP cap (R cinsinden)
- `--min-sweep` (float): min sweep derinliği (%)
- `--tuesday-only` (flag): sadece Salı günü giriş
- `--trend-filter` (flag): 1D trend yön kontrolü
- `--grid` (flag): 432 kombinasyonluk sweep

### Hetzner'de çalıştırma

```bash
ssh -i /c/Users/atknl/.ssh/hetzner_bt -o StrictHostKeyChecking=no root@204.168.219.220
cd /root/tradeai && source venv/bin/activate

# BTC grid
python3 scripts/bt_monday_range_cisd.py --pair BTC --data data/BTC_USDT_1m_365d.csv --grid

# ETH grid
python3 scripts/bt_monday_range_cisd.py --pair ETH --data data/ETH_USDT_1m_365d.csv --grid
```

Output: `logs/bt_monday_cisd_{btc,eth}_grid.csv`

## Değerlendirme kriteri

Grid sonrası bakılacak:
1. **En iyi 10 kombinasyon** (total_r sort) — min 15 trade
2. BTC + ETH **AYNI parametrelerle** pozitif mi? (overfit testi)
3. WR ≥ %55 ve avg_r ≥ 0.15R olan kombinasyon var mı?

### İlerleme senaryoları
- **✅ Robust config bulunursa** → near-miss olarak concept'i ekle
- **🟡 Sadece BTC'de pozitif, ETH'de negatif** → BTC-only near-miss, ETH eklenmez
- **❌ Hiçbir config %55 WR + 0.15R geçemezse** → abandon, vault'a "tested and failed" final decision

## Kaynak

- Backtest script: `scripts/bt_monday_range_cisd.py`
- İlk grid: `logs/bt_monday_cisd_{pair}_grid.csv` (yarın)
- Research: [[syntheses/2026-04-22-monday-range-cisd-research]]
