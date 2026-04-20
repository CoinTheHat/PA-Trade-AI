---
title: Bitget Exchange
tags: [entity, exchange, cex, reference]
date: 2026-04-18
status: active
related:
  - "[[entities/exchanges/lighter]]"
  - "[[concepts/forming_candle_parity]]"
  - "[[decisions/2026-04-18-align-lighter-to-bitget]]"
  - "[[decisions/2026-04-19-signal-only-mode-semantics]]"
---

# Bitget

**Rol**: Reference bot exchange. Sistemin stable/kararlı tarafı.

## Genel

- Tip: CEX (Centralized Exchange)
- Repo: `C:\Users\atknl\Desktop\TradeAI\` → `CoinTheHat/PA-Trade-AI.git` (private)
- Branch: `master`
- Deploy: Railway autodeploy

## Exchange Adapter

- File: `exchange/ccxt_exchange.py`
- CCXT library
- OHLCV: forming bar dahil (native davranış)
- SL/TP: CCXT `stopLossPrice` / `takeProfitPrice` param'ları
- Daily bar anchor: **20:00 UTC** (00:00 değil)

## Fee

- Maker: %0.02 / side
- Round-trip: %0.04
- ~0.053R / trade

## Rate Limits

Standart CCXT, özel floor yok.

## Known Issues

- **MYX + PIPPIN leverage fail** (code 40797): Max leverage exceeded. `set_leverage` exception'ı swallow ediyor, counter "59 ok, 0 failed" diyor ama 2 pair silent fail. Fix yaklaşımı seçilmedi (A/B/C options). [[index|Open Issues]]'da.

## Live Status

- Config: `mode: signal_only` + `auto_trade.enabled: true` → **auto-trade AKTİF, risk-gate'siz**. Semantik: [[decisions/2026-04-19-signal-only-mode-semantics]].
- İlk gerçek auto-trade tetiklenmesi bekleniyor (2026-04-19 itibarıyla valid sinyal gelmedi).
- Performans (manuel-benzeri + FYI mod): +56.7R+ net / WR %72+ / ~150 trade
