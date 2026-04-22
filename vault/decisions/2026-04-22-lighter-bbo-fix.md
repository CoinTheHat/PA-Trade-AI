---
title: Lighter BBO Fix — Real bid/ask via orderBookOrders + spread-based zone touch
tags: [decision, lighter, critical, api, 2026-04]
date: 2026-04-22
status: active
related:
  - "[[decisions/2026-04-22-lighter-auto-trade-off]]"
  - "[[decisions/2026-04-22-lighter-parity-round2]]"
  - "[[entities/exchanges/lighter]]"
---

# Lighter BBO Fix — Yanlış API Kullanımı

## Problem

Lighter setup'larından **2 tanesi** (`#2 COIN short, #3 SOL long`) fiyat zone'a girmeden expiry ile cancelled oldu. Bitget 1m OHLC ile karşılaştırma:
- SOL 4h pencere min low = 86.938 (Lighter) vs 86.924 (Bitget) → fark <%0.02
- SOL fiyat **58 dakika** zone [86.934 - 87.196] içinde kaldı
- Ama Lighter LimitWatcher zone touch'ı yakalamadı

## Root Cause — Yanlış API Endpoint

Direkt Lighter REST API probe sonucu:

**`/api/v1/orderBookDetails` (kullanıyorduk):**
```
Response alanları: symbol, market_id, last_trade_price, daily_price_low/high,
                   daily_volume, fees, decimals, margin_fractions, ...
→ bid/ask yok
```

**`/api/v1/orderBookOrders` (kullanmıyorduk):**
```json
{
  "asks": [{"price": "88.713", ...}],   ← BEST ASK
  "bids": [{"price": "88.705", ...}],   ← BEST BID
  "total_asks": 5, "total_bids": 5
}
```

`get_ticker()` sadece `orderBookDetails` çağırıyordu → `ticker.bid = ticker.ask = ticker.last` (stale `last_trade_price` kopyası).

Eski TODO comment: *"For tighter bid/ask, use order_book_orders separately (costs more — skip here)"*. Bu "skip" kararı asıl bug kaynağıydı — LimitWatcher doğru fiyat kaynağı olmadan çalışıyordu.

## Fix (Commit `e7d31f3`, Pa-Lighter.git/main)

### Part A — `get_ticker` → 2 API call, real BBO

```python
async def get_ticker(self, symbol: str, force_fresh: bool = False) -> Ticker:
    # ...
    # 1) orderBookDetails for last/OHLC
    resp = await self.order_api.order_book_details(market_id=m["market_index"])
    last = float(d.last_trade_price or 0)

    # 2) orderBookOrders for real top-of-book
    bid = ask = last  # safe default
    try:
        bbo = await self.order_api.order_book_orders(market_id=m["market_index"], limit=1)
        if bbo.bids:
            bid = float(bbo.bids[0].price)
        if bbo.asks:
            ask = float(bbo.asks[0].price)
    except Exception as e:
        # Graceful degradation
        if m["_bbo_fail_count"] % 50 == 1:
            logger.warning("TICKER_BBO_FAIL: %s ... err=%s", symbol, e)
```

**API load**: 2x (her ticker 2 call). Mitigation: **10s in-memory cache** eklendi.

### Part B — LimitWatcher spread-based zone touch

```python
# Eski (stale last'a açık):
if not setup.price_in_zone(ticker.last):
    continue

# Yeni (last VEYA spread zone'u kesiyor):
td = ticker_details.get(setup.pair, {})
bid = td.get("bid") or price
ask = td.get("ask") or price
last_in_zone = setup.price_in_zone(price)
spread_touches_zone = (bid <= setup.entry_zone_high and ask >= setup.entry_zone_low)
in_zone = last_in_zone or spread_touches_zone

if not in_zone:
    continue
```

Spread zone'u kapsıyorsa (`bid <= zone_high AND ask >= zone_low`) zone'a dokunulmuş sayılır. Bu, last_trade_price stale kaldığında bile doğru tetiklemeyi sağlar.

## Log Örneği (Beklenen)

```
LW_TICKER: SOL/USDT last=87.200 bid=87.190 ask=87.201
LW_CHECK: SOL/USDT long last=87.200 bid=87.190 ask=87.201
          zone=[86.934-87.196] last_in=False spread_touch=True dist=0.000%
```

`last_in=False, spread_touch=True` — bid zone içine düştü, last hâlâ zone dışında. Eski kod bunu **kaçırırdı**, yeni kod yakalar.

## Değişen Dosyalar

- `exchange/lighter_exchange.py` — get_ticker refaktör (99 satır diff)
- `scanner/market_scanner.py::_monitor_loop` — spread-based zone touch

## İzleme Göstergeleri

1. `TICKER_BIDASK_FALLBACK` log'u **artık çıkmamalı** (gerçek bid/ask geliyor)
2. `LW_CHECK` log'larında `bid != last` ve `ask != last` değerleri görmeli
3. `spread_touch=True` durumunda trade tetiklenmeli
4. Yeni setup'larda cancelled oranı düşmeli

## Alternatif Düşünüldü

- **OHLC-based LimitWatcher**: `get_ohlcv("1m", limit=3)` son bar low/high ile zone check. API call eklemez, cache'li. Ama "son bar" ile "şu an" arasında 1 dakika gecikme. Reddedildi — BBO yaklaşımı daha gerçek zamanlı.

- **`recentTrades` endpoint**: Sadece son trade'ler, zaten `last_trade_price` ile aynı bilgi.

## Kaynak

- Lighter REST API probe: `https://mainnet.zklighter.elliot.ai/api/v1/*`
- Doc: https://apidocs.lighter.xyz/reference/orderbookapi
- Live log analizi: SOL/COIN cancelled setup + `TICKER_BIDASK_FALLBACK` 29 pair'de
- Commit: `e7d31f3`
