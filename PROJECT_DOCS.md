# TradeAI - Proje Dokumantasyonu

> ICT/SMC tabanlı otomatik trading bot. Python, asyncio, PostgreSQL, Telegram.

---

## Dizin Yapisi

```
TradeAI/
├── main.py                    # Entry point → MarketScanner.start()
├── scanner/
│   ├── market_scanner.py      # Ana orkestrator — tarama, sinyal, izleme
│   └── pair_fetcher.py        # Hacim bazli pair otomatik listeleme
├── core/                      # SMC/ICT analiz modulleri
│   ├── pa_engine.py           # ★ Ana karar motoru — 12 konsept matcher
│   ├── signal_engine.py       # Strateji orkestratoru + core analysis pipeline
│   ├── market_structure.py    # Swing, BOS, CHoCH, trend
│   ├── fvg_detector.py        # Fair Value Gap
│   ├── order_block.py         # Order Block + Breaker Block
│   ├── liquidity.py           # Likidite havuzlari, sweep, equal H/L
│   ├── ftr_detector.py        # Fair Trade Range
│   ├── ote_detector.py        # OTE (Fibonacci golden zone)
│   ├── range_detector.py      # Range/konsolidasyon tespiti
│   ├── structure_patterns.py  # Quasimodo (QML)
│   ├── candle_patterns.py     # Engulfing, pinbar, inside bar, displacement
│   ├── sr_channels.py         # Support/Resistance kanallari
│   ├── volume_profile.py      # VPOC hesaplama
│   ├── session_tracker.py     # London/NY seans, kill zone, daily bias
│   ├── confidence_scorer.py   # Sinyal guven skoru (0-100)
│   ├── level_scorer.py        # S/R seviye skorlama
│   ├── risk_manager.py        # Pozisyon boyutu, R/R, validasyon
│   ├── database.py            # PostgreSQL asyncpg baglantisi
│   ├── config_manager.py      # Config yukleme + hot reload
│   ├── rate_limiter.py        # Token bucket rate limiting
│   ├── resilience.py          # Circuit breaker, connection monitor
│   └── utils.py               # Logger, validate_ohlcv, config loader
├── strategies/                # PA Engine'in kullandigi stratejiler + legacy (pasif)
│   ├── base_strategy.py       # Abstract base class + DOL target sistemi
│   ├── pa_breakout_retest.py  # Breaker retest (PA Engine)
│   ├── pa_qml.py              # Quasimodo reversal (PA Engine)
│   ├── po3_crypto.py          # PO3 AMD crypto (PA Engine)
│   ├── po3_forex.py           # PO3 AMD forex (PA Engine)
│   ├── sweep_mss_fvg.py       # Liq sweep reversal (PA Engine)
│   ├── ob_fvg_confluence.py   # Dragon fruit OB+FVG (PA Engine)
│   ├── pa_fakey.py            # (legacy, pasif)
│   ├── pa_pullback_confirmation.py  # (legacy, pasif)
│   ├── unicorn_model.py       # (legacy, pasif)
│   ├── funding_rate_squeeze.py     # (legacy, pasif)
│   ├── oi_divergence.py       # (legacy, pasif)
│   ├── silver_bullet.py       # (legacy, pasif)
│   ├── trend_pullback.py      # (legacy, pasif)
│   └── vpoc_fvg_confluence.py # (legacy, pasif)
├── exchange/
│   ├── base_exchange.py       # Abstract exchange interface
│   ├── ccxt_exchange.py       # CCXT wrapper (Binance, Bybit, OKX, Bitget)
│   ├── mt5_exchange.py        # MetaTrader5 (forex)
│   └── twelvedata_exchange.py # TwelveData REST API (forex)
├── execution/
│   ├── order_manager.py       # Emir acma (SL/TP ile)
│   ├── position_manager.py    # Pozisyon yonetimi, trailing stop
│   └── trade_journal.py       # Trade kaydi (DB + JSON fallback)
├── notifications/
│   ├── telegram_bot.py        # Telegram bot komutlari
│   ├── approval_handler.py    # Kullanici onay akisi
│   ├── signal_formatter.py    # Sinyal formatlama
│   └── chart_generator.py     # Grafik uretimi
├── dashboard/
│   ├── web_server.py          # aiohttp server (port 8080)
│   ├── signal_tracker.py      # Sinyal sonuc takibi
│   └── index.html             # Frontend
├── ai/
│   ├── llm_provider.py        # LLM abstraction (DeepSeek, OpenAI, Anthropic, Grok)
│   └── market_commentator.py  # AI yorum uretici (karar vermiyor, sadece yorum)
├── config/
│   ├── config.json            # Ana config
│   ├── risk_config.json       # Risk limitleri
│   ├── pairs.json             # Taranacak pairler
│   └── exchanges.json         # Exchange API anahtarlari
├── db/                        # Veritabani migration/sema
├── backtest/                  # Backtesting framework
├── tests/                     # Pytest test suite
└── scripts/                   # Yardimci scriptler
```

