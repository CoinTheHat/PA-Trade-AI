---
title: Lighter Whitelist 43 → 18+12 Trim
tags: [decision, config, 2026-04]
date: 2026-04-18
status: active
related:
  - "[[entities/exchanges/lighter]]"
---

# Lighter Whitelist Trim (43 → 30)

## Karar

Lighter bot'unun pair whitelist'i Bitget WL ile aynı core set'e trim'lendi.

- **Eski**: 43 pair (Lighter discovery'sinden otomatik)
- **Yeni**: 30 pair (18 crypto + 12 stocks/metals)

## Crypto (18)

BTC, ETH, SOL, XRP, TAO, HYPE, DOGE, PEPE, SUI, ADA, BNB, LINK, BCH, APT, DOT, NEAR, AAVE, AVAX

## Stocks/Metals (12, değişmedi)

TSLA, NVDA, GOOGL, AAPL, MSFT, META, AMZN, COIN, MSTR, PLTR, HOOD, XAU

## Gerekçe

User (2026-04-18): "43wl değil bitgetteki wl tokenları çekelim"

→ İki botun aynı pair'leri izlemesi parity doğrulaması için gerekli. 43 pair'de küçük altcoin'ler vardı — Bitget'te olmayanlar.

Ayrıca rate-limit'i rahatlattı (Lighter 40 req/60s = 1.5s hard floor).

## Dosya Değişikliği

`config/config.json`:
- `pair_filter.always_include` → 30 pair
- `pair_filter.whitelist` → 30 pair (aynı liste)

## Side Effect

Auto-trade init delay: 55 pair × 2 × 1.6s = 176s → 30 × 1 × 1.55s ≈ 47s
(set_margin_mode Lighter'da no-op, 1 sleep kaldırıldı)

## Commit

- Lighter: `05e6ee2` (lighter-integration)
