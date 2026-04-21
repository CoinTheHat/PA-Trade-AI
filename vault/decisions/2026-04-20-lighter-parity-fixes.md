---
title: Lighter Parity Fixes — 1w tier, WL enforce, BE level, build opt
tags: [decision, lighter, parity, bug-fix, 2026-04]
date: 2026-04-20
status: active
related:
  - "[[decisions/2026-04-18-align-lighter-to-bitget]]"
  - "[[decisions/2026-04-18-lighter-wl-18-pairs]]"
  - "[[decisions/2026-04-20-first-live-auto-trade-and-be-level-fix]]"
  - "[[entities/exchanges/lighter]]"
---

# Lighter Parity Fixes (2026-04-20)

## Problem

Bitget ve Lighter bot'ları aynı 20 pair'i tarıyor ama dramatik sapıyorlardı:

| Metrik | Bitget | Lighter |
|--------|--------|---------|
| Son 3 gün tracked_signals | 6 gerçek | 1 shadow |
| DOT near-miss (3 gün) | 17 | 3 |
| NEAR near-miss | 10 | 5 |
| BCH near-miss | 1 | 7 |
| AVAX near-miss | 4 | 9 |
| Ortak trade | 0 | 0 |

Bot'lar aynı PA Engine, aynı concept'ler, aynı threshold kullanıyor ama kayıtlar tamamen ayrışıyordu.

## Root Cause (parity audit)

Derin teknik fark DEĞİL, **konfigürasyon drift**:

1. **Lighter'da 1w/2w swing hierarchy kapalıydı** (2026-04-18'te anchor drift yüzünden yorum satırına alınmıştı)
2. **Lighter pair_fetcher stock/metal pair'lerini whitelist'e rağmen tarıyordu** (SPY, QQQ, XAG, BRENTOIL, WTI leak)
3. **Lighter signal_tracker BE level** Bitget'te düzelttiğimiz bug'ın aynısı (`entry + 0.2R`) hâlâ vardı

## Fix (Commit `d8654fd` — Pa-Lighter.git/main)

**Not**: İlk push `lighter-integration` branch'ine gitti (yerel default), ardından Railway'in deploy branch'i olan `main`'e fast-forward edildi (`1984430..d8654fd`). Artık her iki branch de aynı HEAD'de.


### 1. 1w/1d/4h hierarchy geri açıldı

`scanner/market_scanner.py::SCAN_HIERARCHIES`:

```python
SCAN_HIERARCHIES = [
    {"htf": "4h", "mtf": "1h", "ltf": "15m", "cooldown": 300},
    {"htf": "1d", "mtf": "4h", "ltf": "1h",  "cooldown": 900},
    {"htf": "1w", "mtf": "1d", "ltf": "4h",  "cooldown": 3600},   # ← re-enabled
]
```

### 2. 1w için forced W-SAT resample

`exchange/lighter_exchange.py::get_ohlcv`:

- Lighter native 1w anchor Thu 00:00 UTC (Bitget Sat 16:00 UTC'den farklı)
- Fix: 1w için **her zaman 1d'den `W-SAT` rule ile resample** (native kullanma)
- Bitget anchor'una <1 gün yakınlık — HTF trend direction için yeterli

```python
_RESAMPLE_FALLBACK = {
    "1w": ("1d", "W-SAT"),   # Sat-anchored
}
```

### 3. Pair_fetcher whitelist enforce

`scanner/pair_fetcher.py::_fetch_from_lighter`:

```python
whitelist = getattr(self, "whitelist", set())
...
# Whitelist gate: if configured, skip anything not on it
if whitelist and symbol not in whitelist:
    continue
```

Eskiden: NON_CRYPTO_BASES (stocks/metals/indices) volume filtresini bypass ederdi ama WL kontrolü yoktu → SPY/QQQ/XAG/BRENTOIL/WTI gibi pair'ler config whitelist'te olmamasına rağmen taranırdı → scan evreni 30 → 40+ pair. WAF 405 daha sık tetikleniyordu.

### 4. BE level fix (Bitget'te uyguladığımızın Lighter aynası)

`dashboard/signal_tracker.py` — 4 call site:

| Satır | Eski | Yeni |
|-------|------|------|
| 283 (LONG ticker) | `price <= entry` | `price <= entry * 0.9999` |
| 296 (SHORT ticker) | `price >= entry` | `price >= entry * 1.0001` |
| 413 (LONG OHLCV) | `be_level = entry + risk * 0.2` | `be_level = entry * 0.9999` |
| 457 (SHORT OHLCV) | `be_level = entry - risk * 0.2` | `be_level = entry * 1.0001` |

Live `position_manager.py:601` zaten `entry * 0.9999`/`1.0001` kullanıyor (Bitget ile aynı yapı).

### 5. `.dockerignore` (build opt)

Build context 42MB → ~1-2MB. Railway upload hızlanır, image push süresi kısalır.

Exclude: `logs/` (29MB), `config/strategy_images/` (12MB), `scripts/`, `tests/`, `*.md` (README hariç), `*.png/jpg/html`, `.git`, vs.

**Kritik not**: `backtest/` EXCLUDE EDİLMEDİ — `scanner/market_scanner.py` runtime'da `resample_ohlcv`'u `backtest.system_backtester`'dan import ediyor.

## Bitget'e Dokunulmadı (user isteği)

Bunlar DA uygulanmalı ama kasıtlı ertelendi (Bitget production çalışıyor, bozma riski):
- Bitget config'e `ifvg_entry` direkt ekleme (env var drift riski)
- Bitget'e explicit whitelist (parity için gerekli ama risk)
- Bitget `auto_fetch` → static WL

## Doğrulama (deploy sonrası)

1. Lighter log'unda `1w forced-resample ... W-SAT` INFO satırı görünmeli (her pair için periyodik)
2. `DOT/USDT` için `PA_DBG` breakdown'ları artmalı (şimdi 0, ardından Bitget benzeri)
3. Near-miss counts parity tablosu yeniden çekilince DOT 17 vs 3 farkı büyük ölçüde kapanmalı
4. SPY/QQQ/XAG scan log'ları kaybolmalı (WL enforcement)
5. Build süresi 285s → ~200s civarına düşmeli (Railway overhead sabit kalır ama upload+image push kısalır)

## Açık Kaldı

- **OHLC microstructure** (H4 audit): DEX vs CEX wick farkı — indirgenemez. İzlenir, sayısallaştırılabilir (PARITY_LOG=1 ile 48 saat, `raw/parity-logs/` dump).
- **Lighter WAF 405** hala aktif — cache fix sıklığı azaltmış ama bitirmemiş. Sonraki iterasyonda daha sıkı backoff.
- **Auto-trade risk/lev** Lighter'da hâlâ R=$10/10x — Bitget R=$20/20x yapıldı. Parity için ya Lighter'ı artır ya Bitget'i düşür — ama sinyal üretimini etkilemez, ayrı karar.

## Kaynak

- Parity audit: general-purpose agent 2026-04-20
- Lighter log analizi: `logs.1776686423765.json` (1001 event, 10:46-11:58 UTC)
- DB queries: iki ayrı Railway instance (Bitget `yamabiko:11417`, Lighter `turntable:42638`)