---

## Sistem Akisi

```
main.py → MarketScanner.start()
  │
  ├─ _analysis_loop() ──────── Her 60s (intraday), 15m (swing), 1h (position)
  │   ├─ Pair listesini al (pair_fetcher veya pairs.json)
  │   ├─ Her pair icin:
  │   │   ├─ Exchange'den OHLCV cek (HTF + MTF + LTF)
  │   │   ├─ signal_engine.run_core_analysis() → Tum core modulleri calistir
  │   │   ├─ PA Engine scan() → Zone toplama + 12 konsept matcher
  │   │   ├─ En iyi match sec (skor >= 70, RR >= 2.0, post-cap RR re-filter)
  │   │   ├─ AI commentary uret (DeepSeek, sadece yorum)
  │   │   └─ TradeSetup olustur → active_setups listesine ekle
  │   └─ Dashboard guncelle + DB'ye kaydet
  │
  ├─ _monitor_loop() ───────── Her 15s
  │   ├─ active_setups listesini tara
  │   ├─ Guncel fiyat → entry zone icinde mi?
  │   ├─ Evet → Telegram bildirim gonder
  │   └─ Opsiyonel: auto_trade aciksa emir ac
  │
  ├─ _signal_outcome_loop() ── Her 15s
  │   ├─ Aktif sinyallerin TP/SL durumunu kontrol et (15m mum verisi)
  │   ├─ TP ONCE kontrol edilir, SL SONRA (ayni mumda TP+SL → TP kazanir)
  │   ├─ TP1 hit → SL breakeven'a (entry) tasinir (DB'de)
  │   └─ DB guncelle (tp1_hit, tp2_hit, sl_hit, breakeven, highest_rr)
  │
  ├─ _position_monitor_loop()  Her 30s
  │   ├─ Acik pozisyonlari kontrol et
  │   └─ Trailing stop, breakeven yonetimi
  │
  └─ _connection_monitor_loop() Her 60s
      └─ DB, exchange, Telegram saglik kontrolu
```

---

## PA Engine (Karar Motoru)

**Dosya:** `core/pa_engine.py`

PA Engine projenin TEK karar vericisi. AI karar vermiyor, sadece yorum yaziyor.

### 2 Asama: Zone Toplama → Pattern Matching

**1) Zone Toplama (`_collect_zones`)**
Her timeframe icin su zone'lari toplar:
- Order Block (OB) → `zone_type="ob"`
- Breaker Block → `zone_type="breaker"`
- Fair Value Gap (FVG) → `zone_type="fvg"`
- Fair Trade Range (FTR) → `zone_type="ftr"`
- Quasimodo (QML) → `zone_type="qml"`
- S/R Channels → `zone_type="sr"`
- OTE (Fibonacci) → `zone_type="ote"`
- Range → `zone_type="range"`

Her zone: `{zone_type, direction, top, bottom, timeframe, age, strength, source_data}`

**2) 12 Konsept Matcher (Scoring v2)**

