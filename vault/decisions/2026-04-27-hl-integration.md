---
title: Hyperliquid (HL) Bot Integration — Railway Deployed
tags: [decision, hyperliquid, integration, deployed, 2026-04]
date: 2026-04-27
status: active
related:
  - "[[entities/exchanges/hyperliquid]]"
  - "[[syntheses/2026-04-22-hl-3bot-research-plan]]"
  - "[[decisions/2026-04-22-lighter-bbo-fix]]"
  - "[[decisions/2026-04-22-lighter-parity-round2]]"
---

# HL Integration — Railway Deployed (2026-04-27)

## Karar

3-bot mimarisi tamamlandı: **Bitget + Lighter + Hyperliquid**. HL adapter yazıldı, lokal smoke test geçti, GitHub repo açıldı, gerçek mainnet'e bağlandı.

## Setup

| Bileşen | Detay |
|---------|-------|
| Repo | `https://github.com/CoinTheHat/Hl_Trade.git` |
| Lokal klasör | `C:\Users\atknl\Desktop\TradeAI-hl\` |
| Branch'ler | `main` (deploy) + `hl-integration` (dev) |
| Account | `0xede68859f86adb39a2cba7b09f85ddbdb2f64346` |
| Network | Mainnet |
| Auto-trade | **disabled** (observation modda başlıyor) |

## Adapter — `exchange/hyperliquid_exchange.py` (~500 satır)

Lighter adapter template alındı, HL SDK'ya port edildi. Anahtar farklar:

### ✅ Lighter'daki Drama'lar Yok
1. **Native L2 bid/ask** — `info.l2_snapshot()` direkt bid/ask, ek API call yok (Lighter `orderBookOrders` drama'sı yok)
2. **Native 1w candles** — `candles_snapshot(name, "1w", ...)` direkt çalışıyor (Lighter W-SAT resample hack yok)
3. **Atomic SL+TP** — `bulk_orders(grouping="normalTpsl")` tek call'da entry+SL+TP
4. **Pair coverage** — 230 perp listed (Lighter ~50)

### ⚠️ HL-Spesifik Detaylar
1. **k-prefix pairs**: `PEPE → kPEPE` (1000x scaled). Adapter içinde mapping:
   - Bot internal: `PEPE/USDT` → HL native: `kPEPE`
   - Price: HL'de 1000x daha yüksek → adapter ÷1000 yapıyor (bot tarafı PEPE units)
   - Size: HL'de 1000x daha küçük → adapter ×1000 (bot tarafı coin units)
2. **SDK SYNCHRONOUS** — `run_in_executor` ile async-wrap edildi
3. **Stocks/forex/commodities yok** — TSLA/NVDA/CL/XAU HL native L1'de değil (`trade.xyz` 3rd-party DEX gerekir, scope dışı)

### Pair Mapping Tablosu

| Bot Internal | HL Native | Notlar |
|--------------|-----------|--------|
| BTC/USDT | BTC | szDecimals=5, max 40x |
| ETH/USDT | ETH | szDecimals=4, max 25x |
| SOL/USDT | SOL | szDecimals=2, max 20x |
| PEPE/USDT | **kPEPE** | 1000x scaling |
| TSLA/USDT | ❌ blacklist | HL'de yok |
| NVDA/USDT | ❌ blacklist | HL'de yok |
| CL/USDT | ❌ blacklist | HL'de yok |
| XAU/USDT | ❌ blacklist | HL'de yok |

## Config Değişiklikleri (`config/config.json`)

```json
{
  "auto_trade": {
    "enabled": false,           // observation mode
    "risk_r_usdt": 10.0,         // Lighter benzer
    "leverage": 10,
    "max_concurrent_positions": 5,
    "max_notional_usdt": 500.0,
    "max_margin_usdt": 100.0
  },
  "markets.crypto.default_exchange": "hyperliquid",
  "_1h_trade_pairs": [],          // boş (TSLA/NVDA/CL HL'de yok)
  "_1h_trade_combos": {},
  "_nearmiss_pairs": [],
  "pair_filter": {
    "auto_fetch": false,         // HL pair listesi sabit (whitelist)
    "max_pairs": 30,
    "blacklist": ["TSLA/USDT", "NVDA/USDT", "CL/USDT", "XAU/USDT", ...],
    "whitelist": [
      "BTC/USDT","ETH/USDT","SOL/USDT","XRP/USDT","TAO/USDT",
      "HYPE/USDT","DOGE/USDT","PEPE/USDT","SUI/USDT","ADA/USDT",
      "BNB/USDT","LINK/USDT","BCH/USDT","APT/USDT","DOT/USDT",
      "NEAR/USDT","AAVE/USDT","AVAX/USDT"
    ]
  }
}
```

## Exchange Selection

`scanner/market_scanner.py::_init_exchange()` güncellendi:
```python
env_exchange = os.environ.get("EXCHANGE", "").lower().strip()
if exchange_id in ("hyperliquid", "hl"):
    from exchange.hyperliquid_exchange import HyperliquidExchange
    self.exchange = HyperliquidExchange()
