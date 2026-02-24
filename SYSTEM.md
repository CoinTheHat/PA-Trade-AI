# TradeAI — Sistem Dokumantasyonu

## 1. Genel Bakis

TradeAI, ICT/SMC (Inner Circle Trader / Smart Money Concepts) tabanli otomatik sinyal uretici ve islem botu.

**Desteklenen Piyasalar:**
- **Crypto:** Bitget, Binance, Bybit, OKX (CCXT uzerinden)
- **Forex:** MetaTrader 5 + TwelveData API

**Temel Ozellikler:**
- 9 farkli ICT stratejisi (oncelik sirali)
- Multi-timeframe analiz (HTF/MTF/LTF)
- Yapisal SL/TP hedefleri (swing seviyeleri)
- Telegram uzerinden sinyal bildirimi + emir onay akisi
- Pozisyon yonetimi (trailing stop, breakeven, partial close)
- Web dashboard (sinyal takibi + outcome tracking)
- PostgreSQL veritabani (Railway) + JSON fallback
- AI yorumu (Grok/OpenAI entegrasyonu)
- Hot-reload konfigrasyon

---

## 2. Mimari & Veri Akisi

```
Exchange (OHLCV verisi)
    |
    v
Core Analysis (market_structure, FVG, OB, liquidity, session, RSI)
    |
    v
Strategy Engine (9 strateji paralel calisir)
    |
    v
Signal (en yuksek confidence kazanir)
    |
    v
Filtreler (duplicate, cooldown, min confidence)
    |
    v
Telegram Bot (sinyal mesaji + onay butonlari)
    |
    v
Execution (OrderManager -> Exchange'e emir)
    |
    v
Position Management (trailing stop, breakeven, partial close)
    |
    v
Dashboard + TradeJournal (sonuc takibi)
```

**Dizin Yapisi:**
```
TradeAI/
  main.py                  # Giris noktasi
  core/                    # Analiz modulleri (13 modul)
  strategies/              # 9 strateji + base class + template
  scanner/                 # Market scanner (ana dongu)
  exchange/                # Borsa baglantilari (4 connector)
  execution/               # Emir ve pozisyon yonetimi
  notifications/           # Telegram bot + onay akisi
  dashboard/               # Web dashboard + API
  config/                  # JSON konfigrasyon dosyalari
  ai/                      # LLM entegrasyonu
  backtest/                # Backtest motoru
  logs/                    # Trade journal kayitlari
  tests/                   # Unit testler
```

---

## 3. Core Moduller (`core/`)

### 3.1 Signal Engine (`core/signal_engine.py`)
Merkezi orkestrator. Her pair icin tum stratejileri calistirir, en yuksek confidence sinyali secer.

**Signal dataclass:**
```
Signal:
  pair, direction (long/short), entry_price, stop_loss
  take_profit: [TP1, TP2]
  risk_reward, confidence_score (0-100)
  strategy_name, trigger_reason
  metadata: {rsi, market_state, htf_trend, ...}
  ai_analysis: Optional
```