| Tier | Konsept | Base Skor | Matcher | Mantik |
|------|---------|-----------|---------|--------|
| T1 | dragon_fruit | 82 | `_match_dragon_fruit` | OB + FVG overlap zone'da giris |
| T1 | liq_sweep_reversal | 79 | `_match_liq_sweep_reversal` | SFP: Likidite sweep + wick rejection |
| T2 | ob_retest | 75 | `_match_ob_retest` | OB midpoint giris + LTF onay |
| T2 | qml_pattern | 74 | `_match_qml_pattern` | Quasimodo seviye retest |
| T2 | ote_retest | 73 | `_match_ote_retest` | Fibonacci golden zone (0.5-0.65) + S&D confluence |
| T3 | breaker_retest | 72 | `_match_breaker_retest` | Breaker block retest |
| T3 | tt3 | 71 | `_match_tt3` | 3 Tap likidite (tap1→tap2 sweep→tap3 no sweep) |
| T3 | ftr_retest | 71 | `_match_ftr_retest` | FTR zone retest + LTF onay |
| T4 | failure_swing | 68 | `_match_failure_swing` | OB (ana) veya MB (alternatif) giris |
| T4 | range_bounce | 67 | `_match_range_bounce` | Range sinir bounce/fakeout |
| T4 | po3_amd | 66 | `_match_po3_amd` | PO3: Range→Sapma→Genisleme (Alfa Crypto) |
| — | pa_fvg_continuation | — | (kaldirildi) | FVG tek basina giris ICT'ye uygun degil |

**Config Alias Mapping** (`active_concepts` → PA Engine matcher):
```
sweep_fvg → liq_sweep_reversal
po3_crypto → po3_amd
breakout_retest → breaker_retest
```

### Skorlama Sistemi (v2)

```
final_score = base_score + bonuses (cap +20) - penalties
```

**Bonuslar:**
- HTF trend alignment: +4
- MTF trend alignment: +3
- LTF trend alignment: +2
- Zone confluence: +3/zone (max 6)
- Recent sweep: +4
- Displacement: +3
- Premium/discount zone: +2
- Zone quality (high): +3, (medium): +2
- HTF zone: +2
- OTE entry: +2
- Kill zone session: +3

**Double-counting onlemi:**
- dragon_fruit → zone_confluence bonus atlanir
- liq_sweep → recent_sweep bonus atlanir
- ote_retest → ote_entry bonus atlanir

**Dynamic zone_touch threshold:** `base_score + 5` (sabit 78 degil)

**Hard Reject:**
- Skor < 70 → red
- R/R < 2.0 → red (post-cap weighted RR)
- HTF trend karsi yonlu → red
- BTC trend karsi yonlu (altcoinler icin) → red
- Counter-trend range_bounce → red

### SL/TP Hesaplama

**Genel (konsepte gore degisir):**
```
SL: Zone dis kenari + ATR buffer
TP: DOL (Draw on Liquidity) hedefleri — maks 2 TP
```

**OB Retest (guncel):**
- Entry = zone midpoint (OTE-style)
- SL = zone dis kenari + 0.3 ATR buffer
- Risk cap: %3 max (entry/risk)
- TP: find_dol_targets() — MIN_TARGET_SCORE=4, en az 2 hedef yoksa skip

**_cap_take_profits (scan() icinde tum konseptlere uygulanir):**
- TP1: maks 1.5R (DOL < 1.5R ise DOL kalir)
- TP2: ilk DOL > TP1, maks 4.0R. Bulunamazsa 2.5R fallback
- Weighted RR = 0.5 × TP1_RR + 0.5 × TP2_RR
- Post-cap re-filter: weighted RR < 2.0 olanlar elenir

**Konsept-ozel SL/TP kuralları:**
- **PO3 AMD**: SL = range siniri + ATR*0.2, TP1 = range karsi tarafi, TP2 = range genisliginin %50 otesi
- **FTR Retest**: SL = FTR mumunun wick ucu (igne)
- **Failure Swing**: OB veya MB zone + ATR buffer
- **TT3**: SL = tap2 extreme (2. hareketin tepe/dibi)

