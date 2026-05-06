---
title: TradeAI Vault Index
tags: [hub]
date: 2026-04-18
status: active
---

# TradeAI Vault — İçerik Kataloğu

İki botun (Bitget + Lighter) ortak karar hafızası. Bu sayfa hub'dır — her şey buradan link alır.

Kullanım: Claude Code'a herhangi bir soru sorarken "vault'a bak" de → bu dosyadan başlar.

---

## 🎯 Aktif Durum (2026-05-06)

- **🚨 Auto-trade PAUSED — high volatility regime defensive pause.** `auto_trade.enabled: false` (commit `4b0e6ee`). 7d net -2.94R, A tier 7d 5/8 SL, 4h entry kanalı 14d 0/4 TP, 15m entry 7d 93 örnek 0 TP. Sinyaller Telegram'a gelmeye devam, outcome tracking aktif. Bkz: [[decisions/2026-05-06-auto-trade-defensive-pause]] + [[syntheses/2026-05-06-volatility-regime-diagnosis]].
- **Reactivasyon kriterleri**: 7d net R ≥ +1.5R + son 5 trade'de ≥ 2 TP + 15m near-miss WR ≥ %5 — 3'ü birden olunca önce R=$10'a düşür, 1 hafta gözle, sonra R=$20.
- **DOGE ilk gerçek auto-trade**: 2026-04-20 08:48:50 UTC tetiklendi (#294). Bkz: [[decisions/2026-04-20-first-live-auto-trade-and-be-level-fix]].
- `mode: signal_only` semantiği: auto-trade'i engellemiyor, ayrı flag. Bkz: [[decisions/2026-04-19-signal-only-mode-semantics]].
- **Score threshold**: 65 | **Min RR**: 2.0
- **Aktif concept'ler**: [[concepts/fvg_retrace]], [[concepts/ifvg_entry]], [[concepts/breaker_block]], [[concepts/sweep_mss]]
- **Retired (2026-04-28)**: [[concepts/displacement_ob]] — 394 sample, NET -84.07R kanıtlandı
- **WL-only mode** (2026-04-28): Bot sadece 21 WL pair'i tarar, non-WL skip
- **3-TP system** (2026-04-29): TP1 0.8R + TP_mid 1.5R + TP_final 2.5R sequential — auto-trade akışı yeni. Bkz: [[decisions/2026-04-29-3tp-system]]
- **Live performans**: +56.7R+ net, WR %72+ (~150 trade)

---

## 📐 Concepts

### Strategy/Entry
- [[concepts/fvg_retrace]] — Fair Value Gap retrace (base 68)
- [[concepts/ifvg_entry]] — Inverted FVG (base 75, depth 0.85)
- [[concepts/breaker_block]] — Breaker block (base 70)
- [[concepts/sweep_mss]] — Liquidity sweep + MSS (base 72)
- [[concepts/displacement_ob]] — Near-miss only (deprecated as live concept)
- [[concepts/monday_range_cisd]] — ⏸ Planning (ICT Weekly Profile + CISD, BTC+ETH near-miss, henüz entegre değil)

### System
- [[concepts/tier_system]] — S/A/B/C classification
- [[concepts/r_based_sizing]] — R=$10, lev=20x, formüller
- [[concepts/tp_sl_caps]] — TP1=0.8R, TP2=2.5R, max SL%
- [[concepts/pnl_accounting]] — R cinsinden kurallar, fee hesabı
- [[concepts/forming_candle_parity]] — Bitget-Lighter bar alignment

---

## 📌 Decisions (kronolojik, en yeni üstte)

### 2026-05
- [[decisions/2026-05-06-auto-trade-defensive-pause]] — 🚨 **AUTO-TRADE PAUSED** — High volatility regime, 3 boyutlu eş zamanlı bozulma (A tier 7d 5/8 SL, 4h entry 14d 0/4 TP, 15m 7d 93/0 TP). 7d net -2.94R. `auto_trade.enabled: false`, commit `4b0e6ee`. Açık pozisyon yok. Sinyaller Telegram'a + outcome tracking devam. Reactivasyon: 7d R ≥ +1.5 + son 5'te 2 TP + 15m near-miss WR ≥ %5.

### 2026-04
- [[decisions/2026-04-30-3tp-validation-bug-cluster]] — ✅ **17 BUG FIX** — 3-TP validation/calculation bugs (RR yanlış hesabı tps[1]→tps[-1], commission 5x fazla, TP_mid duplicate, minSize fallback, BE_MID outcome). 6 commit. Drought sonrası DOGE A-tier setup STORED.
- [[decisions/2026-04-30-1h-4h-combo-expansion-v2]] — ✅ **COMBO EXPANSION v2** — ADA-sweep_mss + SUI-breaker (1h) + LINK-breaker (4h, yeni `_4h_trade_combos` yapısı). DB analizi: 22 trade, 16 TP2/4 BE/2 SL = +30.12R. Kontrol 2026-05-07.
- [[decisions/2026-04-29-3tp-system]] — ✅ **3-TP SYSTEM** — TP1 0.8R + TP_mid 1.5R + TP_final 2.5R sequential. AAVE-tarz BE-from-high trade'leri kurtarır (+0.41R/7trade veri). Bitget'te canlı test, Lighter+HL bekliyor. Commits `108e714` + `b0f8c93` + `f21f5cf`.
- [[decisions/2026-04-28-pepe-remove-and-3bot-port]] — ✅ **PEPE REMOVE + 3-BOT PORT** — PEPE WL'den çıktı (90g -3.58R live), WL-only & disp_ob retire Lighter+HL'ye port edildi (commits `7b6b842` + `e66ce4f` + `d5240f5`).
- [[decisions/2026-04-28-wl-only-mode]] — ✅ **WL-ONLY MODE** — Non-WL pair'ler hiç taranmaz. ~%47 CPU tasarrufu. Commit `d12e0b2`.
- [[decisions/2026-04-28-displacement-ob-retire]] — ✅ **DISP_OB RETIRE** — 394 sample, NET -84.07R safi zarar kanıtlandı. Tamamen scanner dışı. Commit `d59bdc5`.
- [[decisions/2026-04-28-plan-b-combo-expansion]] — ✅ **PLAN B APPLIED** — 8 combo + 2 ADA bypass uygulandı (commit `f3e71ed`). 1 hafta sonra DB outcome kontrol.
- [[decisions/2026-04-27-hl-integration]] — ✅ **HL bot RAILWAY'DE CANLI 🚀** — 3-bot mimarisi production (Bitget+Lighter+HL). Cycle #1 başarılı, 18 pair HL pair'leri, auto_trade kapalı (observation), commits `cc7971d`+`0576f2b`. Sermaye için bekliyor.
- [[decisions/2026-04-22-monday-range-cisd-near-miss-plan]] — ⏸ **PENDING** monday_range_cisd concept near-miss'e ekleme planı (Twitter-sourced, backtest +18.69R/yr BTC+ETH, filter yok metadata tagging var)
- [[decisions/2026-04-22-lighter-bbo-fix]] — **CRITICAL** Lighter gerçek bid/ask için `orderBookOrders` + spread-based zone touch (SOL/COIN cancelled root cause)
- [[decisions/2026-04-22-lighter-parity-round2]] — 4 fix (1w TF eksik, strict HTF check, 1h exception port, defensive bid/ask)
- [[decisions/2026-04-22-lighter-auto-trade-off]] — Lighter `auto_trade.enabled: false` (observation mode)
- [[decisions/2026-04-20-dust-filter]] — Duplicate check $5 dust threshold (TAO 21h locked bug'ı düzelt)
- [[decisions/2026-04-20-cl-1h-trade-eligibility]] — CL/USDT 1h ltf trade eligible (`_1h_trade_pairs` whitelist)
- [[decisions/2026-04-20-lighter-parity-fixes]] — Lighter parity audit + 4 fix (1w tier, WL enforce, BE level, .dockerignore)
- [[decisions/2026-04-20-r20-scale-up]] — R $10 → $20, cap'ler $2000/$200 → $4000/$400
- [[decisions/2026-04-20-first-live-auto-trade-and-be-level-fix]] — İlk gerçek auto-trade (DOGE #294) + tracker BE level düzeltildi
- [[decisions/2026-04-19-signal-only-mode-semantics]] — `mode: signal_only` auto-trade'i engellemiyor, kasıtlı risk-gate'siz live
- [[decisions/2026-04-18-lighter-positions-cache]] — WAF 405 fix, 15s cache + force_fresh
- [[decisions/2026-04-18-parity-logs-added]] — Bitget+Lighter parity log instrumentation
- [[decisions/2026-04-18-lighter-wl-18-pairs]] — Lighter whitelist 43→18+12 trim
- [[decisions/2026-04-18-align-lighter-to-bitget]] — Forming-drop kaldırıldı
- [[decisions/2026-04-14-auto-trade-r10-20x]] — Live auto-trade params

### 2025 (reconstructed)
- [[decisions/2025-XX-score-threshold-65]] — 70 → 65
- [[decisions/2025-XX-ifvg-depth-085]] — depth 1.0 → 0.85
- [[decisions/2025-XX-displacement-ob-nearmiss]] — Live'dan near-miss'e
- [[decisions/2025-XX-4h-fvg-retrace-enabled]] — 4h TF'de fvg açık

---

## 🏢 Entities

### Exchanges
- [[entities/exchanges/bitget]] — Reference bot (CEX), production stable
- [[entities/exchanges/lighter]] — DEX, production observation mode
- [[entities/exchanges/hyperliquid]] — **L1 DEX, production live (2026-04-27)**, observation mode, 18 kripto pair

### Infrastructure
- [[entities/databases]] — Bitget + Lighter ayrı PostgreSQL instance'ları (Railway)

### Core Files
- [[entities/files/pa_engine]] — `core/pa_engine.py` — scoring, hard reject
- [[entities/files/market_scanner]] — `scanner/market_scanner.py` — ana döngü
- [[entities/files/algola_entries]] — `strategies/algola_entries.py` — concept matcher'lar

### Pairs
(Boş — gerekirse per-pair sayfa açılır. `entities/pairs/BTC.md` gibi.)

---

## 📚 Sources

(Henüz yok. Raw ingest olunca buraya dökülür.)

---

## 🔬 Syntheses

- [[syntheses/2026-05-06-volatility-regime-diagnosis]] — **2026-05 yüksek volatilite tanı raporu** — tier+TF+CT-fee 3 boyutlu sayısal kanıt. Auto-trade pause kararının arkasındaki veri. 30d/14d/7d karşılaştırma tabloları.
- [[syntheses/2026-04-22-hl-3bot-research-plan]] — **YARIN** HL 3-bot integration research brief + Lighter'dan 10 ders (tekrar etmemek için checklist)
- [[syntheses/2026-04-22-nm-parity-baseline]] — **Baseline** post-BBO-fix NM parity snapshot (21 pair). Yarın delta bakılacak.
- [[syntheses/2026-04-22-lighter-vs-bitget-chatgpt-audit]] — ChatGPT file-level audit raporu + benim bulgularla karşılaştırma (1w eksik, 1h exception, BBO CRITICAL)
- [[syntheses/2026-04-20-bitget-nearmiss-performance-analysis]] — 2032 closed sample near-miss analizi: concept/direction/confirmation/TF/score bands, yüksek-R slice'lar, aksiyonable bulgular

---

## 📋 Raw (sadece oku)

- `raw/live-reports/` — haftalık/aylık PnL dumpları
- `raw/conversations/` — önemli Claude sohbet özetleri
- `raw/parity-logs/` — Bitget vs Lighter diff dumpları

---

## 🔔 YARIN / SONRAKİ SOHBETTE Yapılacak

### 🗓️ 2026-05-07 — Combo Expansion v2 DB Kontrolü
[[decisions/2026-04-30-1h-4h-combo-expansion-v2]] outcome kontrolü:
- `tracked_signals` ve `filtered_signals` DB'sinde ADA × sweep_mss × 1h, SUI × breaker_block × 1h, LINK × breaker_block × 4h trade'lerinin outcome'larını kontrol et
- Eğer net pozitif: tutmaya devam, vault'a "validated" notu
- Eğer net negatif veya SL > 4: combo'ları geri al, sample küçük olduğu için
- Plan B Apr 28 ile birlikte değerlendir (aynı kontrol döngüsü)



### ÖNCELİKLİ — Plan B Combo Expansion (user onay verdi, sohbet doldu)
Kayıt: [[decisions/2026-04-28-plan-b-combo-expansion]]
- `config/config.json` düzenle: `_1h_trade_combos` ve `_counter_trend_exempt` ekle
- 8 winner combo (SOL/HYPE/LINK/AVAX/TSLA fvg + ADA fvg + ADA breaker)
- Tahmini ek edge ~+37R/30gün
- ⚠️ Sample küçük (3-11) — 1 hafta sonra DB outcome kontrol et
- Adımlar decision sayfasında detaylı

### Diğer Backlog
1. **HL bot izleme** — Railway canlıda, sermaye ve setup biriksin
2. Lighter NM parity-delta (baseline vs şimdi)
3. Monday Range + CISD near-miss implementation (pending plan)
4. Bitget master'a `analyze_pair strict TF check` port (Lighter Round 2 lesson)

---

## 🚨 Open Issues (karar bekliyor)

- **✅ Lighter localde test** (2026-04-21 planı) — **GEREKLİ DEĞİL**: canlı log ile diagnoz tamamlandı, [[syntheses/2026-04-22-lighter-vs-bitget-chatgpt-audit]] ChatGPT audit + live log'dan root cause BBO endpoint olarak netleşti, [[decisions/2026-04-22-lighter-bbo-fix]] ile düzeltildi.
- **🟢 Hyperliquid 3-bot entegrasyonu** (2026-04-22 karar) — Lighter düşük hacim sorunu → HL eklenir. Yarın research (1 saat), sonra implementation (~2 gün). Bkz: [[syntheses/2026-04-22-hl-3bot-research-plan]]. Lighter atılmıyor, paralel çalışır.
- **⏳ Lighter auto-trade re-enable kriteri** — [[decisions/2026-04-22-lighter-auto-trade-off]]: fix log'larında spread_touch başarılı tetikleme + 2+ başarılı lifecycle sonrası.
- **Bitget MYX/PIPPIN leverage fail** — code 40797, set_leverage exception swallow ediyor. Fix yaklaşımı seçilmedi (A/B/C).
- **1h breaker_block açma** — veri biriksin (+5.1R/19t all-time)
- **btc_conflict penalty** — veri biriksin
- **Hetzner V-shape filtresi** — live kodla uyumsuz, geri alınmalı
- **Auto-trade ilk gerçek işlem** — henüz tetiklenmedi (mode kararı çözüldü: [[decisions/2026-04-19-signal-only-mode-semantics]])

---

## 📖 Pattern Reference

Orijinal pattern kaynağı (arşiv, runtime'da okunmaz):
- [[_reference/index|_reference/]] — README + SKILL + PROMPTS (selmakcby/knowledge-pipeline repo'sundan)

---

## 🧭 Navigasyon İpuçları (Obsidian)

- `Ctrl+O`: Quick switcher (dosya adıyla arama)
- `Ctrl+Shift+F`: Full-text search
- Sağ panel → "Linked mentions" → backlinks
- `Ctrl+G`: Graph view
