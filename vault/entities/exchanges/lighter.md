---
title: Lighter Protocol (DEX)
tags: [entity, exchange, dex, derivative]
date: 2026-04-18
status: active
related:
  - "[[entities/exchanges/bitget]]"
  - "[[concepts/forming_candle_parity]]"
  - "[[decisions/2026-04-18-align-lighter-to-bitget]]"
  - "[[decisions/2026-04-18-lighter-wl-18-pairs]]"
  - "[[decisions/2026-04-18-parity-logs-added]]"
---

# Lighter

**Rol**: Derivative bot exchange. Bitget'in davranışına aligned, parity takipli.

## Genel

- Tip: DEX (on-chain perp, L2)
- Repo: `C:\Users\atknl\Desktop\TradeAI-lighter\` → `CoinTheHat/Pa-Lighter.git` (private)
- Branch: `lighter-integration` → push to `main`
- Deploy: Railway autodeploy

## Exchange Adapter

- File: `exchange/lighter_exchange.py`
- Lighter SDK (official)
- OHLCV: N+1 bar döner bazen → `tail(limit)` normalizasyon
- Forming bar: dahil (Bitget'e align, 2026-04-18)
- SL/TP: L2 plan order'lar

## Fee

- Maker: ~%0.02 / side (Lighter fee schedule)
- Round-trip: ~%0.04
- DEX gas minimal (L2)

## Rate Limits

- **L1Address L2 tx**: 40 req / 60s = **1.5s hard floor per req**
- Init leverage için `per_call_gap = 1.55` kullanılıyor (margin of safety)

## Nonce Handling

- SDK `process_api_key_and_nonce` decorator auto-refresh yapar ama race olabiliyor
- `set_leverage` 3× retry loop (sadece nonce error'da), 1.6s delay

## Pair Coverage

- 18 crypto + 12 stocks/metals = **30 pair** ([[decisions/2026-04-18-lighter-wl-18-pairs]])
- Bazı pair'lerde `max_leverage < 10` → capping warning (TAO, HBAR, AZTEC, MYX, vs)

## Known Diffs vs Bitget (irreducible)

- OHLC close ~$49 diff (BTC), wick ~$64 diff
- Volume farklı (ayrı order flow)
- PA Engine scoring genelde etkilenmiyor

## Live Status

- Mode: `signal_only`
- Auto-trade ilk gerçek trade henüz tetiklenmedi (bekleme)