### DOL (Draw on Liquidity) Target Sistemi

**Dosya:** `strategies/base_strategy.py` → `find_dol_targets()`

TP hedefleri oncelik sirasina gore (MIN_TARGET_SCORE=4, swing(2) haric):

| Oncelik | Kaynak | Skor | Aciklama |
|---------|--------|------|----------|
| 1 | Equal Highs/Lows | 10 | En guclu likidite havuzu |
| 2 | Unswept Liquidity | 8 | Henuz sweep edilmemis likidite |
| 3 | Opposing OB/FVG | 6 | Karsi yondeki OB ve FVG zone'lari |
| 4 | S/R Channels | 5 | `sr_channels.get_sr_channels()` zone merkezleri |
| 5 | Session Extremes | 4 | London/NY seans uclari |
| ~~6~~ | ~~Swing Levels~~ | ~~2~~ | ~~MIN_TARGET_SCORE=4 ile filtrelendi~~ |

**Maks mesafe:** 8 ATR (cok uzak TP'leri engeller)
**Maks hedef:** 2 (TP1 + TP2). Fallback YOK — yeterli hedef yoksa trade uretilmez.
**FVG TP hedefi olarak kullanilir, giris modeli olarak KULLANILMAZ.**
OB+FVG confluence = dragon_fruit konsepti (tek gecerli FVG giris kullanimi).

---

## Core Moduller - Fonksiyon Referansi

### market_structure.py

| Fonksiyon | Cikti Kolonlari | Aciklama |
|-----------|-----------------|----------|
| `detect_swing_points(df, swing_length=5)` | `swing_high`, `swing_low`, `swing_level` | Swing yuksek/dusuk noktalar |
| `detect_bos(df, swing_length=5)` | `bos` (1/-1/0), `bos_level` | Break of Structure |
| `detect_choch(df, swing_length=5)` | `choch` (1/-1/0), `choch_level` | Change of Character |
| `determine_trend(df)` | `trend` (1/-1/0) | BOS+CHoCH'dan trend yonu |
| `get_last_bos(df)` | dict veya None | Son BOS {direction, level, index} |
| `get_last_choch(df)` | dict veya None | Son CHoCH |
| `get_last_structure_event(df)` | dict veya None | Son BOS veya CHoCH |
| `get_swing_levels(df, lookback=50)` | dict | {swing_highs: [], swing_lows: []} |

### fvg_detector.py

| Fonksiyon | Cikti | Aciklama |
|-----------|-------|----------|
| `detect_fvg(df, atr_threshold=0.5)` | `fvg`, `fvg_top`, `fvg_bottom` | FVG tespit |
| `check_fvg_mitigation(df)` | `fvg_mitigated`, `fvg_mitigation_pct` | FVG kapanma kontrolu |
| `get_active_fvgs(df, lookback=100)` | list[dict] | Aktif (kapanmamis) FVG'ler |

### order_block.py

| Fonksiyon | Cikti | Aciklama |
|-----------|-------|----------|
| `detect_order_blocks(df)` | `ob`, `ob_top`, `ob_bottom`, `ob_volume` | OB tespit |
| `check_ob_mitigation(df)` | `ob_mitigated` | OB mitigation kontrolu |
| `get_active_obs(df, lookback=150)` | list[dict] | Aktif OB'ler |
| `detect_breaker_blocks(df)` | `breaker`, `breaker_top`, `breaker_bottom` | Breaker block |
| `get_active_breakers(df, lookback=100)` | list[dict] | Aktif breakerlar |

### liquidity.py

| Fonksiyon | Cikti | Aciklama |
|-----------|-------|----------|
| `detect_liquidity_pools(df)` | `liquidity_pool`, `liquidity_level` | Likidite havuzlari |
| `detect_liquidity_sweep(df)` | `sweep`, `sweep_price`, `sweep_wick_pct` | Sweep tespiti |
| `detect_equal_highs_lows(df)` | `equal_highs`, `equal_lows`, `eq_level` | Esit yuksek/dusukler |

### ote_detector.py

| Fonksiyon | Cikti | Aciklama |
|-----------|-------|----------|
| `detect_ote_zones(df, lookback=80)` | list[dict] | OTE zone'lari (fib seviyeleri ile) |
| `get_active_otes(df, lookback=80)` | list[dict] | PA Engine uyumlu wrapper |

Her OTE zone: `{direction, golden_top, golden_bottom, fib_618, fib_786, swing_range, age, ...}`

### range_detector.py

| Fonksiyon | Cikti | Aciklama |
|-----------|-------|----------|
| `detect_ranges(df, lookback=100)` | list[dict] | Range/konsolidasyon |
| `get_active_ranges(df, lookback=200)` | list[dict] | Aktif range'ler |

Her range: `{range_top, range_bottom, midpoint, touch_count, fib_extensions, broken, age, ...}`

### candle_patterns.py

| Fonksiyon | Donus | Aciklama |
|-----------|-------|----------|
| `is_bullish_engulfing(df, idx)` | bool | Bullish engulfing pattern |
| `is_bearish_engulfing(df, idx)` | bool | Bearish engulfing |
| `is_bullish_pinbar(df, idx)` | bool | Hammer (alt fitil >= %45) |
| `is_bearish_pinbar(df, idx)` | bool | Shooting star |
| `is_inside_bar(df, idx)` | bool | Inside bar |
| `get_reversal_confirmation(df, direction, lookback=3)` | str veya None | "engulfing"/"pinbar" (inside_bar filtrelendi) |
| `has_displacement(df, direction, lookback=5, atr_mult=1.5)` | bool | Guclu momentum mumu |

### signal_engine.py

| Fonksiyon | Aciklama |
|-----------|----------|
| `run_core_analysis(df, swing_length=5)` | Tum core modulleri calistir (swing, BOS, FVG, OB, liquidity, session) |
| `generate_signal(signal_data, df_dict, config, risk_config)` | Ana orkestrator: stratejileri calistir, en iyi sinyali sec |
| `_get_active_strategy_names(config)` | Aktif strateji listesi (pa/legacy/hybrid moda gore) |

### risk_manager.py

| Fonksiyon | Aciklama |
|-----------|----------|
| `calc_atr_stop_loss(df, direction, length=14, multiplier=1.5)` | ATR bazli SL |
| `calculate_position_size(balance, risk_pct, entry, sl, leverage)` | Pozisyon boyutu |
| `calculate_rr(entry, sl, tp)` | Risk/reward orani |
| `validate_trade(entry, sl, tp, balance, open_trades, daily_pnl, drawdown, risk_config, leverage)` | Trade validasyonu (RR, maks trade, gunluk kayip, drawdown) |

---

## Tarama Hiyerarsisi

### Crypto (3 hiyerarsi)

| Hiyerarsi | HTF | MTF | LTF | Cooldown | Kullanim |
|-----------|-----|-----|-----|----------|----------|
| Intraday | 4h | 1h | 15m | 60s | Kisa vadeli |
| Swing | 1d | 4h | 1h | 900s (15m) | Orta vadeli |
| Position | 1w | 1d | 4h | 3600s (1h) | Uzun vadeli |

### Forex (1 hiyerarsi)

| HTF | MTF | LTF | Cooldown |
|-----|-----|-----|----------|
| 1h | 15m | 5m | 300s |

### Cooldown Sistemi

- **Sinyal Pair Cooldown** (3600s): Ayni pair icin 1 saat sinyal gonderme
- **No-Setup Cooldown** (600s): Setup bulunamazsa 10dk atla
- **Duplicate Memory** (12h): Son 12 saatteki benzer sinyalleri filtrele

---

## Config Detaylari

### config.json Ana Alanlar

| Alan | Deger | Aciklama |
|------|-------|----------|
| `mode` | `signal_only` | `signal_only` / `trade_only` / `hybrid` |
| `decision_mode` | `pa_engine` | PA Engine karar verir |
| `strategy_mode` | `pa` | Sadece PA Engine aktif |
| `scan_interval` | 60 | Tarama arasi (saniye) |
| `analysis_interval` | 60 | Analiz arasi (saniye) |
| `setup_expiry_seconds` | 900 | Setup gecerlilik suresi (15dk) |
| `entry_zone_buffer_pct` | 0.15 | Entry zone buffer (crypto, %0.15) |
| `confidence_threshold` | 75 | Minimum guven skoru |

### risk_config.json

| Alan | Deger | Aciklama |
|------|-------|----------|
| `risk_per_trade_pct` | 1.0 | Trade basina %1 risk |
| `max_open_trades` | 5 | Maks acik pozisyon |
| `max_daily_loss_pct` | 3.0 | Gunluk maks kayip %3 |
| `min_risk_reward` | 2.0 | Minimum R/R |
| `default_leverage` | 3 | Default kaldrac |
| `trailing_stop.breakeven_at_rr` | 1.0 | 1R'da breakeven |
| `trailing_stop.trail_start_rr` | 1.5 | 1.5R'da trailing baslar |

---

## Veritabani (PostgreSQL)

### Tablolar

**trades** — Trade kayitlari
```
id, pair, direction, entry_price, stop_loss, take_profit (JSONB),
risk_reward, confidence, strategy_name, trigger_reason, timeframe,
status, leverage, amount, pnl, pnl_pct, metadata (JSONB)
```

**signals** — Sinyal logu
```
id, pair, direction, strategy_name, confidence, entry_price,
stop_loss, risk_reward, timeframe, action, created_at
```

**tracked_signals** — Aktif sinyal takibi
```
id, pair, direction, entry_price, stop_loss, take_profit (JSONB),
status, tp1_hit_at, tp2_hit_at, sl_hit_at, pnl_pct, highest_rr
```

**scan_logs** — Tarama metrikleri
```
id, cycle_number, pairs_scanned, signals_found, duration_ms
```

---

## Exchange Baglantisi

### CCXT Exchange (ccxt_exchange.py)

Desteklenen borsalar: **Binance, Bybit, OKX, Bitget**

Ana metodlar:
- `get_ohlcv(symbol, timeframe, limit=500)` → OHLCV DataFrame
- `get_balance()` → {total, free, used}
- `create_order_with_sl_tp(symbol, side, type, amount, price, sl, tp)`
- `get_open_positions(symbol)` → Position listesi
- `get_funding_rate(symbol)` → {rate, timestamp}
- `get_open_interest(symbol, timeframe)` → OI DataFrame

**Cache Sureleri:**
| Veri | Cache |
|------|-------|
| OHLCV (>= 15m) | 300s |
| OHLCV (5m) | 60s |
| OHLCV (1m) | 10s |
| Balance | 15s |
| Funding Rate | 60s |
| Open Interest | 300s |

---

## Telegram Bot

### Sinyal Bildirimi Formati

```
📊 [PAIR] — [STRATEGY]
Direction: LONG/SHORT
Entry Zone: [low] - [high]
SL: [price] | TP1: [price] | TP2: [price]
R/R: [ratio] | Confidence: [score]/100
Trigger: [reason]

💬 AI Yorum: [Turkish commentary]

✅ Onayla | ❌ Reddet
```

### Onay Akisi
1. Sinyal olusur → Telegram'a gonder
2. Kullanici buton tiklar (30dk timeout)
3. Onaylarsa → kaldrac/miktar sor
4. Emir ac → pozisyon takibi basla

---

## AI Sistemi

**AI karar VERMIYOR.** Sadece sinyal olusturulduktan SONRA Turkce yorum yaziyor.

```python
# config.json
"ai": {
    "enabled": true,
    "provider": "deepseek",
    "commentary_only": true,        # ← HER ZAMAN true
    "commentary_language": "tr"
}
```

Akis: PA Engine sinyal uretir → `market_commentator.py` DeepSeek'e gonderir → Turkce yorum alir → Telegram mesajina ekler.

---

## Stratejiler

### Aktif Konseptler (PA Engine — 12 adet, Scoring v2)

PA Engine `decision_mode: "pa_engine"` oldugunda TEK karar vericisi. Tum konseptler tum paritelerde calisir.

| Tier | Konsept | Skor | Strateji Dosyasi | Aciklama |
|------|---------|------|------------------|----------|
| T1 | dragon_fruit | 82 | `ob_fvg_confluence.py` | OB+FVG overlap zone — en guclu confluence |
| T1 | liq_sweep_reversal | 79 | `sweep_mss_fvg.py` | SFP: Likidite sweep + wick rejection |
| T2 | ob_retest | 75 | (PA Engine inline) | OB midpoint giris + LTF engulfing/pinbar/bos onay |
| T2 | qml_pattern | 74 | `pa_qml.py` | Quasimodo L→H→LL→HH→HL reversal |
| T2 | ote_retest | 73 | (PA Engine inline) | Fib golden zone (0.5-0.65) + S&D overlap |
| T3 | breaker_retest | 72 | `pa_breakout_retest.py` | Kirilmis OB → breaker block retest |
| T3 | tt3 | 71 | (PA Engine inline) | 3-Tap: tap1→tap2(sweep)→tap3(no sweep)→entry |
| T3 | ftr_retest | 71 | (PA Engine inline) | FTR mum ignesi SL, zone retest |
| T4 | failure_swing | 68 | (PA Engine inline) | OB (ana giris) veya MB (alt giris) |
| T4 | range_bounce | 67 | (PA Engine inline) | Range sinir bounce + fakeout tespiti |
| T4 | po3_amd | 66 | `po3_crypto.py` / `po3_forex.py` | Range→Sapma→Genisleme (Alfa Crypto PO3) |

### Legacy Stratejiler (Pasif — PA Engine kullanmiyor)

Bu dosyalar `strategies/` altinda mevcut ama `decision_mode: "pa_engine"` modunda calismiyor.
Ileride ihtiyac olursa aktif edilebilir.

| Dosya | Konsept |
|-------|---------|
| `pa_fakey.py` | Sahte kirilim + reversal |
| `pa_pullback_confirmation.py` | Trend pullback + mum onay |
| `unicorn_model.py` | Breaker block retest (eski versiyon) |
| `funding_rate_squeeze.py` | Funding rate divergence |
| `oi_divergence.py` | OI vs fiyat uyumsuzlugu |
| `silver_bullet.py` | Zaman bazli scalp (forex) |
| `trend_pullback.py` | Fallback strateji |
| `vpoc_fvg_confluence.py` | VPOC + FVG confluence |

### Strateji Arayuzu (base_strategy.py)

```python
class BaseStrategy(ABC):
    @abstractmethod
    def analyze(df_dict, config) -> dict | None

    @abstractmethod
    def get_entry(df_dict, analysis) -> EntrySetup | None

    @abstractmethod
    def get_exit(df_dict, position, analysis) -> dict | None

    @abstractmethod
    def get_status(df_dict, config) -> str
```

Tum stratejiler setup bulamazsa `{"setup_valid": False, "_status": "..."}` doner (None degil).

---

## Onemli Teknik Kararlar

1. **CHoCH trend belirler** — CHoCH olustu mu, trend yonu degisir
2. **Risk limiti %3** — Kaldiracli tradede %8 cok riskli, %3'e dusuruldu
3. **Kaldrac pozisyon boyutunda** — `position_size = (balance * risk_pct) / (|entry - sl| * leverage)`
4. **FVG/OB mitigation** — Olusum bardan SONRA kontrol baslar (kendini mitigate etmesin)
5. **Ilk sweep kazanir** — Birden fazla sweep loop'unda break + elif
6. **POI tap = sweep gerekli** — Zone'a girmek icin sweep sart
7. **ATR tutarliligi** — Her yerde True Range kullanilir, `pd.concat` yerine `np.maximum` (attrs crash onlemi)
8. **df.attrs cache** — market_structure.py sonuclari `df.attrs`'da cache'lenir
9. **Numpy array indexing** — `.iloc[i]` yerine `.values[i]` kullanilir (duplicate DatetimeIndex crash onlemi)
10. **FVG giris degil, TP hedefi** — FVG tek basina giris modeli olarak kullanilmaz, DOL target sisteminde TP hedefi olarak kullanilir. OB+FVG confluence = dragon_fruit (tek gecerli FVG giris)
11. **PO3 Alfa Crypto modeli** — Entry: sapma sonrasi fiyat range icine donunce. SL: range siniri + kucuk ATR buffer. TP: range karsi tarafi. Displacement/BOS/CHoCH zorunlu degil, bonus puan
12. **FVG continuation kaldirildi** — PA Engine'den ve config'den silindi. FVG tek basina giris mantigi ICT'ye uygun degil
13. **S/R Channels DOL'a eklendi** — `sr_channels.get_sr_channels()` TP hedef kaynagi olarak score=5 ile DOL sistemine eklendi
14. **Failure Swing dual-zone** — OB (ana giris) + MB (alternatif giris, trend gucluyse fiyat OB'ye ulasamaz)
15. **AI sadece yorum** — DeepSeek `commentary_only: true`, karar vermiyor, PA Engine TEK karar verici
16. **OB Retest ICT entry** — Entry = zone midpoint (OTE-style), SL = zone dis kenar + 0.3 ATR. Rejection/inside_bar LTF confirmation kaldirildi, sadece engulfing/pinbar/ltf_bos
17. **DOL target filtreleme** — MIN_TARGET_SCORE=4 (swing(2) haric), 8 ATR maks mesafe, risk-multiple fallback YOK
18. **TP cap sistemi** — `_cap_take_profits`: TP1 maks 1.5R, TP2 maks 4.0R, weighted RR = 50% TP1 + 50% TP2. Cap sonrasi RR < 2.0 olanlar elenir
19. **Risk gate weighted RR** — market_scanner risk gate PA Engine ile ayni weighted RR kullanir (TP2-only degil, synthetic TP)
20. **Signal tracker TP-first** — Ayni mumda TP+SL varsa TP once kontrol edilir. TP1 hit → SL breakeven'a tasinir
21. **TT3 sıkı filtreler** — MIN_BARS_BETWEEN=8, tolerance=1.0x ATR, min_reaction=1.5x ATR
22. **R:R TP2'den hesaplanir** — find_dol_targets() maks 2 hedef doner, RR = TP2 (index 1) bazli
23. **Setup expiry hierarchy** — HTF setup'lar daha uzun yasar (4h/1h/15m: 15dk, 1d/4h/1h: 4h, 1w/1d/4h: 12h)

---

## Deployment (Railway)

- **Platform**: Railway
- **Database**: PostgreSQL (Railway managed)
- **Port**: 8080 (dashboard)
- **Env Variables**: `DATABASE_URL`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `BITGET_API_KEY`, `BITGET_API_SECRET`, `BITGET_PASSPHRASE`, `DEEPSEEK_API_KEY`

---

## Bagimliliklari

```
asyncio, asyncpg, aiohttp, ccxt, pandas, numpy,
smartmoneyconcepts (smc), python-telegram-bot,
requests, pydantic
```

---

## Import Grafigi

```
main.py
  └─ MarketScanner
      ├─ signal_engine ─── core/* (market_structure, fvg, ob, liquidity, ...)
      │                └── strategies/* (pa_fakey, sweep_mss_fvg, ...)
      ├─ pa_engine ─────── core/* (ayni moduller)
      ├─ ccxt_exchange ─── ccxt library
      ├─ order_manager ─── ccxt_exchange
      ├─ position_manager
      ├─ trade_journal ─── database
      ├─ telegram_bot ──── approval_handler, signal_formatter
      ├─ web_server ────── signal_tracker
      └─ database ──────── asyncpg
```
