---
title: İlk Gerçek Auto-Trade (#294 DOGE) + Tracker BE Level Fix
tags: [decision, auto-trade, milestone, bug-fix, 2026-04]
date: 2026-04-20
status: active
related:
  - "[[decisions/2026-04-14-auto-trade-r10-20x]]"
  - "[[decisions/2026-04-19-signal-only-mode-semantics]]"
  - "[[entities/files/market_scanner]]"
  - "[[entities/exchanges/bitget]]"
---

# İlk Gerçek Auto-Trade + Tracker BE Level Fix

## Milestone: İlk gerçek auto-trade tetiklendi

**2026-04-20 08:48:50 UTC** — Bitget'te ilk gerçek auto-trade pozisyonu açıldı.

- Signal: `SETUP STORED: DOGE/USDT long zone=[0.0941-0.0944] conf=72 tier=B` @ 08:48:39
- Execute: `Auto-trade EXECUTING: DOGE/USDT long | R=$10 | entry=0.0943 sl=0.0936 | amount=15432 coin ($1454 notional, $73 margin) | 20x isolated` @ 08:48:50
- TP1 hit: 10:11 UTC (entry+0.8R'a ulaştı)
- Pozisyon durumu (2026-04-20 14:00 UTC itibariyle): **hala açık**, BE SL `0.09424` seviyesinde bekliyor

Bu milestone [[decisions/2026-04-19-signal-only-mode-semantics]]'te netleştirilen `signal_only + auto_trade.enabled` kasıtlı kombinasyonunun ürünü.

---

## Bug: Tracker BE seviyesi ≠ Live BE seviyesi

### Bulunan sorun

Dashboard #294 DOGE pozisyonunu "breakeven @ +0.3R" olarak kapalı gösterdi. Ama Bitget'te pozisyon hala açık, SL `0.09424`'te bekliyor (henüz tetiklenmedi).

### Root cause

Üç sistem BE seviyesi için farklı formül kullanıyordu:

| Sistem | Formül | DOGE için değer |
|--------|--------|-----------------|
| **Live** (`execution/position_manager.py:643`) | `entry * 0.9999` | **0.09424** |
| **Backtester** (`backtest/system_backtester.py:48`) | `be_offset_r = 0.0` → entry | 0.09425 |
| **Tracker** (`dashboard/signal_tracker.py:419`) | `entry + risk * 0.2` | **0.09438** |

Tracker profit-lock seviyesi kullanıyordu (entry'nin +0.2R üstü). 1m bar 11:01 UTC'de low=0.09437 → tracker'ın seviyesi 0.09438'e 1 tick yakın → "BE hit" yazdı. Live SL ise 0.09424'te, hiç tetiklenmedi.

### Commit arkeolojisi

**LIVE kod tarafı (position_manager.py):** — `entry + 0.2R` gibi bir şey **hiç olmadı**. Sadece teknik offset:

- Başlangıç (2026-03-12 öncesi): `be_price = entry` (tam entry)
- **2026-04-14** `c1997aa` — "BE SL offset from entry": Bitget error 40917 ("Stop price for long positions please < mark price") — tam entry'de SL reddediliyor. 0.01% offset eklendi: `entry * 0.9999` (long), `entry * 1.0001` (short). **Bu 0.2R değil, 1 bps teknik zorunluluk.**

**TRACKER tarafı (signal_tracker.py):** — asıl sapma burada:

- **2026-03-24** `ddfbc90` — "fix: 4 critical backtest≠live gap bugs": Tracker'da `entry` → `entry + risk * 0.2` değişti. Commit mesajı iddia etti: *"matches backtester"* (o tarihte backtester default'u `be_offset_r=0.2` idi, kısa ömürlü). **Gerçekte live koddan sapma — live hiç 0.2R kullanmamıştı.**
- **2026-03-26** `3616eec` — "scoring v2": Backtester `be_offset_r: 0.2 → 0.0` (comment: *"BE = exact entry (aligned with live position_manager)"*). **Tracker güncellenmedi — unutuldu.**
- **2026-04-20** (bu fix) — Tracker live'a eşitlendi: `entry * 0.9999` (long), `entry * 1.0001` (short).

**Net sonuç:**
- Live'da 0.2R **hiçbir zaman** yoktu — sadece 1 bps teknik offset (`c1997aa`, 2026-04-14'ten beri)
- Tracker 27 gün boyunca (`ddfbc90` 2026-03-24 → bugün) yalnız başına 0.2R kullandı
- Gerçek auto-trade ilk kez tetiklendi ve sapma gün yüzüne çıktı

### Fix

`dashboard/signal_tracker.py` 4 yerde değişti:

| Satır | Eski | Yeni |
|-------|------|------|
| 289 (LONG ticker) | `price <= entry` | `price <= entry * 0.9999` |
| 302 (SHORT ticker) | `price >= entry` | `price >= entry * 1.0001` |
| 419 (LONG OHLCV) | `entry + risk * 0.2` | `entry * 0.9999` |
| 463 (SHORT OHLCV) | `entry - risk * 0.2` | `entry * 1.0001` |

Log mesajları güncellendi: `(entry+0.2R)` → `(entry*0.9999, live mirror)`.

PnL formülü (`_mark_breakeven`: `pnl_pct = tp1_r / 3`) **dokunulmadı** — live partial close oranı 1/3 olduğu için (`position_manager.py:425`), tracker formülü zaten doğru (0.8R/3 = 0.27R ≈ dashboard'daki değer).

### DB rollback (#294 DOGE)

```sql
UPDATE tracked_signals
SET status='tp1_hit', exit_price=NULL, pnl_pct=NULL
WHERE id=294;
```

- `tp1_hit_at` korundu (10:11 UTC gerçekten TP1 vurdu)
- `status='breakeven' → 'tp1_hit'` (pozisyon hala açık, gerçek outcome bekleniyor)
- `exit_price, pnl_pct` null'landı (tracker düzeltilmiş formülle trade kapandığında tekrar yazar)

---

## Açık uyarı

Tracker fix'i sadece ileriye dönük. Eski tracked_signals'te `breakeven` statüsüyle kapanmış trade'ler varsa, onların PnL'leri `entry + 0.2R` seviyesinde "BE" olarak sayılmış — gerçekte live'da daha sonra kapanmış olabilirler. Full reconcile için exchange fill history gerekli (bkz: geçmişte önerilen **C seçeneği** — exchange verisine bağla).

Şu an bu önemli değil çünkü bu **ilk gerçek auto-trade**. Öncesi manuel/FYI dönemiydi.

---

## Kaynaklar

- Railway logs: `[2026-04-20 11:01:14] BE_TRIGGER #294 DOGE/USDT LONG: candle=... low=0.09437000 <= be_level=0.09437960 (entry+0.2R)`
- Bitget screenshot: SL order `Mark price <= 0.09424 USDT`, Status: Waiting
- Kod: `dashboard/signal_tracker.py:289,302,419,463`, `execution/position_manager.py:643`, `backtest/system_backtester.py:48`
- Commits: `ddfbc90` (bug introduced), `3616eec` (backtester realigned, tracker forgotten), bu commit (tracker aligned)
