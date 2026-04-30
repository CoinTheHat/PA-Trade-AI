---
title: 3-TP Validation Bug Cluster — RR/fee/idempotency multi-fix
tags: [decision, 2026-04, 3tp, bug-fix, critical]
date: 2026-04-30
status: active
related:
  - "[[decisions/2026-04-29-3tp-system]]"
  - "[[decisions/2026-04-30-1h-4h-combo-expansion-v2]]"
  - "[[entities/files/pa_engine]]"
  - "[[entities/files/market_scanner]]"
---

# 3-TP Validation Bug Cluster (2026-04-30)

24+ saatlik trade drought tanı sürecinde tek bir bug değil, **birden fazla validation/calculation bug** ortaya çıktı. 3-TP migration'ı 2026-04-29'da yapılmış ama bazı yerler 2-TP'yi varsaymaya devam ediyordu.

## Bulunan ve Düzeltilen Bug'lar

### 🔴 HIGH severity (sinyali silentçe öldürenler)

#### 1. `commission_rate` 5x fazla — `risk_config.json`
- Değer: 0.0004 per-side (round-trip ~%0.08)
- Bitget gerçek: %0.02 per-side (round-trip %0.04)
- **Etki:** R017 (Net RR < 1.0) sweep_mss × 15m setup'larını yanlış reject ediyordu
- **Veri:** Son aylarda 25 trade reject olmuş (gerçek sonuçları **+4.07R**, WL'de +3.51R)
- **Fix:** `commission_rate=0.0002` (commit `aefd260`)

#### 2. `validate_signal` `tps[1]`'i RR sanıyordu
- 2-TP: `tps[1]` = TP2 ✓
- **3-TP: `tps[1]` = TP_mid (1.5R sabit) ❌**
- **Etki:** AVAX × breaker × 1h gibi RR=2.50 setup'lar `post_collapse RR 1.50<2.0` ile reject
- **Fix:** `tps[-1]` kullan (`signal_validator.py`, commit `738aa2b`)

#### 3. `collapse_tp1` 3-TP array kırpıyordu
- Too-close branch: `[tp1_at_min_rr, tps[1]]` döndürüyordu → `tps[2]=TP_final` siliniyordu
- **Etki:** #2'yi düzelttiğim halde, bu path'ten geri geliyordu
- **Fix:** `[tp1_at_min_rr] + tps[1:]` (commit `8ebfb1f`)

#### 4. `_setup_to_signal` aynı bug (entry shift sonrası)
- LimitWatcher fill ettikten sonra entry'ye göre TP cap edilirken `tps[1]` TP2 sanılıyordu
- 3-TP setup'larda RR=1.5 yazılıyor, TP_mid yanlış cap'leniyordu
- **Fix:** 3-TP detection + TP_mid fixed compute + RR `tps[-1]` (commit `777b758`)

#### 5. TP_mid duplicate placement riski
- Phase 1'de `if not trail.get(trail_id_field)` guard yoktu
- Response-lost / SL cancel fail durumlarında **aynı pozisyona 2 TP_mid** atılabilirdi
- **Fix:** Guard eklendi (commit `a59a0b7`)

#### 6. TP_mid minSize fail → coverage kaybı
- BTC + R=$20 gibi durumlarda TP_mid 1/3 size minOrderSize altına düşerse 3x retry sonrası pes ediyordu
- Pozisyon **2.5R hedefini kaçırıyordu**
- **Fix:** TP_final fallback (full remaining) — `tp_mid_skipped` flag (commit `a59a0b7`)

### 🟡 MEDIUM (yanlış görünüm/raporlama)

#### 7. `_record_bot_exit` 2-TP only
- Eski formül `(tp1*1 + tp2*2)/3` — 3-TP için yanlış
- Doğrusu: `(tp1 + tp_mid + tp_final)/3`
- **Fix:** 3-TP-aware avg_exit + fee (commit `a59a0b7`)

#### 8. `tp_mid_skipped` flag okunmuyordu
- minSize fallback set ediyordu ama `_record_bot_exit` görmüyordu
- Outcome="TP_FINAL" + tp_mid_taken=False → "cannot determine" → DB'ye yazılmıyordu
- **Fix:** Özel branch eklendi (commit `8ebfb1f`)

#### 9. Phase 1.5 retry minSize fallback'tan sonra TP_mid'i tekrar deniyordu
- `not tp_mid_order_id` → True → retry (TP_final zaten kuruldu, çakışma)
- **Fix:** `not tp_mid_skipped + not tp2_order_id` guard (commit `777b758`)

#### 10. `_record_bot_exit` fee calc tp_mid_skipped + TP_FINAL → BE branch (taker 3x)
- TP_final aslında limit (maker), fee yanlış hesaplanıyordu
- **Fix:** `tp_mid_skipped` özel fee branch (commit `777b758`)

#### 11. `check_positions` BE branch tp_mid_taken görmüyordu
- TP_mid hit + fiyat geri → "BE" yazıyordu (gerçek PnL +0.77R)
- **Fix:** BE_MID outcome eklendi (commit `a59a0b7`)

#### 12. `max_concurrent_positions` cap leak
- Sadece `get_open_positions()` sayıyordu
- Pending limit entry'ler (in-flight) cap dışıydı
- 8 active + 3 pending fill → 11 pos olabilirdi
- **Fix:** open + in_flight (locked autotrade locks) (commit `777b758`)

#### 13. `counter_trend_reject` breakdown overwrite
- `score_breakdown = {"rejected": ...}` → eski breakdown kayboluyor
- Log'da boş `{}` görünüyordu
- **Fix:** `{**breakdown, ..., "rejected": ...}` korundu (commit `f242291`)

### 🟢 LOW (cosmetic)

- #14 `signal_tracker` dedup `tp_mid_hit` eksikti (commit `777b758`)
- #15 Stats `breakeven` count `breakeven_after_mid` eksikti (commit `777b758`)
- #16 `closed.append(sym)` duplicate (commit `a59a0b7`)
- #17 `validate_signal` reject log'ları DEBUG → INFO (commit `f242291`)

## Skip Edilen Codex Bulguları

- **#1 (HIGH false positive)** — initial_sl entry'den ≥%0.5 uzakta, BE proximity %0.3 ile çakışmıyor
- **#2 (HIGH known)** — TP1 SL transition penceresi (~2-3sn). Kullanıcı kararı: "bırak — riskli düzeltme"
- **#6 (MED rare)** — clientOid idempotency, best practice ama frekans düşük
- **#8 (MED documented)** — `signal_only` mode bypass, [[decisions/2026-04-19-signal-only-mode-semantics]]

## Doğrulama (deploy sonrası canlı log)

`2026-04-30 01:30:03` → DOGE/USDT 4h/1h/15m fvg_retrace **A-tier setup STORED**:
```
TRACE_SIGNAL_RETURNED: DOGE/USDT score=73 rr=2.50
SETUP STORED: DOGE/USDT long zone=[0.1057 - 0.1060] tier=A
Analysis cycle #60 complete — 1 setups stored (3 active total)
```

VALIDATE_REJ mesajları **kayboldu** (eskiden her cycle AVAX/ETH'de görünüyordu). Bot drought biten ilk aday DOGE.

## Toplam İmpact Özeti

- **17 bug** keşfedildi/düzeltildi
- **6 commit** push'landı (`aefd260`, `738aa2b`, `8ebfb1f`, `777b758`, ek 2)
- **5 dosya** dokunuldu: `pa_engine.py`, `signal_validator.py`, `position_manager.py`, `market_scanner.py`, `signal_tracker.py`, `risk_config.json`
- **+3.51R kaybı** kurtarıldı (geçmiş near-miss validation reject'leri)
- DOGE A-tier setup, ADA/SUI/LINK combo'ları + 4 active concept artık doğru filtrelerden geçer

## Sıradaki

- 1-2 cycle sonra DOGE zone'a girerse **canlı 3-TP test** olacak
- 2026-05-07 DB outcome kontrolü dahilinde combo'lar + bu fix'lerin etkisi değerlendirilecek

## Kaynak Commit'ler

- `aefd260` commission_rate 0.0004 → 0.0002
- `738aa2b` validate_signal RR & net_rr 3-TP TP_final-based
- `8ebfb1f` collapse_tp1 TP_final koruması + tp_mid_skipped exit
- `a59a0b7` 3-TP duplicate guard, minSize fallback, BE_MID, _record_bot_exit
- `f242291` validate reject INFO + counter_trend breakdown
- `777b758` Codex audit 6 ek bug (entry-shift RR, retry guard, fee calc, cap leak, dedup, stats)
