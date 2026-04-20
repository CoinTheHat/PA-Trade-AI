---
title: PnL Accounting (R cinsinden)
tags: [concept, system, active]
date: 2026-04-18
status: active
related:
  - "[[concepts/tp_sl_caps]]"
  - "[[concepts/r_based_sizing]]"
---

# PnL Accounting

**Kritik kural**: PnL her yerde **R cinsinden**. Yüzde değil. Dolar değil.

## Outcome Değerleri

| Outcome | PnL |
|---------|-----|
| Stop Loss | **-1R** |
| Break-Even (TP1 fill sonrası SL BE'ye çekilir, fiyat BE'yi vurur) | **+0.27R** (TP1 partial'dan gelen) |
| TP2 hit | **+1.93R** (0.27R TP1 partial + 1.66R TP2 kalan — fee düşülmüş) |
| Max teorik (fee'siz, full cap) | 0.27R + (2.5R × 0.66) = 1.92R ≈ 1.93R |

**BE = +0.27R sabit değil — TP1 partial oranına göre değişir**. Default TP1 partial = %33 → 0.8R × 0.33 = 0.264R ≈ 0.27R.

## Fee Hesabı

- Maker: **%0.02 / side** (Bitget default)
- Round-trip: **%0.04** (giriş + çıkış)
- R cinsinden: ~**0.053R / trade** (ortalama pozisyon ve R=10 için)

## Formül (R)

```
pnl_r = (exit_price - entry_price) / risk_distance   # long için
pnl_r = (entry_price - exit_price) / risk_distance   # short için
pnl_r_net = pnl_r - fee_r
```

## DB & Dashboard

- `tracked_signals.pnl_pct` **ADI yanıltıcı** — içeriği R cinsinden (migrasyon borç)
- `filtered_signals.pnl_pct` → aynı
- Dashboard grafikleri R üzerinden

## Kaynak

- `dashboard/signal_tracker.py` → outcome tracking, pnl hesabı
- `dashboard/web_server.py` → API endpoints
- Fee sabitleri: `config/config.json` içinde değil, kod sabiti (⚠️ refactor kandidatı)
