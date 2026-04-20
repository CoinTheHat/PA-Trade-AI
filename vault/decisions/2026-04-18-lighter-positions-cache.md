---
title: Lighter positions cache (WAF 405 fix)
tags: [decision, lighter, bugfix, 2026-04]
date: 2026-04-18
status: active
related:
  - "[[entities/exchanges/lighter]]"
  - "[[entities/exchanges/bitget]]"
  - "[[concepts/r_based_sizing]]"
  - "[[decisions/2026-04-14-auto-trade-r10-20x]]"
---

# Lighter positions cache (CloudFront WAF fix)

## Sorun

Live log'da (2026-04-18, ~1 saat penceresi) 5 kez hata yakalandı:

```
execution.position_manager ERROR: Failed to fetch positions: (405)
HTTP response headers: ... 'x-amzn-waf-action': 'captcha' ...

dashboard.web_server ERROR: positions API: fetch failed: (405)
```

- **Kök sebep**: `dashboard/web_server.py` ve `execution/position_manager.py` her ikisi de saniyeler içinde `get_open_positions()` çağırıyor. Lighter API CloudFront arkasında → bursty traffic WAF'ı "bot" olarak görüp CAPTCHA (HTTP 405) döndürüyor.
- **Bitget'te yok**: Bitget adapter zaten 15s cache kullanıyor (`ACCOUNT_CACHE_TTL`).

## Etki

- Dashboard anlık "no positions" gösterir (UI glitch)
- Position manager TP1/BE/TP2 cycle'ı 1 iter gecikir (önemsiz)
- ⚠️ **Teorik risk**: `_handle_signal` duplicate-pair check boş liste alırsa aynı pair'e ikinci poz açabilir — zaten `force_fresh=True` kullandığı için bu path cache'i bypass etmeli.

## Fix

`exchange/lighter_exchange.py::get_open_positions()` Bitget pattern'ine aligned:

1. **15s cache** (`POSITIONS_CACHE_TTL`, Bitget'teki `ACCOUNT_CACHE_TTL=15` ile aynı)
2. **`force_fresh=True`** parametresi → pre-trade duplicate check bypass eder
3. **405/CAPTCHA retry** (1 kez, 3s backoff)
4. **Stale cache fallback** — persistent fail'de boş liste değil, son bilinen pozisyonlar döner (false-empty → duplicate poz riskini sıfırlar)
5. **Symbol filter cache-aware** — Lighter SDK full-account döndürüyor, symbol filter cache üzerinden uygulanır

## Eski Signature (hatalıydı)

```python
async def get_open_positions(self, symbol: Optional[str] = None) -> list[Position]:
```

Scanner `get_open_positions(force_fresh=True)` çağırıyordu (line 2933) → OLD Lighter'da TypeError verir, auto-trade crash olurdu. İlk gerçek sinyal tetiklenseydi yakalanacaktı, şans eseri henüz olmadı.

## Yeni Signature

```python
async def get_open_positions(
    self, symbol: Optional[str] = None, force_fresh: bool = False,
) -> list[Position]:
```

## Bitget ↔ Lighter Position Fetch Farkı

| Özellik | Bitget (CCXT) | Lighter (SDK) |
|---------|---------------|---------------|
| Fetch method | `exchange.fetch_positions([symbol])` — server-side filter | `account_api.account(by="index", ...)` — full account, no server filter |
| Cache TTL | 15s (`ACCOUNT_CACHE_TTL`) | 15s (`POSITIONS_CACHE_TTL`) ✅ aligned |
| `force_fresh` | ✅ vardı | ✅ şimdi var |
| Rate-limit koruması | CCXT throttle | WAF (CloudFront) |
| Cache kapsamı | Symbol=None için, `force_fresh=False` ise | Lighter full-account döndürüyor → her çağrı aynı cache'i populate eder, symbol filter post-hoc |

Davranış artık fonksiyonel olarak aynı: **duplicate check `force_fresh=True` ile daima taze**, dashboard/lifecycle ise 15s cache'den serve edilir.

## Commit

- Repo: `Pa-Lighter.git`
- Commit: `1984430` (lighter-integration → main)

## Doğrulama

Deploy sonrası beklenti:
- Log'da `Failed to fetch positions: (405)` sıklığı sıfıra yakın
- Nadiren 405 yakalarsa retry/backoff yazar, sonuç normal dönecek
- Dashboard "no positions" flash'lemez