else:
    from exchange.ccxt_exchange import CCXTExchange
    ...
```

`.env` ile `EXCHANGE=hyperliquid` set edildi.

## Lighter Dersleri Parity Checklist (18/19 ✅)

Vault'taki Lighter parity lessons (10 ders + 19 madde):

| # | Madde | Durum |
|---|-------|:-----:|
| 1 | `ALL_SCAN_TFS` 1w dahil | ✅ |
| 2 | `SCAN_HIERARCHIES` 1w/1d/4h position dahil | ✅ |
| 3 | `scan_pair()` strict TF check (silent fallback yok) | ✅ (line 971-973) |
| 4 | `_1h_trade_combos` logic | ✅ kod mevcut, config boş |
| 5 | `_4h_trade_concepts` logic | ✅ |
| 6 | Dust filter `MIN_POSITION_USDT=5` | ✅ |
| 7 | Position manager false-SL fix (mark price + retry) | ✅ |
| 8 | Counter-trend exempt (ADA bypass) | ✅ |
| 9 | Chart endpoint string trade ID bridge | ✅ |
| 10 | `nearmiss_tiers` logic | ✅ |
| 11 | `filtered_signals` 4h dedup | ✅ |
| 12 | `_active_setups` + `_remove_superseded_setups` | ✅ |
| 13 | `pa_engine_min_score=65` | ✅ |
| 14 | `tp1_cap_r=0.8`, `tp2_cap_r=2.5` | ✅ |
| 15 | `auto_trade.enabled=false` (observation) | ✅ |
| 16 | `default_exchange=hyperliquid` | ✅ |
| 17 | TSLA/NVDA/CL/XAU blacklist | ✅ |
| 18 | ADA counter_trend bypass | ✅ |
| 19 | Pair name mapping (kPEPE) | ✅ |

**Tek minor**: scan_pair'de strict check Bitget'tekiyle aynı pattern (line 971-973 `if any(df_dict.get(tf) is None ...)`). `analyze_pair`'a da ekstra strict check eklendi (defensive).

## Smoke Test Sonuçları

```
✅ connect: 230 markets loaded
✅ get_balance: $0.00 (hesap boş, beklenen)
✅ get_open_positions: 0
✅ get_ticker BTC: bid=76883 ask=76884 (native L2)
✅ get_ticker PEPE: bid=3.8160e-06 ask=3.8170e-06 (k-pair scale-down çalışıyor)
✅ get_ohlcv BTC 15m: 100 bars
✅ get_ohlcv PEPE 1h: scale-down doğru
✅ get_ohlcv ETH 1w: 3 bars (native!)
✅ Bot init + scanner: HL adapter doğru kullanılıyor
```

## Lokal Test Sonuçları (2026-04-27 ~20:00-22:30 TR)

Bot 67 cycle, ~1.5 saat lokal çalıştı:
- 18 pair × 3 hierarchy başarıyla scan edildi
- Cycle başı 15-33s (cooldown'lara bağlı)
- 0 setup (piyasa stabil olduğu için), 0 hata, 0 crash
- 0 RangeIndex.tz crash, 0 429 throttle
- DB warning'leri (DATABASE_URL boştu) — Railway deploy'da çözüldü

İlk run hatalarından 3 fix yapıldı (commit `0576f2b`):
1. `pairs.json` 18 HL-only pair'e güncellendi (Bitget 59 pair listesi yerine)
2. `_empty_ohlcv()` UTC tz-aware DataFrame döndürüyor (RangeIndex crash fix)
3. OHLCV semaphore(4) + 100ms gap + 429 retry (CloudFront throttle fix)

## Railway Deploy (2026-04-27 22:30 TR)

Deploy başarılı — log'da:
```
[2026-04-27 19:30:31] Starting MarketScanner...
[2026-04-27 19:30:31] Connected to PostgreSQL (pool: 2-10)
[2026-04-27 19:30:36] Telegram bot started
[2026-04-27 19:30:38] Bot started: 18 pairs (18 crypto, 0 stocks, 0 forex)
[2026-04-27 19:30:38] Scan cycle #1 — crypto+stocks(18p)
[2026-04-27 19:31:00] Analysis cycle #1 complete — 0 setups stored
```

ENV vars (Railway'e girildi):
```
EXCHANGE=hyperliquid
HL_ACCOUNT_ADDRESS=0xede68859f86adb39a2cba7b09f85ddbdb2f64346
HL_PRIVATE_KEY=0x98e2950fb51d7f3cd9caa05cf6bd4afda4f598c47b4d079f5c2bdbb104d2e589
HL_TESTNET=false
HL_VAULT_ADDRESS=  (boş — direct wallet, vault değil)
TELEGRAM_BOT_TOKEN=8711561914:AAGq6TJ6GoaxtLIDvHXyN7a9gbmW3TLKIxg
TELEGRAM_CHAT_ID=-1003994889207
DEEPSEEK_API_KEY=  (boş — AI commentary opsiyonel)
PAIR_WHITELIST=  (boş — config'den okur)
PYTHONIOENCODING=utf-8
PYTHONUTF8=1
TZ=UTC
DATABASE_URL=  (Railway PostgreSQL plugin reference)
```

PostgreSQL plugin Railway project'e eklendi, `DATABASE_URL` reference ile bağlandı (ayrı DB instance, Bitget+Lighter'dan).

## Sonraki Adımlar (Tamamlanan)

1. ~~**Telegram channel verify**~~ ✅ ENV'de set
2. ~~**Lokal bot run** (1-2 saat) → setup üretimi gözlemle~~ ✅ 67 cycle, 0 hata
3. ~~**Railway deploy**~~ ✅ canlı
4. ~~**Auto-trade KAPALI**~~ ✅ observation modda

## Bekleyen

1. **Sermaye yatır** — HL hesabına USDC depozit (~$50-100 başlangıç, observation için $0 da yeterli)
2. **1-2 hafta gözlem** — setup üretimi, false-positive'ler, parity Bitget ile
3. **Auto-trade re-enable** — kriterler [[entities/exchanges/hyperliquid]] içinde
4. **Bitget'e parity port** — analyze_pair strict TF check (Bitget master'da hâlâ yok, HL'de ekledim)
5. **Volume threshold auto-fetch** — opsiyonel, HL adapter'a `fetch_top_pairs_by_volume` eklenebilir (info.meta_and_asset_ctxs ile dailyVolume okur)

## Açık Sorular

- TSLA/NVDA/CL/XAU coverage için `trade.xyz` integration → backlog
- HL fee structure — current taker/maker rates (research gerekli, gerçek trade öncesi doğrula)
- HL rate limits — l2_snapshot poll interval emin değil, gözle WAF/throttle olur mu

## Kaynak

- HL Python SDK: https://github.com/hyperliquid-dex/hyperliquid-python-sdk
- HL Docs: https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api
- Plan: [[syntheses/2026-04-22-hl-3bot-research-plan]]
- Lighter dersleri: [[syntheses/2026-04-22-lighter-vs-bitget-chatgpt-audit]]
