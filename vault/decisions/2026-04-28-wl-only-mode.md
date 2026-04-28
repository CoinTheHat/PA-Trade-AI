---
title: WL-Only Mode — Non-WL pair'ler hiç taranmaz
tags: [decision, pair_fetcher, performance, scanner, 2026-04]
date: 2026-04-28
status: active
related:
  - "[[entities/files/market_scanner]]"
  - "[[concepts/r_based_sizing]]"
---

# WL-Only Mode — Non-WL Pair'leri Tarama Listesinden Çıkar

## Karar

`PAIR_WHITELIST` env var set'liyse, `pair_fetcher.fetch_top_pairs()` **sadece WL pair'lerini** validate edip döner. Volume-based discovery + max_pairs filter'ı **WL boşken** çalışmaya devam eder.

User talebi (2026-04-28): "sadece wl pairları tarasın istriyorum anladın mı?"

Commit: `d12e0b2`

## Önce Neden Vardı?

Eski mantık (commit öncesi):
1. `fetch_tickers()` → tüm USDT swap pair'leri
2. Volume sort top `max_pairs=40`
3. `always_include` (BTC/ETH/SOL) ekle
4. WL set'liyse `pair_fetcher.py:84-87` log: "Whitelist active: N pairs (non-WL pairs → near-miss)"
5. Scanner pairs.json'daki TÜM 40+ pair'i tarar
6. Non-WL pair'lerden gelen sinyaller `market_scanner.py:2862-2884` ile **near-miss**'e route edilir (canlı işlem yok)

Yani non-WL pair'ler taranıyordu ama signal'leri canlı işleme dönüşmüyordu — sadece near-miss kayıt edilip outcome takip ediliyordu. **"Yeni pair keşif" mekanizması olarak kalmıştı.**

## Neden Kaldırıldı?

### 1. Non-WL Performans Veri Yetersiz
60 günlük `non_wl_volume_observation` reason'lı kayıt: **n=10, net=-1.11R**
- Çok az sample, anlamlı sonuç çıkmıyor
- Negatif yönde
- Yeni pair winner discovery rate yok denecek kadar düşük

### 2. CPU/DB Tasarrufu
- Bot 21 WL + 19 non-WL = 40 pair scan ediyordu
- 19 non-WL pair'in scan'i = boşa hesap (signal asla canlı çıkmaz)
- Her cycle 19 fazla OHLCV fetch + PA Engine score + filtered_signals yazımı
- ~%50 CPU/DB tasarrufu

### 3. Yeni Pair Test Yöntemi Daha Net
- WL'e ekle/çıkar = tam kontrol
- "Discovery" akışı yerine **deliberate** test akışı
- ChatGPT/Twitter/Hetzner backtest'ten gelen winner'ları manuel ekle

## Kod Değişikliği

`scanner/pair_fetcher.py` — `fetch_top_pairs()` early return:

```python
filter_cfg = self._get_filter_config()
whitelist = set(filter_cfg.get("whitelist", []))
self.whitelist = whitelist

# ── WL-ONLY MODE ──
if whitelist:
    logger.info("Whitelist active: %d pairs (WL-only mode — non-WL pairs skipped)", len(whitelist))
    valid_swap_symbols_wl = set(...)  # markets'tan
    wl_top_crypto, wl_stocks = [], []
    for pair in whitelist:
        # Symbol resolution + ticker validation
        try:
            t = await self.exchange.exchange.fetch_ticker(resolved)
            if t and t.get("last"):
                if base in NON_CRYPTO_BASES:
                    wl_stocks.append(pair)
                else:
                    wl_top_crypto.append(pair)
        except: ...
    return wl_top_crypto, wl_stocks

# (eski kod: volume-based discovery — WL boşken çalışır)
```

## Etki Kontrolü

### Önce
- pairs.json: 21 WL + 19 non-WL crypto + N stocks = ~40 pair
- Cycle başı OHLCV fetch: 40 × 6 TF = 240 request
- Signal stream: WL canlı + non-WL near-miss

### Sonra
- pairs.json: 21 WL crypto + stocks (TSLA/NVDA/CL) varsa
- Cycle başı OHLCV fetch: 21 × 6 TF = 126 request (~%47 azalma)
- Signal stream: sadece WL canlı (near-miss yine var, sadece WL pair'leri için)

## Geri Alma (eğer gerekirse)

```bash
# WL'i boşalt:
# Railway → Variables → PAIR_WHITELIST → boş
# Bot restart sonrası volume-based discovery aktif olur (eski davranış)
```

VEYA git revert `d12e0b2`.

## İzleme Plan

1 hafta sonra kontrol edilecek:
- Yeni pair winner var mı (WL dışında near-miss verisi azalacağı için kayıp riski)
- Cycle latency düştü mü
- DB write rate düştü mü
- Live signal stream Bitget+Lighter+HL'de kayıp var mı

## Kaynak

- User talebi 2026-04-28
- Bitget Railway env: `PAIR_WHITELIST=BTC/USDT,ETH/USDT,SOL/USDT,XRP/USDT,TAO/USDT,HYPE/USDT,DOGE/USDT,PEPE/USDT,SUI/USDT,TSLA/USDT,ADA/USDT,BNB/USDT,LINK/USDT,BCH/USDT,APT/USDT,NVDA/USDT,DOT/USDT,NEAR/USDT,AAVE/USDT,AVAX/USDT,CL/USDT` (21 pair)
- Lighter ve HL Railway env'lerinde de WL set'li → tüm botlar WL-only mode'a girer