**`run_core_analysis(df)`** — DataFrame'i 20+ kolonla zenginlestirir:
- market_structure: swing high/low, BOS, CHoCH, trend
- fvg_detector: bullish/bearish FVG'ler
- order_block: OB'ler, breaker block'lar
- liquidity: havuz tespiti, sweep'ler
- session_tracker: kill zone, seans seviyeleri
- RSI 14 (Wilder's smoothing)

### 3.2 Market Structure (`core/market_structure.py`)
- `get_swing_levels(df, lookback)` → swing high/low listesi: `[(index, price), ...]`
- `determine_trend(df)` → `trend` kolonu (1=yukari, -1=asagi, 0=yatay)
- BOS (Break of Structure) ve CHoCH (Change of Character) tespiti

### 3.3 FVG Detector (`core/fvg_detector.py`)
- Fair Value Gap tespiti (3 mum arasi bosluk)
- `get_active_fvgs(df, lookback)` → mitigate edilmemis FVG listesi
- Her FVG: `{direction, top, bottom, midpoint, gap_pct, age}`

### 3.4 Order Block (`core/order_block.py`)
- Order Block tespiti (son yukselis/dususten onceki mum)
- `get_active_obs(df, lookback)` → aktif OB listesi
- Breaker block tespiti (kirilmis OB)
- Her OB: `{direction, top, bottom, strength, age}`

### 3.5 Confidence Scorer (`core/confidence_scorer.py`)
Sinyal guven puanini hesaplar (0-100):

| Bonus/Ceza | Puan |
|------------|------|
| **Baz puan** | Stratejiden gelir (45-80) |
| Kill Zone | +10 |
| HTF Confluence | +5 |
| Multi-TF Alignment (3/3) | +15 |
| Multi-Model | +10 |
| FVG+OB Overlap | +10 |
| Recent Sweep | +5 |
| High Volume | +5 |
| Funding Extreme (crypto) | +8 |
| OI Divergence (crypto) | +7 |
| VPOC Confluence (crypto) | +6 |
| TF Conflict (HTF vs LTF) | -15 |

**Guc Seviyeleri:** STRONG >= 80, MODERATE >= 60, WEAK < 60

### 3.6 Risk Manager (`core/risk_manager.py`)
- `calculate_rr(entry, sl, tp)` → R:R orani
- `validate_trade()` → max acik islem, gunluk kayip limiti, drawdown kontrolu
- Pozisyon boyutu hesaplama: `(bakiye * risk%) / (entry - SL)`

### 3.7 Liquidity (`core/liquidity.py`)
- Buyside/sellside likidite havuzu tespiti
- Sweep tespiti (wick ile likidite toplama)
- `sweep` kolonu: 1=buyside sweep, -1=sellside sweep

### 3.8 Session Tracker (`core/session_tracker.py`)
- Kill zone tespiti (Asian, London, NY, London Close)
- Seans acilis/kapanis seviyeleri
- Daily bias hesaplama

### 3.9 Database (`core/database.py`)
- PostgreSQL (asyncpg) — Railway otomatik `DATABASE_URL` enjekte eder
- JSON fallback (`logs/trade_journal.json`) — DB yoksa

---

## 4. Stratejiler (`strategies/`)

Her strateji `BaseStrategy` sinifini miras alir:
- `analyze(df_dict, config)` → analiz sonucu (dict)
- `get_entry(df_dict, analysis)` → `EntrySetup` (direction, entry, SL, TP)
- `get_exit(df_dict, position, analysis)` → cikis sinyali
- `get_status(df_dict, config)` → okunabilir durum metni

**EntrySetup dataclass:**
```
EntrySetup:
  direction: "long" | "short"
  entry_price, stop_loss
  take_profit: [TP1, TP2]
  entry_type: "limit" | "market"
  trigger_reason: str
  metadata: dict
```

### Strateji Oncelik Sirasi

| # | Strateji | Baz Puan | Tetiklenme Kosulu |
|---|----------|----------|-------------------|
| 1 | **Unicorn Model** | 80 | Breaker block + FVG overlap + HTF trend |
| 2 | **Sweep+MSS+FVG** | 75 | Liquidity sweep → MSS/CHoCH → FVG pullback |
| 3 | **Funding Rate Squeeze** | 65 | Extreme funding rate + FVG (sadece crypto) |
| 4 | **OI Divergence** | 60 | Open Interest vs fiyat uyumsuzlugu (sadece crypto) |
| 5 | **OB+FVG Confluence** | 55 | OB ve FVG overlap + TF hizalama |
| 6 | **VPOC+FVG** | 58 | Volume Profile (HVN) + FVG overlap (sadece crypto) |
| 7 | **PO3 Forex** | 75 | Asian session AMD — forex only |
| 8 | **PO3 Crypto** | 70 | Consolidation box AMD — crypto only |
| 8 | **Silver Bullet** | 60 | Zaman bazli scalp — sadece forex (London/NY seanslar) |
| 9 | **Trend Pullback** | 45 | Fallback — 2/3 TF hizalama + yakin OB veya FVG |

**Kritik:** En yuksek confidence'li sinyal kazanir. Esitlikte oncelik sirasina bakilir.

### Yapisal SL/TP Hesaplama (Tum Stratejiler)

**SL (Stop Loss):**
1. En yakin swing low bul (LONG icin entry altinda)
2. `SL = swing_low - ATR * 0.5` (buffer)
3. Swing low bulunamazsa: `SL = zone_bottom - ATR * 1.5` (fallback)
4. Risk > %5 ise sinyal reddedilir

**TP (Take Profit):**
1. TP1: LTF swing high (min 1R uzakta), yoksa MTF swing high
2. TP2: MTF swing high (TP1'den yukari), yoksa entry + 3R
3. Fallback: TP1 = entry + 2R, TP2 = entry + 3R

---

## 5. Scanner (`scanner/market_scanner.py`)

Ana scan dongusu. Sonsuz async loop olarak calisir.

### Scan Hiyerarsileri

**Crypto:**
```
Hiyerarsi 1: HTF=4h,  MTF=1h,  LTF=15m  (cooldown: 300s)
Hiyerarsi 2: HTF=1d,  MTF=4h,  LTF=1h   (cooldown: 900s)
Hiyerarsi 3: HTF=1w,  MTF=1d,  LTF=4h   (cooldown: 3600s)
```

**Forex:**
```
Hiyerarsi 1: HTF=1h, MTF=15m, LTF=5m    (cooldown: 300s)
```

### Scan Dongusu

```
Her SCAN_INTERVAL (60s) saniyede bir:
  1. Pair listesini guncelle (auto-fetch aciksa)
  2. Her pair icin:
     a. Her TF hiyerarsisi icin:
        - OHLCV verisi cek (HTF, MTF, LTF)
        - run_core_analysis() → zenginlestir
        - 9 stratejiyi calistir
        - En yuksek confidence sinyali sec
     b. Duplicate kontrolu
     c. Cooldown kontrolu
     d. Sinyal gonder (Telegram)
  3. Acik pozisyonlari kontrol et
  4. SCAN_INTERVAL bekle
```

### Duplicate Detection

| Kontrol | Deger | Aciklama |
|---------|-------|----------|
| Pair cooldown | 7200s (2 saat) | Ayni pair icin minimum bekleme |
| Direction cooldown | 4 saat | Ayni pair + ayni yon icin bekleme |
| SL shift threshold | 3x risk | SL 3 kattan fazla degistiyse yeni setup kabul et |
| Memory | 12 saat | Duplicate hafiza suresi |

---

## 6. Exchange Connectors (`exchange/`)

### BaseExchange (Soyut Sinif)
Tum connector'lar bu sinifi miras alir:
- `connect()` → baglanti
- `fetch_ohlcv(pair, tf)` → DataFrame (open, high, low, close, volume)
- `place_order(pair, side, entry, amount, sl, tp)` → OrderResult
- `get_open_positions()` → pozisyon listesi
- `set_leverage(pair, leverage)`
- `get_balance()` → {free, used, total}

### Implementasyonlar

| Connector | Dosya | Piyasa | Notlar |
|-----------|-------|--------|--------|
| CCXT | `ccxt_exchange.py` | Crypto | Bitget, Binance, Bybit, OKX |
| MT5 | `mt5_exchange.py` | Forex | MetaTrader 5, sadece Windows |
| TwelveData | `twelvedata_exchange.py` | Forex | Veri saglayici (API) |

---

## 7. Execution (`execution/`)

### 7.1 OrderManager (`order_manager.py`)
Onaylanan sinyalleri emir olarak gonderir:
1. Leverage ayarla
2. Pozisyon boyutu hesapla
3. Emir gonder (SL/TP ile)
4. TradeJournal'a kaydet
5. Kullaniciya bildir

### 7.2 PositionManager (`position_manager.py`)
Acik pozisyonlari yonetir:
- **TP1 hit** → SL'yi breakeven'a tasi + yarim pozisyon kapat
- **Trailing stop** → Fiyat ilerlerse SL'yi yukari/asagi cek
- **Breakeven** → TP1 sonrasi entry fiyati sanal stop olur
- **Half-position PnL:**
  - TP1 hit: tam PnL%
  - TP2 hit: (TP1% + TP2%) / 2
  - BE hit: TP1% / 2

### 7.3 TradeJournal (`trade_journal.py`)
Cift depolama sistemi:
- **PostgreSQL** → Railway'de otomatik (DATABASE_URL)
- **JSON** → DB yoksa `logs/trade_journal.json`
- Tum islemleri kaydeder: sinyal, fill, cikis, PnL

---

## 8. Telegram Bot (`notifications/`)

### 8.1 Komutlar

| Komut | Islev |
|-------|-------|
| `/start` | Botu baslat |
| `/status` | Guncel durum |
| `/positions` | Acik pozisyonlar |
| `/history` | Islem gecmisi |
| `/stats` | Gunluk istatistikler |
| `/pairs` | Aktif pair listesi |
| `/balance` | Hesap bakiyesi |
| `/close` | Pozisyon kapat |
| `/settings` | Ayarlar |
| `/analyze` | Ozel analiz |
| `/autotrade` | Otomatik islem toggle |

### 8.2 Onay Akisi

```
Sinyal geldi
  → [Pozisyon Ac] [Detayli Analiz]
    → Pozisyon Ac secildi
      → [1x] [3x] [5x] [10x] [20x] leverage sec
        → Leverage secildi
          → [%5] [%10] [%25] [%50] [%100] miktar sec
            → Miktar secildi
              → Onay ekrani (ozet + tahmini kar/zarar)
                → [GONDER] [IPTAL]
                  → GONDER → emir gonderilir
```

**Timeout:** 30 dakika (onaylanmazsa sinyal duser)

### 8.3 Signal Formatter (`signal_formatter.py`)
Sinyal mesaj formati:
```
🟢 BTCUSDT LONG (Alis)
⏰ 15M grafik
🟢 Guven: 82/100 | R:R: 2.50

🎯 Strateji: Sweep+MSS+FVG
📊 Baz: 75 | Kill Zone: +10 | TF Uyum: -3
🟢 Piyasa: YUKARI | 📈 RSI: 57.2 (Notr)

Giris: $95,432.5
Stop: $94,100.0 (1.40%)
Hedef 1: $97,800.0 (2.48%)
Hedef 2: $99,500.0 (4.26%)

⚠️ Islem kararlarinizi kendi sorumluluguzunda verin.
```

---

## 9. Dashboard (`dashboard/`)

### 9.1 Web Server (`web_server.py`)
aiohttp tabanli HTTP API. Railway'in atadigi portta calisir (varsayilan 8080).

**API Endpoint'leri:**
| Route | Aciklama |
|-------|----------|
| `GET /` | Statik HTML dashboard |
| `GET /api/signals` | Sinyal verileri (filtre: status, limit, offset) |
| `GET /api/stats` | Performans istatistikleri |
| `GET /api/status` | Bot durumu |

### 9.2 Signal Tracker (`signal_tracker.py`)
- In-memory sinyal durum takibi
- 1m mumlarla TP1/TP2/SL hit tespiti
- Durum gecisleri: AKTIF → TP1 HIT → TP2 HIT / BE / SL HIT / EXPIRED

---

## 10. Veritabani

### PostgreSQL Tablolari

**trades:**
```
id, pair, direction, entry_price, stop_loss, take_profit (JSONB)
risk_reward, confidence, confidence_breakdown (JSONB)
strategy_name, trigger_reason, timeframe
signal_time, status (signal|filled|closed|cancelled)
leverage, amount, order_id, fill_price, fill_time
exit_price, exit_time, exit_reason, pnl, pnl_pct
fees, metadata (JSONB), ai_analysis (JSONB), created_at
```

**signals:**
```
id, pair, direction, strategy_name, confidence
entry_price, stop_loss, risk_reward, timeframe
action (generated|approved|rejected|executed), created_at
```

**scan_logs:**
```
cycle_number, pairs_scanned, signals_found, duration_ms, created_at
```

**tracked_signals:**
```
Sinyal sonuc takibi (TP/SL hit durumu)
```

---

## 11. Konfigrasyon (`config/`)

### config.json (Ana Konfigrasyon)
```json
{
  "mode": "signal_only",
  "scan_interval": 60,
  "confidence_threshold": 75,
  "timeframes": {"htf": "4h", "mtf": "1h", "ltf": "15m"},
  "auto_trade": {
    "enabled": false,
    "min_confidence": 85,
    "max_leverage": 3,
    "max_amount_pct": 10
  },
  "markets": {
    "crypto": {"enabled": true, "default_exchange": "bitget"},
    "forex": {"enabled": true}
  },
  "telegram": {
    "bot_token": "...",
    "chat_id": ...,
    "approval_timeout_minutes": 30
  },
  "ai": {
    "enabled": true,
    "provider": "grok",
    "model": "grok-4-1-fast-non-reasoning"
  },
  "pair_filter": {
    "auto_fetch": true,
    "min_daily_volume_usdt": 100000000,
    "max_pairs": 100
  }
}
```

### Diger Dosyalar
| Dosya | Icerik |
|-------|--------|
| `exchanges.json` | Borsa API key'leri |
| `pairs.json` | Trading pair listesi (auto-fetch ile guncellenir) |
| `risk_config.json` | Risk parametreleri, leverage limitleri, trailing stop ayari |

### Hot-Reload
`ConfigManager` dosya degisikliklerini izler. Bazi degisiklikler restart gerektirir:
`active_strategy`, `ai.provider`, `timeframes`

---

## 12. Deploy

### Dockerfile
```dockerfile
FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
CMD ["python", "main.py"]
```

### Railway
- `main.py` otomatik giris noktasi olarak algilaniyor
- `DATABASE_URL` otomatik enjekte ediliyor (PostgreSQL)
- Port: Railway'in atadigi port (dashboard icin)
- Git push → otomatik deploy

### Environment Variables
| Degisken | Aciklama |
|----------|----------|
| `DATABASE_URL` | PostgreSQL connection string (Railway otomatik) |
| `PORT` | Web server portu (Railway otomatik) |

---

## 13. Son Iyilestirmeler (Commit `e03e04f`)

### Yapisal SL/TP (Tum Stratejiler)
- **SL:** En yakin swing low/high bazli (zone edge yerine)
- **TP:** LTF/MTF swing seviyeleri (R carpani yerine)
- Fallback: SL = zone - ATR*1.5, TP1 = 2R, TP2 = 3R

### RSI Gosterimi
- RSI 14 (Wilder's smoothing) hesaplanir
- Telegram mesajinda gosterilir: `RSI: 57.2 (Notr)`
- Asiri alim (>70), asiri satim (<30)

### Market State
- HTF trend'den belirlenir: YUKARI / ASAGI / YATAY
- Telegram mesajinda gosterilir

### Duplicate Detection Guclendirildi
- Pair cooldown: 1h → 2h
- Direction cooldown: 4 saat (ayni yon)
- SL shift threshold: 2x → 3x (daha siki)

### TrendPullback Sikilastirildi
- Min R:R: 2.0 → 2.5
- Proximity: %3 → %1.5
- Min zone boyutu: %1
- TF alignment: notr TF sayilmaz, aktif 2/3 gerekli
