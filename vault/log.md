---
title: TradeAI Vault Event Log
tags: [log]
status: active
---

# Event Log

Kronolojik olay kaydı. Ingest, query, lint, önemli karar eventleri buraya girer.
En yeni event üstte.

---

## [2026-05-07] decision | auto-trade re-aktivasyon — tam R donus

- Yeni: `decisions/2026-05-07-auto-trade-reactivate.md`
- Commit: `58351bd`
- Defensive pause (`4b0e6ee`, 2026-05-06) 1 gun sonra kaldirildi
- Tetikleyici: DOT/ADA/AVAX blacklist + non-BL bakisi (7d +1.81R, 60d +71.29R)
- R=$20 (ramp atlandi, kullanici tercihi)
- 2026-05-06 defensive pause sayfasi `status: superseded` markandi

## [2026-05-07] decision | DOT/ADA/AVAX blacklist — kanayan pariteler devre disi

- Yeni: `decisions/2026-05-07-blacklist-dot-ada-avax.md`
- Commit: `1b29199`
- Veri: all-time DOT -4.99R/13t/%7.7 WR, ADA -1.92R/7t/%0 WR, AVAX -0.53R (30d -3R)
- Yaklasim: auto-trade'i acmak yerine cerrahi blacklist (kullanici tercihi)
- `_1h_trade_combos`'tan ADA & AVAX entry'leri de cleanup edildi
- Analiz scripti: `scripts/_analyze_pair_alltime.py` (yeni)

## [2026-05-06] decision | auto-trade defensive pause — high vol regime

**Tetikleyici:** Kullanıcı "sürekli stop oluyoruz, near-miss inceleyelim, piyasa dinamik" → 7d/14d/30d analizi açıldı, üç ayrı boyutta regime bozulması bulundu → auto-trade kapatma kararı.

**Karar sayfası:** [[decisions/2026-05-06-auto-trade-defensive-pause]]
**Sayısal tanı:** [[syntheses/2026-05-06-volatility-regime-diagnosis]]

### Bulgular özeti

- **Tier sistemi 7d'de bozuldu**: A tier 7d -1.69R (5/8 SL), 30d +0.61R idi. SL'lerin %71'i A tier, hem long hem short → trend okuması false-positive (yön agnostik bozulma).
- **4h entry kanalı çöktü**: 30d +16R/17 trade %58.8 WR (yıldız) → 14d 0/4 TP, -4R. Aynı kanal 7d 0/3 TP, -3R.
- **15m entry öldü**: 7d near-miss `15m × fvg_retrace + ifvg_entry + breaker_block` toplamda **93 örnek 0 TP**. 30d'de bile WR %1.8-3.
- **7d net real live**: -2.94R (13 trade: 4 TP / 2 BE / 7 SL). Shadow trade'leri hariç.
- **CT soft fee analizi**: 160 reject × +0.072R net (fee düşülü) → toptan açma marjinal. Sadece **sweep_mss LONG ct** (avg +0.434R fee-düşülü) cerrahi olarak almaya değer.

### Aksiyon

- `config/config.json` → `auto_trade.enabled: true → false` (commit `4b0e6ee`)
- Açık pozisyon: **0** (`_check_bitget_state.py`) — temiz pause
- Sinyaller Telegram'a gelmeye devam (`mode: signal_only`, [[decisions/2026-04-19-signal-only-mode-semantics]])
- `filtered_signals` outcome tracking aktif → regime düzelmesi sayısal görülecek

### Reactivasyon kriterleri (3'ü birden)

1. 7d net live + paper R ≥ +1.5R
2. Son 5 trade'de ≥ 2 TP (BE değil)
3. 15m near-miss WR ≥ %5 (37+ örnek)

