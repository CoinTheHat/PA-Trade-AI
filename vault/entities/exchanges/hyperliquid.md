---
title: Hyperliquid (HL) — Active Production Bot
tags: [entity, exchange, dex, active]
date: 2026-04-27
status: active
related:
  - "[[entities/exchanges/bitget]]"
  - "[[entities/exchanges/lighter]]"
  - "[[decisions/2026-04-27-hl-integration]]"
  - "[[syntheses/2026-04-22-hl-3bot-research-plan]]"
---

# Hyperliquid (HL)

**Rol**: Üçüncü bot exchange — production'da Railway'de çalışıyor (2026-04-27).

## Genel

- **Tip**: L1 perpetuals DEX (kendi blockchain'i)
- **Volume**: ~$3-8B/gün (Lighter'dan ~15x daha likit)
- **Pair sayısı**: 230 perp (Lighter ~50, Bitget 600+)
- **SDK**: `hyperliquid-python-sdk` (resmi Python SDK)
- **Docs**: https://hyperliquid.gitbook.io/hyperliquid-docs/

## Setup

| Bileşen | Detay |
|---------|-------|
| Repo | `https://github.com/CoinTheHat/Hl_Trade.git` |
| Lokal klasör | `C:\Users\atknl\Desktop\TradeAI-hl\` |
| Branch'ler | `main` (Railway deploy target) + `hl-integration` (dev) |
| Wallet (mainnet) | `0xede68859f86adb39a2cba7b09f85ddbdb2f64346` |
| Auto-trade | **disabled** (observation modda) |
| Risk | R=$10, leverage=10x, isolated, max 5 concurrent |

## API Endpoint Map (Lighter dramaları HL'de YOK)

| İhtiyaç | HL Method | Notlar |
|---------|-----------|--------|
| Bid/Ask | `info.l2_snapshot(name)` → `[bids, asks]` her level `{px, sz, n}` | ✅ Native, Lighter `orderBookOrders` drama'sı yok |
| Candles | `info.candles_snapshot(name, interval, start, end)` | ✅ 1m/5m/15m/1h/4h/1d/**1w** native (W-SAT hack yok) |
| Position fetch | `info.user_state(address)` → `marginSummary + assetPositions` | ✅ |
| Open orders | `info.open_orders(address)` | ✅ |
| Order placement | `exchange.order(name, is_buy, sz, limit_px, order_type, reduce_only)` | ✅ |
| Atomic SL+TP | `exchange.bulk_orders(grouping="normalTpsl")` | ✅ Tek call entry+SL+TP |
| Isolated leverage | `exchange.update_leverage(lev, name, is_cross=False)` | ✅ |

## WL Pair Coverage

Bot WL'i 21 pair (Bitget WL ile aynı). HL coverage:

| Kategori | Pair'ler | HL'de? |
|----------|----------|:------:|
| **Crypto** | BTC, ETH, SOL, XRP, TAO, HYPE, DOGE, PEPE→**kPEPE**, SUI, ADA, BNB, LINK, BCH, APT, DOT, NEAR, AAVE, AVAX | ✅ 18 |
| **Stocks** | TSLA, NVDA | ❌ HL native L1'de yok (`trade.xyz` 3rd-party gerekli) |
| **Commodities** | CL, XAU | ❌ HL native L1'de yok |

**Net**: HL bot 18 kripto pair tarıyor. TSLA/NVDA/CL/XAU sadece Bitget'te.

## k-Prefix Pairs (Önemli!)

HL bazı düşük-fiyatlı coinleri **1000x scaled** sürümle listeliyor:

| Bot Internal | HL Native | Çevirim |
|--------------|-----------|---------|
| `PEPE/USDT` | `kPEPE` | Fiyat ÷1000, size ×1000 |
| `BONK/USDT` | `kBONK` | Aynı (WL'de yok) |
| `SHIB/USDT` | `kSHIB` | Aynı (blacklist) |

Adapter `_HL_K_PREFIX_PAIRS` sözlüğü ile mapping yapıyor. Bot tarafı PEPE birimlerinde (PnL, R, zone), HL tarafına kPEPE-units olarak gönderiliyor.

## Database

Railway PostgreSQL service (Bitget'in DB'sinden ayrı). Bot startup'ta `DATABASE_URL` env var'dan bağlanır.

## Auto-Trade Re-enable Kriterleri

Şu an `auto_trade.enabled=false`. Açmak için:

1. HL hesabına ≥$100 USDC depozit (sermaye)
2. Bot 1-2 hafta observation modda stabil çalışsın (cycle log'larda hata yok, near-miss DB'ye yazıyor)
3. Bitget ile parity karşılaştırması: aynı setup'lar her iki botta da yakalanıyor mu (data feed timing)
4. Min 2 başarılı tracked_signal lifecycle (Lighter'daki gibi BBO drama yok ama yine doğrula)
5. Re-enable: `config.auto_trade.enabled=true`, R=$10, lev=10x, max 5 poz

## Lighter Dersleri Parity (19/19 ✅)

Lighter integration sırasında öğrendiğim 10 hata + 19 madde feature parity checklist HL'ye uygulandı (commit `cc7971d`):

- ALL_SCAN_TFS (1w dahil)
- SCAN_HIERARCHIES (scalp/swing/position)
- scan_pair() strict TF check (silent fallback yok)
- _1h_trade_combos / _4h_trade_concepts logic
- Dust filter MIN_POSITION_USDT=5
- Position manager false-SL fix (mark price + retry)
- Counter-trend exempt (ADA bypass)
- Chart endpoint string trade ID bridge
- nearmiss_tiers logic
- filtered_signals 4h dedup
- _active_setups + _remove_superseded_setups
- Dürüst score threshold 65 / RR 2.0 / TP cap'leri

Detay: [[decisions/2026-04-27-hl-integration]]

## Railway Deploy

- Service: `Hl_Trade` repo, `main` branch
- Database: PostgreSQL plugin (ayrı instance)
- ENV vars: `EXCHANGE=hyperliquid`, `HL_ACCOUNT_ADDRESS`, `HL_PRIVATE_KEY`, `HL_TESTNET=false`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `DATABASE_URL`, `PYTHONIOENCODING=utf-8`, `TZ=UTC`
- Auto-deploy: `main` push'da otomatik trigger
- İlk deploy: 2026-04-27 ~22:30 TR (19:30 UTC)
- Status: ✅ canlıda, cycle #1 başarılı

## Source

- HL Python SDK: https://github.com/hyperliquid-dex/hyperliquid-python-sdk
- HL Docs: https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api
- Adapter: `exchange/hyperliquid_exchange.py` (TradeAI-hl)
- Integration decision: [[decisions/2026-04-27-hl-integration]]
- Research plan: [[syntheses/2026-04-22-hl-3bot-research-plan]]