3'ü birden olunca: önce R=$10'a düşür ([[decisions/2026-04-20-r20-scale-up]] R=$20'ydı), 1 hafta gözle, sonra $20.

### Yan üretilenler

- 3 yeni analiz scripti: `_analyze_7d_live.py`, `_analyze_tier_7d.py`, `_analyze_tf_perf.py`
- Memory: `project_autotrade_paused_2026_05_06.md` + MEMORY.md güncelleme

### Ertelendi (auto açılınca uygulanacak, sırayla)

1. B tier universal near-miss (`breaker_block_B`, `sweep_mss_B`, `ifvg_entry_B` ekle)
2. Yüksek-TF zone + 15m entry kombinasyonunu blokla
3. `_1h_trade_combos` genişlet (1h breaker_block + sweep_mss tüm WL pair'lere)
4. CT soft (sweep_mss-only LONG, -3 penalty)

---

## [2026-05-02] chore | silent-reject debug log'ları sadeleştirildi (591b97e seviyesi)

User talebi: "591b97e'deki loglara dönsek, sade ve anlaşılırdı". 30 Nisan'daki 24h trade drought tanısı için eklenen INFO seviyeli debug log'ları kaldırıldı — bot ~150 trade ve +56R'de stabil, teşhis log'u olarak kalmaları sadece gürültü.

**Commit**: `f02b49a` — 3 dosya, +23/-107 satır. **Sadece log değişikliği, davranış/fix korundu.**

### Kaldırılan / DEBUG'a indirilen INFO log'lar

**scanner/market_scanner.py** (de931c6 geri alındı):
- `TRACE_NO_SETUP_COOLDOWN` INFO → DEBUG
- `TRACE_SCAN_NONE`, `TRACE_SIGNAL_RETURNED` silindi

**core/pa_engine.py** (5b0d6a1 + f242291 log kısımları geri alındı):
- `ZONE_DBG` bloğu komple kaldırıldı (5a96d1d zaten DEBUG'a indirmişti, gereksiz cycle kodu kalmıştı)
- `PA_DBG '0 raw matches'` format 591b97e haline döndürüldü
- 3 `VALIDATE_REJ` INFO log'u (post_collapse / validation / post_validation) silindi
- `SIGNAL_REJECTED` tekrar DEBUG'da

**strategies/algola_entries.py** (e0afd7f geri alındı):
- 4 matcher'da `_rej` counter dict + summary INFO log'lar silindi (`FVG_RETRACE_REJ`, `BREAKER_REJ`, `SWEEP_MSS_REJ`, `IFVG_REJ`)
- `SWEEP_DBG` ve `IFVG_DBG` orijinal DEBUG log'ları geri eklendi (591b97e formatında)

### Korunanlar (davranış/fix)

- **counter_trend `score_breakdown` koruma** (`{**breakdown, "would_be_score": score, "rejected": "..."}`) — f242291'in davranışsal kısmı, korundu
- Tüm `continue` ve filter mantığı yerinde
- 3-TP sistem, hedge mode SL/TP, partial sell, fee fix, validate_signal RR — hiçbir davranış değişikliği yok
- 3 dosya `python -m ast.parse` ile syntax-clean

> ⚠️ Önceki [[2026-04-30]] entry'sinde belirtilen "Aktif INFO log'lar: FVG_RETRACE_REJ, BREAKER_REJ, SWEEP_MSS_REJ, IFVG_REJ + VALIDATE_REJ" artık geçerli değil — bu commit ile kaldırıldı. Drought tanısı bittiği için gerek kalmadı.

---

## [2026-04-30] fix | 17 bug 3-TP validation cluster + DOGE A-tier setup live

**Drought sonrası bug fix yağmuru.** Combo Expansion v2 (yeni `_4h_trade_combos` yapısı) sonrası,
audit + Codex review ile 17 bug ortaya çıktı. Hepsi 3-TP migration eksiklerinden:
2-TP zamanından kalma index varsayımları, fee miscalibration, outcome enum boşlukları.

**Kritik bulgu**: validate_signal'de `tps[1]` index'i eski 2-TP'ye göre TP2 sanılıyor;
3-TP'de bu TP_mid (1.5R sabit). RR=2.50 setup'lar `post_collapse RR 1.50<2.0` ile reject.
Aynı bug 3 farklı yerde (`signal_validator`, `_setup_to_signal`, `collapse_tp1` truncation).

**Fee bug**: commission_rate 0.0004 (per-side) → round-trip %0.08, Bitget gerçeği 2x'i.
Düzeltildi: 0.0002. Geçmişte 25 reject olmuş, gerçek outcome +4.07R (WL +3.51R) kayıp.

**6 commit** push'landı:
- `aefd260` commission_rate fix
- `738aa2b` validate_signal RR `tps[-1]`
- `8ebfb1f` collapse_tp1 TP_final koruması + tp_mid_skipped record
- `a59a0b7` TP_mid duplicate guard + minSize fallback + BE_MID outcome
- `f242291` validate reject log INFO + counter_trend breakdown korundu
- `777b758` Codex 6 ek bug (entry-shift RR, retry guard, fee calc, cap leak, dedup, stats)

**Doğrulama**: `2026-04-30 01:30:03` DOGE/USDT 4h/1h/15m fvg_retrace **A-tier STORED**
(score=73, rr=2.50). VALIDATE_REJ mesajları log'dan kayboldu — fix'ler çalışıyor.

Detay: [[decisions/2026-04-30-3tp-validation-bug-cluster]]

---

## [2026-04-30] debug+feat | Bot 24h trade drought tanı + Combo Expansion v2 + log visibility

**Sorun**: 24+ saattir 0 trade. Near-miss çalışıyor, live bozuk.

**Tanı yolculuğu** (5 commit):
1. `5b0d6a1` — `ZONE_DBG` + `PA_DBG '0 raw matches'` INFO seviyeye
   → Zone collection sağlam (50-70 zone/pair, 8 FVG her birinde)
2. `e0afd7f` — 4 active matcher (fvg_retrace, breaker_block, sweep_mss, ifvg_entry) için reject counter + summary log
   → Reject sebepleri net: `stale=7-8/12`, `far=2-5/12`, `no_sweep=4/4`
3. `7ef51b1` — `_4h_trade_combos` pair-specific yapı + 3 combo: ADA-sweep, SUI-breaker, LINK-4h-breaker
4. `f242291` — `validate_signal` reject INFO + counter_trend breakdown fix (subtle bug: breakdown overwrite)
5. `5a96d1d` — ZONE_DBG + 0-raw-matches DEBUG'a indirildi (Railway 500/sn limit), REJ counter'lar INFO'da kaldı

**Ana bulgu**: Bot **kod hatası DEĞİL, market koşulu**. Bear market + düşük volatilite → FVG'ler stale, sweep yok, fiyat zone'lardan uzak. AVAX gibi nadir setup'lar `R010 (SL_MIN_DISTANCE)` sessiz reject'ine takılıyordu — log artık görünür.

**Yeni veri**: 23 Nisan'da regime shift — son 7g near-miss +57R (önceki 7g -80R). All-time -158R çoğunluğu `ifvg_entry` (-124R, 676t) ve `displacement_ob` (-78R, retired Apr 28).

**Combo Expansion v2 detayı**: [[decisions/2026-04-30-1h-4h-combo-expansion-v2]]
- LINK × breaker × **4h**: 7/7 TP2 (+13.58R) — yeni `_4h_trade_combos` yapısıyla pair-specific
- ADA × sweep_mss × 1h: 6t, 4 TP2 / 2 BE / 0 SL (+8.30R)
- SUI × breaker × 1h: 9t, 5 TP2 / 2 BE / 2 SL (+8.24R)
- Toplam projeksiyon: 22 trade, 16 TP2 = +30.12R

**Bonus bug fix** (`f242291` içinde): `counter_trend_reject` case'inde `score_breakdown` tamamen overwrite oluyordu (`base`, `btc_disp_penalty` kayboluyordu). Artık `{**breakdown, "would_be_score": score, "rejected": "..."}` ile korunuyor — `btc_conflict_block`/`btc_conflict_reject` zaten bu pattern'i kullanıyordu (1574/1581), counter_trend artık tutarlı.

**Aktif INFO log'lar** (cycle başına): FVG_RETRACE_REJ, BREAKER_REJ, SWEEP_MSS_REJ, IFVG_REJ (yeni combo'ların reject sebebini izlemek için) + VALIDATE_REJ (R010/post_collapse/post_validation).

⏳ **2026-05-07 kontrolü** — ADA + SUI + LINK combo outcome'ları DB'den. SL > 4 veya net negatif → geri al.

---

## [2026-04-29] feat | 3-TP system — TP1 0.8R + TP_mid 1.5R + TP_final 2.5R sequential

User talebi: "TP2 yakına gelip dönen trade'lerden kâr alalım, MM fade riski real-world tehdit, AAVE 04-28 örneği +0.57R fark ediyor"

**Akış**:
- Entry → SL (full) + TP1 plan (1/3, 0.8R)
- TP1 fill → BE SL + TP_mid plan (1/3, 1.5R sabit)
- TP_mid fill → TP_final plan (1/3, signal TP2 cap 2.5R)
- TP_final / BE SL → close
- **Aynı anda max 1 TP + 1 SL** (Bitget güvenli, sequential)

**3 commit**:
- `108e714` — Core (10 dosya): pa_engine, position_manager, signal_tracker, config, db migration, display
- `b0f8c93` — Audit fix: Telegram TP_final display + TP_mid race guard (1s sleep) + retry safety shave
- `f21f5cf` — Dashboard: TP_mid sütun, status badge'ler, outcome filtreler

**Veri kanıtı (90g, 7 closed live)**:
- Mevcut 2-TP: +2.01R
- 3-TP: +2.42R (delta +0.41R, ~+22R/yıl projeksiyon)
- BE'den 1.5R+ kurtarılan: AAVE +0.57R, XRP +0.45R, DOGE +0.55R

**SL davranışı değişmedi**: Initial SL → TP1 sonrası BE SL → SONRA DOKUNULMUYOR
**Backward compat**: Eski 2-TP açık pozlar (ETH 04-23) bozulmaz — `tp_mid=None` ise eski akış

⏳ Bitget'te 1-3 gün test → sonra Lighter+HL port

Detay: [[decisions/2026-04-29-3tp-system]]

---

## [2026-04-28] feat | PEPE remove + 3-bot WL-only & disp_ob retire port

User talebi: "non wl de karlı pair var mı? PEPE WL'den kaldıralım. diğer botlarda WL pairleri tarasın"

**3 Repo Commit'leri**:
- `Bitget master 7b6b842` — PEPE _nearmiss_pairs'ten çıkartıldı (cleanup)
- `Lighter main e66ce4f` — WL-only patch + disp_ob retire + PEPE NM cleanup (Pa-Lighter repo)
- `HL main d5240f5` — WL-only patch + disp_ob retire (Hl_Trade repo)

**Bulgular**:
- Non-WL'de winner pair YOK (60g, n>=5, net>+2R: 0 pair)
- PEPE 90g live: -3.58R/10 (en kötü WL pair'i), near-miss: -13.13R/143
- Diğer marjinaller (DOT/ADA/CL) izlenmeye devam, Plan B etkisi bekleniyor

**User eylemi (sonra)**: 3 botun Railway env'lerindeki `PAIR_WHITELIST`'ten `PEPE/USDT,` çıkartılacak

Detay: [[decisions/2026-04-28-pepe-remove-and-3bot-port]]

⚠️ Not: Lighter'da `ifvg_entry` aktif, Bitget'te değil — bu parity farkı kontrol edilmeli (kasıtlı mı?)

---

## [2026-04-28] feat | WL-only mode + disp_ob retire (2 commit)

User talebi (sohbet sonu): "sadece wl pairları tarasın istriyorum anladın mı? bir de disp ob safi zarar sanırım"

**Commit `d12e0b2`** — WL-only mode (`scanner/pair_fetcher.py`):
- `PAIR_WHITELIST` env var set'liyse fetch_top_pairs sadece WL pair'lerini validate edip döner
- Volume sort + max_pairs + non-WL discovery yolu skip
- ~%47 OHLCV fetch tasarrufu (40 pair → 21 pair)
- Detay: [[decisions/2026-04-28-wl-only-mode]]

**Commit `d59bdc5`** — displacement_ob retire (`config/config.json`):
- 90g near-miss verisi: 394 closed, NET -84.07R, %4.1 TP2 oranı (kanıtlanmış safi zarar)
- `active_concepts`'ten ve `_nearmiss_concepts`'ten çıkartıldı
- `pa_engine.py:344` matcher iteration üzerinden otomatik bypass
- Scanner artık disp_ob hiç hesaplamıyor
- Detay: [[decisions/2026-04-28-displacement-ob-retire]]

Push: `5f75410..d59bdc5` → Railway autodeploy 3 bot için.

---

## [2026-04-28] update | HL DB credential vault'a eklendi

`vault/entities/databases.md` güncellendi:
- HL bot DB connection string eklendi (`switchback.proxy.rlwy.net:54999`)
- Üç bot DB haritası tamamlandı (Bitget + Lighter + HL)
- Parity sorgu örneği eklendi (3-bot karşılaştırma SQL'i)
- Repo private olduğu için credential plain text kabul edildi (user onay)

Amaç: Claude Code'un 3-bot parity sorguları yapabilmesi (örn. SUI HL'de neden sinyal verdi, Bitget/Lighter'da neden yok karşılaştırması).

---

## [2026-04-28] plan | Plan B combo expansion — 8 winner combo eklenmesi planlandı

User onay (sohbet sonu): "B uygulayalım ama önce vaulta kayıt et sohbet dolmak üzere unutma sonra yapmaya başlarsın"

**8 yeni combo + 2 yeni ADA bypass** uygulanacak (config-only, %0 kod risk):

`_1h_trade_combos` eklemeleri:
- TSLA: ["sweep_mss", **"fvg_retrace"**] (+4.64R, 6 sample)
- SOL:  ["breaker_block"] (+7.15R, 8 sample)
- HYPE: ["breaker_block", "fvg_retrace"] (+4.43+5.73R, 5+11 sample)
- LINK: ["breaker_block"] (+4.64R, 6 sample)
- AVAX: ["breaker_block"] (+2.75R, 5 sample)

`_counter_trend_exempt` eklemeleri:
- ADA fvg_retrace 1h long (+5.48R, 8 sample)
- ADA breaker_block 1h long (+2.32R, 3 sample küçük)

**Toplam tarihsel ek edge: +37.14R / 30 gün** = ~+445R/yıl projeksiyon

⚠️ Sample boyutları KÜÇÜK (3-11 trade), %95 CI %5-85% aralığında.
Tek piyasa rejimi (1 ay BTC rally). Out-of-sample test yok.
HYPE ve APT son hafta zayıfladı.

Atlanan combo'lar: NEAR disp_ob (NM kuralı), TSLA 15m sweep (R010 sermaye),
NEAR ifvg short (btc_conflict bypass kodu yok), LINK fvg (avg +0.18R zayıf),
APT ifvg (son hafta -1.06R).

**Uygulama Sohbet Sonrası**: Yeni Claude session'da bu sayfayı açıp adımları yürüt:
[[decisions/2026-04-28-plan-b-combo-expansion]]

Adımlar:
1. config/config.json düzenle (yukarıdaki combolar + bypass'lar)
2. JSON syntax verify
3. git commit + push origin master → Railway autodeploy
4. 1 hafta sonra DB'den outcome kontrol, negatif varsa geri al

---

## [2026-04-27] deploy | HL bot RAILWAY'de CANLI 🚀

3-bot mimarisi production: Bitget + Lighter + **Hyperliquid**.

HL deploy başarılı (2026-04-27 22:30 TR / 19:30 UTC):
- Repo: `CoinTheHat/Hl_Trade.git`, branch `main`
- Railway service + PostgreSQL plugin (ayrı DB)
- ENV vars set, DATABASE_URL reference bağlı
- Telegram bot `8711561914:...IxA` channel `-1003994889207`
- Auto-trade `false` (observation mode)

İlk Railway log temiz:
```
✅ Connected to PostgreSQL (pool: 2-10)
✅ Telegram bot started
✅ Dashboard server on port 8080
✅ DeepSeek AI working
✅ Bot started: 18 pairs (Crypto: 3 hierarchies)
✅ Scan cycle #1 complete — 0 setups, 0 hata
```

Lokal pre-deploy testler (3 cycle iteration):
1. İlk run: 59 pair (Bitget pairs.json), HL'de olmayan coin'ler crash
2. Fix #1 commit `0576f2b`: pairs.json 18 HL-only, empty DF UTC tz-aware, semaphore(4) + 100ms gap + 429 retry
3. İkinci run: 67 cycle, 0 hata, parity 19/19

Bitget canlı log paralel kontrol (20dk pencere):
- 1007 event, 0 ERROR, 0 Failed fetch, 0 Position gone
- 14 SETUP STORED (INTC dominant), 17 counter_trend reject (PEPE/PENGU/RAVE/AAVE)
- ADA bypass henüz tetiklenmedi (sample biriksin)
- Auto-trade tetikleme yok (piyasa stabil)

Detay: [[decisions/2026-04-27-hl-integration]] | [[entities/exchanges/hyperliquid]]

---

## [2026-04-27] feat | HL bot integration LOKAL ÇALIŞIYOR

3-bot mimarisi tamamlandı: Bitget + Lighter + Hyperliquid. HL adapter yazıldı, smoke test geçti.

- Repo: `CoinTheHat/Hl_Trade.git` (main + hl-integration branch)
- Lokal: `C:\Users\atknl\Desktop\TradeAI-hl\`
- Wallet: `0xede68859...` (mainnet, hesap boş)
- Adapter: `exchange/hyperliquid_exchange.py` (500+ satır, Lighter template + HL SDK)

Lighter'da yaşadığımız drama'lar HL'de yok:
- Native L2 bid/ask (info.l2_snapshot) — orderBookOrders fiyaskosu yok
- Native 1w candles — W-SAT resample hack yok
- Atomic SL+TP via bulk_orders normalTpsl

HL-spesifik uyarlamalar:
- k-prefix pair mapping: PEPE/USDT ↔ kPEPE (1000x scale, fiyat ÷1000 + size ×1000)
- TSLA/NVDA/CL/XAU HL native L1'de yok → blacklist (trade.xyz 3rd-party gerekli, scope dışı)
- 18 kripto WL pair: BTC/ETH/SOL/XRP/TAO/HYPE/DOGE/PEPE/SUI/ADA/BNB/LINK/BCH/APT/DOT/NEAR/AAVE/AVAX

Lighter parity checklist: 18/19 ✅ (tek minor: scan_pair strict check Bitget'tekiyle aynı pattern, line 971-973)

Smoke test:
```
✅ 230 markets loaded
✅ get_ticker BTC: bid=76883 ask=76884
✅ get_ticker PEPE: 3.8160e-06 (k-scale doğru)
✅ get_ohlcv ETH 1w: 3 bars (native, no resample)
✅ Bot init scanner HL adapter
```

Commit: `cc7971d` pushed to hl-integration branch.

Sonraki: USDC depozit, Telegram verify, 1-2 saat lokal observation, Railway deploy.

Detay: [[decisions/2026-04-27-hl-integration]]

---

## [2026-04-28 PLANNED] HL bakılacak — yarın

Kullanıcı 2026-04-27 gece notu: yarın (28 Nisan) Hyperliquid'e bakılacak.

**Yapılacak:**
1. [[syntheses/2026-04-22-hl-3bot-research-plan]] sayfasını aç, oradan başla
2. Önce 1 saatlik research (HL SDK + docs + endpoint probe)
3. WL 21 pair'in HL'de kapsamı (özellikle TSLA, NVDA, CL, XAU)
4. BBO/ticker/candle/order endpoint'leri DİREKT probe et (Lighter `orderBookDetails` fiyaskosunu tekrarlamamak için)
5. Research brief sun → kullanıcı onayı → implementation

**Lighter'dan ÖĞRENİLEN 10 DERS — sayfada checklist olarak hazır**:
- ALL_SCAN_TFS'e 1w eklemeyi unutma (en kritik!)
- Bitget feature parity checklist (19 madde)
- Doğru branch push (Railway deploy branch)
- API docs okumadan kod yazma yasağı
- Backtester/live iddiaları kod okumadan söyleme
- "Kafana göre değiştirme" — her değişiklik öncesi onay

**Ayrıca yapılacak (yarın güneş varsa):**
- Lighter NM parity-delta (baseline 2026-04-22 vs şimdiki) — [[syntheses/2026-04-22-nm-parity-baseline]]
- Monday Range + CISD near-miss implementation (beklemede plan: [[decisions/2026-04-22-monday-range-cisd-near-miss-plan]])

---

## [2026-04-27] feat | ADA 1h sweep_mss long counter_trend bypass

ADA 1h sweep_mss long live data 6/6 closed (3 TP2 + 1 TP1 + 2 BE, 0 SL, +6.31R net) — tüm setup'lar `counter_trend_reject` ile hard reject ediliyordu.

`core/pa_engine.py:1447-1473` güncellendi: `_counter_trend_exempt` config listesindeki "PAIR/USDT:concept:tf:dir" comboları için hard reject yerine -3 penalty (yumuşatılmış).

`config/config.json`:
```json
"_counter_trend_exempt": ["ADA/USDT:sweep_mss:1h:long"]
```

Diğer combo'lar etkilenmez. Edge case'ler test edildi (BTC sweep_mss long, ADA short, ADA fvg, swap suffix).

Tahmin: 1-2 hafta canlı izleme — score 65+ geçerse live trade tetiklenir, sample artarsa fvg_retrace 1h long da bypass'a eklenebilir (+5.5R/8 trade tarihsel).

Detay commit: `02c8d46` (master). Lighter port edilmedi (auto-trade kapalı, gerek yok şimdilik).

---

## [2026-04-23] fix | Position manager false-SL bug + ETH trail_state restore

Bitget API geçici boş fetch → bot ETH pozunu "gitmiş, SL hit" sandı (07:07 yalan Telegram), trades tablosuna sl_hit -20.73 yazdı, _trail_state'ten sildi. Pozisyon Bitget'te hâlâ açıktı (+$0.77 PnL).

Root cause: `position_manager.py:221` default `outcome="SL"` varsayımı (mark price kontrolü yok).

Fix (commit `56679ed`): NEVER clear trail_state on uncertainty. Mark price ile cross-check (last <= sl × 1.001 → SL, last >= tp2 × 0.999 → TP2, tp1_taken + near entry → BE, else → keep waiting). Belirsizse trail_state korunur, sessiz retry, Telegram uyarısı yok.

DB temizliği: `trades T20260423031949_e00124ce_ETHUSDT_L` status='active' geri alındı, exit_price/exit_time/pnl null. `position_trail_state` tablosuna ETH row insert edildi (entry, sl, tp1, tp2, sl_order_id, tp1_order_id dolu) — bot restart'ta initialize_from_db ile rehydrate.

---

## [2026-04-23] feat | Scalp cooldown 300s → 60s (Bitget + Lighter)

`SCAN_HIERARCHIES` scalp (4h/1h/15m) cooldown 5dk → 1dk. Backtest 1m granülaritede setup detect ediyordu, live 5dk gecikmeyle zone touch kaçırıyordu. Detection latency 0-5dk → 0-1dk.

Swing (15dk) ve position (1h) değişmedi. CPU yükü 5x ama 60s cycle içinde rahat sığar.

Bitget commit `c8f2cc7`, Lighter commit `a804621` (main branch).

---

## [2026-04-22] plan | Monday Range + CISD concept → near-miss integration (beklemede)

Twitter-sourced strateji ICT "Weekly Profile + CISD" konseptinin basitleştirilmiş versiyonu. Twitter %80 WR iddiası yalan, gerçek mekanik backtest'te %48-65 WR aralığı. Ama BTC+ETH her ikisinde pozitif expectancy var (+18.69R/yıl toplam).

Hetzner backtest (1y, 432 config grid sweep):
- Robust config: cisd=2, sl=0.3%, tp=1.5R, trend_filter=Y
- BTC: 31 trade, 58.1% WR, +0.38R, DD 4.23R
- ETH: 33 trade, 48.5% WR, +0.21R, DD 4.18R

Debug CSV analizi ilginç patternler buldu (CISD offset=2 %80-100 WR, short>long, deep sweep better) **ama displacement_ob dersi (backtest iyi → live kötü) nedeniyle canlıya filter uygulamadan etiketleyerek gireceğiz**. Canlıda 30+ sample birikince metadata slice ile hangi variant kârlı ölçülecek.

**Plan bekliyor** (status: pending). Kullanıcı "başla" deyince:
- BTC + ETH sadece
- Near-miss only
- Metadata tagging: cisd_bar_offset, sweep_depth_pct, pullback_confirmed, trend_bias, entry_dow, entry_hour
- 2-4 hafta canlı gözlem → en iyi subset live concept'e promote

Detay: [[decisions/2026-04-22-monday-range-cisd-near-miss-plan]]
Backtest artifacts: `scripts/bt_monday_range_cisd.py`, `scripts/bt_monday_cisd_analyze.py`, `logs/bt_monday_cisd_{btc,eth}_{grid,2w}*.csv`

---

## [2026-04-22] plan | HL 3-bot integration research planlandı (yarın)

Lighter düşük hacimli (BTC $150M vs Bitget $2B) → TSLA 15m sweep_mss near-miss Bitget'te yok, Lighter'da var → parity timing/data farkı düşük likiditeden kaynaklanıyor olabilir. Kullanıcı **3-bot paralel** kararı aldı (Bitget + Lighter + Hyperliquid), Lighter atılmıyor ama HL daha yüksek likidite ile Bitget'e yakın benchmark olacak.

Yarın (2026-04-23):
- ~1 saat HL SDK/docs research
- WL 21 pair'in HL'deki kapsama kontrolü (TSLA/NVDA/CL/XAU özellikle)
- BBO/ticker/candle/order endpoint'leri doğrulama (Lighter orderBookDetails fiyaskosunu tekrarlamamak için)
- Integration complexity estimate (tahmini 12-18 saat)

Lighter entegrasyonunda yapılan 10 hatanın listesi de dahil — HL için checklist. Kritik: HL repo kurulumunda **Railway deploy branch** ile push branch'i eşleşmeli (Lighter'da lighter-integration vs main karışıklığı yaşandı).

Detay: [[syntheses/2026-04-22-hl-3bot-research-plan]]

---

## [2026-04-22] baseline | NM parity snapshot (post-BBO-fix) + 2 cancelled silindi

Lighter cancelled tracked_signals #2 (COIN) ve #3 (SOL) DB'den silindi — BBO bug'ı yüzünden pre-fix oluşmuşlardı, artık anlamsızlar.

Baseline alındı:
- Bitget DB: `max_id=3065 last_ts=16:13:28 total=2245`
- Lighter DB: `max_id=343 last_ts=14:59:40 total=343`
- 21 pair (BTC-CL kripto+stock WL) snapshot
- Son 4h: B=4 L=6 (Lighter +2), son 24h: B=51 L=41
- AAVE 2=2, HYPE 1=1 identik → parity kanıtı
- PEPE/CL Lighter'da market yok (yapısal)

Yarın (2026-04-23) aynı query ile tekrar çekip delta bakılacak. Amaç: son 24 saatte parity eşikleri (`min/max >= 0.7`) tutuyor mu?

Detay: [[syntheses/2026-04-22-nm-parity-baseline.md]]
Raw snapshot: `raw/parity-logs/2026-04-22-nm-baseline.json`

---

## [2026-04-20] fix | Dust filter duplicate check (TAO 21h lock bug)

TAO trade sonrası 0.010 TAO (~$2.50) dust 21 saat kaldı, bu süreçte bot yeni TAO sinyallerini SKIP etti. Root cause: `position_manager.py:725` TP2 amount'ta `* 0.999` safety shave (Bitget precision drift önlemek için bilerek konmuş).

Fix (`scanner/market_scanner.py:2934+`, commit `d45cf04`): duplicate pair check'te `notional < $5 USDT` olanları ignore et. Dust sayılmaz, gerçek pozisyon ($50+) her zaman sayılır. 8 edge case test 8/8 pass.

Detay: [[decisions/2026-04-20-dust-filter]]

---

## [2026-04-20] feat | CL/USDT 1h trade eligibility (_1h_trade_pairs whitelist)

Bitget near-miss analizi CL/USDT 1h slice'ında 10 closed, 6 TP2, 0 SL, +12.72R total buldu — ama 1h hierarchy tüm sinyalleri observation'a yönlendiriyordu. Bu kural pair-spesifik gevşetildi.

Değişiklik (commit `63af8d2`):
- `config/config.json`: `"_1h_trade_pairs": ["CL/USDT"]`
- `scanner/market_scanner.py:1077-1088`: `_4h_trade_ok` yanına `_1h_trade_ok` check eklendi
- 4h + 1h dışı davranış (15m) değişmedi

Detay: [[decisions/2026-04-20-cl-1h-trade-eligibility]]

---

## [2026-04-20] synthesis | Bitget near-miss performance analizi (2032 sample)

Bitget filtered_signals 2217 record, 2032 closed outcome analiz edildi. Script'ler: `scripts/_analyze_bitget_nearmiss_detail.py`, `_find_high_r_slices.py`, `_slices_1h.py`.

Ana bulgular:
- **breaker_block tek pozitif concept** (+18.52R near-miss total)
- **ifvg_entry short en kötü** (-76.96R)
- **pinbar confirmation** -130R (en kötü pattern)
- **15m TF** -147R (en kötü TF), **4h TF** +0.65R (tek pozitif)
- **Short yönü** 2x daha kötü (-170 vs -87)
- **75-85 score band** (-47R) en iyi, 65-75 (-95R) en kötü

Aksiyona alındı:
- CL/USDT WL'ye eklendi (Railway env)
- CL/USDT 1h trade eligibility (commit `63af8d2`)

Aksiyona alınmadı (örneklem/risk):
- ifvg_entry short kısıtı
- pinbar penalty artışı
- 15m elemesi
- Score threshold 65→75

BE kuralı ayrı retroactive analiz (58 closed BE trade): A-tier +0.09R marjinal avantaj fee eriyor → **BE kalsın kararı**.

Detay: [[syntheses/2026-04-20-bitget-nearmiss-performance-analysis]]

---

## [2026-04-22] critical-fix | Lighter BBO — gerçek bid/ask + spread-based zone touch

**En büyük Lighter bug'ı gün boyu süren diagnoz sonunda bulundu.**

SOL #3 ve COIN #2 cancelled (fiyat zone'a girmeden expiry). Derinlemesine:
- Lighter 1m OHLC Bitget ile <%0.02 uyumlu → OHLC doğru
- SOL fiyat 58 dakika zone içinde (Bitget + Lighter'da aynı)
- Ama LimitWatcher zone touch kaçırıyor

**Root cause** (direkt REST API probe):
- `/orderBookDetails` endpoint'inde bid/ask alanı **YOK**
- `/orderBookOrders` endpoint'i var ama kod kullanmıyordu (eski TODO "costs more — skip")
- Sonuç: `ticker.bid = ticker.ask = ticker.last` = stale last_trade_price

**Fix** (commit `e7d31f3`, Pa-Lighter.git/main):
- `get_ticker`: orderBookDetails + orderBookOrders iki call, gerçek top-of-book
- 10s in-memory cache (2x API load mitigation)
- LimitWatcher zone touch = `last_in_zone OR spread_touches_zone` (bid <= zone_high AND ask >= zone_low)

Log örneği beklenen:
```
LW_CHECK: SOL/USDT long last=87.20 bid=87.19 ask=87.20 zone=[86.93-87.20]
          last_in=True spread_touch=True dist=0%
```

Detay: [[decisions/2026-04-22-lighter-bbo-fix]]

---

## [2026-04-22] fix | Lighter parity round 2 (4 fix) + ChatGPT audit

ChatGPT'ye file-level parity audit prompt'u verildi. 3 kritik bulgu + 1 false positive (auto-trade off bug değil, kasıtlı).

Uygulanan fix'ler (commit `bd1179d`):
1. `ALL_SCAN_TFS`'e `"1w"` eklendi — round 1'de atlanmış, `scan_pair` silent fallback yapıyordu. İlk kez SETUP STORED tf=1w/1d/4h (XAU A-tier 86 score) geldi.
2. `scan_pair` strict HTF check — silent fallback kaldırıldı, eksik TF'de WARNING + skip
3. `_1h_trade_pairs` + `_1h_trade_combos` Bitget'ten port edildi (config + logic). Boş başlıyor, Lighter verisi birikince doldurulacak.
4. Defensive bid/ask extraction (yetersiz çıktı, sonra BBO fix ile çözüldü)

Plus: detaylı LW_/TICKER_ debug logları (commit `7f0af7b`) — BBO fallback'i görünür kıldı, kök nedeni ortaya çıkardı.

Detay:
- [[decisions/2026-04-22-lighter-parity-round2]]
- [[syntheses/2026-04-22-lighter-vs-bitget-chatgpt-audit]]

---

## [2026-04-22] decision | Lighter auto-trade kapatıldı (observation mode)

Cancel rate %100 (2/2 setup cancelled) + veri kaybı kesin olduğu için kullanıcı Lighter auto-trade'i kapattı. `config.json auto_trade.enabled: true → false` (commit `09635db`).

Signal üretimi + Telegram bildirimi devam eder, order açılmaz. Re-enable kriterleri belirli:
1. BBO fix deploy edildi ve LW_CHECK log'larında spread_touch tetikleme yapıyor
2. Cancel oranı %50'nin altına düştü
3. 2+ başarılı tracked_signal tam lifecycle geçti

Detay: [[decisions/2026-04-22-lighter-auto-trade-off]]

---

## [2026-04-21] todo | Hyperliquid A/B diagnostic test (koşullu)

Lighter 48h tracked=0 sorunu üzerine, **Hyperliquid'i ikinci DEX olarak deploy edip A/B test** fikri gündeme geldi. Amaç: sorunun Lighter-spesifik mi yoksa DEX mimarisi genelinde mi olduğunu anlamak.

**Şart**: Önce Lighter localde diagnoz ([[entities/exchanges/lighter]] open issue). Sonuca göre:
- Lighter deploy/config sorunu → HL gereksiz
- Lighter adapter bug → fix et, HL gereksiz
- **DEX mimari problemi (OHLC wick diff, orderbook depth)** → HL doğrulama için değerli, 2-3 gün yatırım

**HL kurulum scope'u** (onay gelirse):
1. `exchange/hyperliquid_exchange.py` adapter yaz (ccxt yok, native HL SDK kullan)
2. HL API credentials + account
3. Pair mapping (HL'de hangi pair'ler tradable)
4. Railway service + DB
5. Lighter'daki parity fix'leri HL'ye port et (BE level, 1w resample, vs)

Vault backlog'da `[[entities/exchanges/hyperliquid]]` var, bu issue ile birleşecek.

---

## [2026-04-21] todo | Lighter localde test — 4h tier fix doğrulanmalı

Parity fix'ler deploy edildikten sonra (commit `d8654fd`, Pa-Lighter main) Lighter DB kontrolü:
- **Son 48h tracked_signals: 0** (hiç gerçek sinyal değil)
- Son 24h near-miss: 87 (scanner çalışıyor ama hepsi reject)
- TF dağılımı (24h): 15m=56, 1h=31, **4h=0** ← benim 1w/1d/4h fix'im çalışmamış

Hipotezler:
1. Deploy olmadı (Railway webhook / cache sorunu — önceki Bitget deploy'da da yaşadık)
2. Deploy oldu ama `_RESAMPLE_FALLBACK` "1w" → W-SAT resample bar üretemedi (Lighter 1d'den W-SAT'a agg çalışmıyor olabilir)
3. Fix'te test edilmeyen bir bug var (prod'da görünüyor)

Ayrıca:
- WL parity: Bitget 20 pair (18 crypto + TSLA+NVDA), Lighter 30 pair (+10 ekstra stock/metal). Parity tam değil — belki Bitget `auto_fetch: true` dinamik top-40 tarafından başka pair'ler geliyor, Lighter static WL.

**Plan (2026-04-21 yarın)**:
1. Lighter repo'yu localde çalıştır (`python main.py` veya Docker)
2. Log'a bak:
   - `Scanning N crypto pairs (M hierarchies)` → M=3 olmalı
   - `1w forced-resample ... W-SAT` satırı var mı
   - `PA_DBG` breakdown'lar 4h TF için geliyor mu
3. Olmazsa:
   - `exchange/lighter_exchange.py::get_ohlcv` 1w path'i direkt test et (unit call)
   - `_RESAMPLE_FALLBACK` dict değeri doğru mu, `W-SAT` pandas'ta geçerli mi
4. Bulguyu vault'a ekle, gerektiği aksiyonu al

---

## [2026-04-20] note | Lighter Railway deploy branch = `main` (NOT lighter-integration)

İlk push `lighter-integration`'a gitti (yerel çalışma branch'i, Pa-Lighter.git'te o branch yoktu, remote'ta yeni oluştu). Railway autodeploy hedefi `main` → fast-forward edildi:

```
git checkout main
git merge --ff-only lighter-integration  # 1984430..d8654fd
git push lighter-repo main  # → Railway deploy tetiklendi
```

Her iki branch artık `d8654fd` HEAD'inde. Lighter için gelecekteki push'larda direkt `main`'e veya `lighter-integration`'dan fast-forward ile `main`'e push'lanmalı.

CLAUDE.md vault dosyasında güncelleme yapıldı: "Lighter branch: main (Railway target) + lighter-integration (yerel)".

---

## [2026-04-20] fix | Lighter parity fixes (1w tier, WL, BE, build opt)

Parity audit sonrası Lighter'da 4 düzeltme (Pa-Lighter.git, commit `d8654fd`):

1. **1w/1d/4h swing hierarchy geri açıldı** — `scanner/market_scanner.py`. Eski yorum: "anchor drift yüzünden devre dışı". Fix: 1w'yi her zaman 1d'den W-SAT ile resample et, Bitget Sat 16:00 UTC anchor'una <1 gün yakınlık.
2. **`exchange/lighter_exchange.py` forced resample** — native 1w (Thu anchor) atlandı, W-SAT sabitlendi.
3. **`scanner/pair_fetcher.py::_fetch_from_lighter` whitelist enforce** — SPY/QQQ/XAG/BRENTOIL/WTI leak kapandı. Eskiden NON_CRYPTO_BASES volume filtresini bypass ederdi, WL kontrolü yoktu.
4. **`dashboard/signal_tracker.py` BE level** — Bitget'te düzelttiğimiz aynı bug (`entry + 0.2R` → `entry * 0.9999`/`1.0001`). 4 call site.

**+ `.dockerignore`**: Railway build context 42MB → ~1-2MB. logs/, strategy_images/, scripts/, tests/, *.md/png/jpg exclude. backtest/ runtime'da import edildiği için KORUNDU.

Bitget'e kasıtlı dokunulmadı (user talep). İleride gereken Bitget-side fix'ler (ifvg_entry config'e, explicit WL) erteli.

Beklenen etki:
- DOT/NEAR/APT near-miss sayıları Bitget'e yaklaşmalı (swing tier geri)
- Stock pair'lerin scan log'ları kaybolmalı
- Build süresi ~285s → ~200s (Railway overhead sabit)
- Tracker BE outcome artık live ile uyumlu

Doğrulama deploy sonrası ~5dk (1w cooldown 1h, ilk etki 4h/1h hierarchy'de görünür).

Dokunulan dosyalar:
- `TradeAI-lighter/.dockerignore` (new)
- `TradeAI-lighter/scanner/market_scanner.py` (1 yer)
- `TradeAI-lighter/scanner/pair_fetcher.py` (1 yer)
- `TradeAI-lighter/exchange/lighter_exchange.py` (2 yer — _RESAMPLE_FALLBACK + get_ohlcv)
- `TradeAI-lighter/dashboard/signal_tracker.py` (4 yer)
- `TradeAI/vault/decisions/2026-04-20-lighter-parity-fixes.md` (new)
- `TradeAI/vault/index.md` (güncelleme)

---

## [2026-04-20] chore | R=$20 hardcoded default'ları da güncellendi

Config (`config.json`) zaten runtime'ı yönetiyor ama kod fallback'leri eski değerde kalmıştı. Config eksik/silinse fallback yanlış değere dönerdi → tutarlılık için default'lar da bumped.

Değişiklikler (commit `c4216e7`):
- `scanner/market_scanner.py:2894` risk_r_usdt default 10.0 → 20.0
- `scanner/market_scanner.py:2967` max_notional_usdt default 2000 → 4000
- `scanner/market_scanner.py:2977` max_margin_usdt default 200 → 400
- `notifications/telegram_bot.py:751` /autotrade status display default 10.0 → 20.0

Dokunulmadı (R ile ilgisi yok):
- `market_scanner.py:1891` Telegram "Örnek Hesap ($100/3x)" — gösterim sabiti
- `web_server.py:475` FEE_ROUND_TRIP=0.013% — ayrı bug (eski Bitget fee), equity curve endpoint'inde, dashboard stats etkilenmez

---

## [2026-04-20] decision | R $10 → $20 + cap'ler 2x

DOGE #294 ilk gerçek auto-trade başarıyla kapandı (BE). Bot davranışı sorunsuz. Kullanıcı R=$20'a çıkış onayladı.

Config değişiklik (`auto_trade`):
- `risk_r_usdt`: 10.0 → **20.0**
- `max_notional_usdt`: default 2000 → **4000.0** (yeni explicit)
- `max_margin_usdt`: default 200 → **400.0** (yeni explicit)

Cap'ler de 2x yapıldı çünkü tight-SL trade'lerde $2000 cap efektif R'yi düşürüyordu (DOGE örneğin %0.69 SL'de $2900 notional gerekirdi). Kullanıcı "B" seçti: tutarlı efektif R.

Max günlük worst case: 10 pozisyon × R$20 = $200 kayıp (~%2 10k hesapta).

Dokunulan dosyalar:
- `config/config.json` (auto_trade bloku)
- `decisions/2026-04-20-r20-scale-up.md` (new)
- `index.md` (Decisions listesi)

---

## [2026-04-20] milestone + fix | İlk gerçek auto-trade + tracker BE level düzeltildi

**Milestone**: DOGE/USDT #294 long — Bitget'te ilk gerçek auto-trade pozisyonu 08:48:50 UTC'de açıldı. $73 margin, 20x isolated, entry 0.0943. TP1 10:11 UTC hit, BE SL 0.09424'te bekliyor (pozisyon hala açık).

**Bug**: Dashboard #294'ü "BE +0.3R" olarak kapalı gösterdi ama Bitget'te pozisyon açık. Root cause: tracker `entry + 0.2R` kullanıyordu, live `entry * 0.9999` kullanıyor. Tracker 2026-03-24'ten beri yalnız başına sapmış, fark 27 gün unutulmuş.

**Timeline** (commit arkeolojisi):
- Live: `entry + 0.2R` hiç olmadı — 2026-04-14 `c1997aa` ile sadece 1 bps teknik offset (`entry * 0.9999`) eklendi (Bitget error 40917 yüzünden)
- Tracker: 2026-03-24 `ddfbc90` — "matches backtester" iddiasıyla `entry + 0.2R` eklendi (o gün backtester'da vardı)
- Backtester: 2026-03-26 `3616eec` — `be_offset_r 0.2 → 0.0` (live'a eşitlendi), tracker güncellenmedi

**Fix**: `dashboard/signal_tracker.py` 4 satır — `entry + 0.2R` → `entry * 0.9999` (long), `entry - 0.2R` → `entry * 1.0001` (short). PnL formülü (`tp1_r / 3`) dokunulmadı — live 1/3 partial close ile zaten uyumlu.

**DB**: `UPDATE tracked_signals SET status='tp1_hit', exit_price=NULL, pnl_pct=NULL WHERE id=294`. TP1_hit_at korundu.

Dokunulan dosyalar:
- `dashboard/signal_tracker.py` (4 yer + log mesajları)
- `decisions/2026-04-20-first-live-auto-trade-and-be-level-fix.md` (new)
- `index.md` (Aktif Durum başlığı + Decisions listesi)
- DB `tracked_signals` id=294

---

## [2026-04-19] decision | signal_only + auto_trade.enabled semantiği netleşti

Kullanıcı sordu: "signal only olsa bile oto trade çalışıyor değil mi". Kod okundu:

- `auto_trade` gate'i [`market_scanner.py:2889`](../scanner/market_scanner.py) yalnızca `auto_trade.enabled`'a bakıyor — `mode` alanını hiç kontrol etmiyor
- `mode == "signal_only"` yalnızca 4 noktada risk-gate atlıyor (validate_trade, per-pair cooldown, correlation/open risk, LimitWatcher cooldown)
- Config: `mode: signal_only` + `auto_trade.enabled: true` → **auto-trade AKTİF, risk-gate'siz**
- Kullanıcı bu kombinasyonu kasıtlı kullandığını onayladı (backtest-uyumlu live amacıyla)

Düzeltilen yanlış iddia: "auto-trade için mode'u `auto_trade` yapmak gerek" (vault seed'inde yer alıyordu — kod hiçbir zaman böyle kontrol etmedi).

Dokunulan dosyalar:
- `decisions/2026-04-19-signal-only-mode-semantics.md` (new)
- `decisions/2026-04-14-auto-trade-r10-20x.md` (fixed: Status bölümü + related)
- `entities/exchanges/bitget.md` (fixed: Live Status + related)
- `index.md` (fixed: Aktif Durum başlığı + Decisions listesi + Open Issues satırı)

---

## [2026-04-19 19:16] query | bitget 2. kontrol — sessiz pencere, market regime

İlk kontrolden ~19 saat sonra ikinci log analizi (1002 event, 18:09 → 19:16, ~1s 7dk).

Bulgu:
- **0 SETUP STORED** (önceki: 1) | **0 Telegram send** | **0 ERROR**
- **14 REJECT toplam** (önceki: 27, yarıya düştü):
  - `nearmiss_concept_displacement_ob`: 6
  - `counter_trend_reject`: 4
  - `nearmiss_tier_fvg_retrace_B`: 4
- **0 ifvg_entry setup** (önceki: 20 → btc_conflict + nearmiss A) — markette ifvg paterni oluşmuyor
- **0 btc_conflict_reject** — BTC ile altcoin yönleri uyumlu (ya BTC'yi takip ya hep ranging)

Yorum: kod değil, **market regime ranging/düşük volatilite**. NEAR/USDT setup'ı (önceki turdan) artık expire olmuş (4h expiry, 23:13→03:13).

Karar: **0 değişiklik**, kullanıcı tekrar "kalsın" dedi. Sessiz pencere normal.

Dokunulan dosyalar: yok

---

## [2026-04-19] query | bitget signal frequency check — normal, filtre stack'i kesiyor

Kullanıcı: "bayadır sinyal gelmiyor normal mi". Railway log analizi (1037 event, ~1s 8dk pencere: 23:13 → 00:21).

Bulgu:
- **1 SETUP STORED** (NEAR/USDT short sweep_mss A-tier 75) — zone'a fiyat dönüş bekliyor (LimitWatcher)
- **27 valid setup REJECT** → near-miss'e:
  - `btc_conflict_reject`: 12 (ifvg_entry, en agresif kesici)
  - `nearmiss_tier_ifvg_entry_A`: 8 (htf_trend≥2 → near-miss kuralı, tasarım gereği)
  - `nearmiss_concept_displacement_ob`: 3 (zaten near-miss-only)
  - `zone_touch_no_confirm`: 2 (fvg_retrace)
  - `counter_trend_reject`: 2 (breaker_block)
- **Telegram send: 0** | **ERROR: 0**

Karar: **0 değişiklik**, kullanıcı "kalsın" dedi. Bot tasarım gereği agresif filtre. NEAR setup zone'a girerse Telegram'a düşer.

Açık konular (vault'ta zaten kayıtlı, hatırlatma):
- `btc_conflict` penalty — en agresif kesici, "veri biriksin" durumu
- `1h breaker_block` aç — pending (+5.1R/19t all-time)
- ifvg A-tier near-miss kuralı — backtest dayanıyor, gevşetme kararı yok

Dokunulan dosyalar: yok (sadece bu log girişi)

---

## [2026-04-18] decision | lighter positions cache (WAF fix)

Live log'da Lighter `Failed to fetch positions: (405)` + CloudFront CAPTCHA (5×/saat). Dashboard + position_manager bursty çağrıları WAF tetikliyor.

Fix: `exchange/lighter_exchange.py::get_open_positions` Bitget ccxt_exchange pattern'ine aligned — 15s cache, `force_fresh=True` param, 405/CAPTCHA retry, stale cache fallback.

Dosyalar: 
- `exchange/lighter_exchange.py` (modified)
- `decisions/2026-04-18-lighter-positions-cache.md` (new)

Commit: `1984430` (Pa-Lighter.git/main)

---

## [2026-04-18] reference | pattern source archived

selmakcby/knowledge-pipeline repo'sundan orijinal dosyalar `_reference/` altına çekildi:
- `_reference/SKILL.md` (pattern tanımı, ground truth)
- `_reference/PROMPTS.md` (5 prompt template, `{{PLACEHOLDER}}`'lı)
- `_reference/README.md` (repo README)
- `_reference/index.md` (bu klasörün kılavuzu)

Runtime'da Claude hala `vault/CLAUDE.md` okur — bu klasör sadece arşiv/referans.

---

## [2026-04-18] init | vault seed

Vault ilk kurulum. Seed content:
- `CLAUDE.md` (schema)
- `index.md` (hub)
- `log.md` (bu dosya)
- 10 concept sayfası (`concepts/*.md`)
- 8 decision sayfası (`decisions/*.md`)
- 6 entity sayfası (`entities/{exchanges,files}/*.md`)
- `raw/` iskelet (live-reports, conversations, parity-logs)

Kaynak: mevcut `C:\Users\atknl\.claude\CLAUDE.md` + `.../memory/MEMORY.md` + bugünkü sohbet + `config/config.json`.

Dokunulan dosyalar: tüm yeni vault içeriği (~25 dosya).
