---
title: Dust Filter in Duplicate Pair Check ($5 threshold)
tags: [decision, bitget, auto-trade, bug-fix, 2026-04]
date: 2026-04-20
status: active
related:
  - "[[entities/files/market_scanner]]"
  - "[[decisions/2026-04-14-auto-trade-r10-20x]]"
---

# Dust Filter — Duplicate Pair Check

## Gözlemlenen Bug

TAO/USDT trade timeline:
- 2026-04-20 07:31 UTC — TP2 fill: 9.870 TAO @ 247.25
- 2026-04-20 07:31 → 2026-04-21 04:40 — **21 SAAT dust bekledi** (0.010 TAO ≈ $2.50)
- 2026-04-21 04:40 UTC — dust manuel cleanup

21 saat boyunca bot'un `duplicate pair check`'i TAO'yu "açık pozisyon" olarak gördü → yeni TAO sinyalleri hepsi SKIP edildi → fırsat kaybı.

## Root Cause

`execution/position_manager.py:725`:
```python
tp2_amount = remaining_amount * 0.999   # %0.1 KASITLI AZ
```

Yorum: *"Safety shave: reduce TP2 amount by 0.1% ... Avoids 'position is insufficient' from rounding drift (e.g. exchange internal 8.59998 vs displayed 8.6000)"*

Bu shave **bilerek konmuş** — Bitget'in internal/displayed precision farkına karşı koruma. Kaldırmak "position is insufficient" hatalarını geri getirir → TP2 hiç konulmayabilir → daha kötü.

Kabul edilmiş trade-off: her TP2 fill'de ~0.1% dust kalır.

## Sorun

`exchange/ccxt_exchange.py:516` duplicate check'te pozisyon filtresi:
```python
if contracts == 0 and notional == 0:
    continue
```

Yalnız **tam sıfır** pozisyonlar atlanıyor. 0.010 TAO = contracts > 0 → "açık pozisyon" → duplicate check engeller.

## Fix (Commit `d45cf04`)

`scanner/market_scanner.py:2934+` duplicate check genişletildi:

```python
MIN_POSITION_USDT = 5.0
for p in open_positions:
    notional = abs(amt) * price
    if notional < MIN_POSITION_USDT:
        continue   # dust, ignore
    pos_bases.add(_base_symbol(sym))
```

## Threshold Mantığı ($5 USDT)

| Senaryo | Notional | Result |
|---------|----------|--------|
| Gerçek R=$20 / 10x / 0.5% SL | ~$4000 | COUNT ✓ |
| Gerçek R=$20 / 20x / 1% SL | ~$2000 | COUNT ✓ |
| Gerçek R=$10 (eski) en küçük | ~$500+ | COUNT ✓ |
| 0.010 TAO dust @ $250 | $2.50 | IGNORE ✓ |
| 1 DOGE dust @ $0.09 | $0.09 | IGNORE ✓ |

8 edge case test → 8/8 pass.

## Alternatif Seçenekler (Uygulanmadı)

- **B**: TP2 fill sonrası auto dust-close (ekstra market order) → fee minimum ama extra API call, kompleks fail senaryoları
- **C**: `tp2_amount * 0.999` shave kaldır → "position is insufficient" hatası geri gelir, TP2 başarısız olabilir

## İzlenecek

- Deploy sonrası log: `Dust ignored for duplicate check: ... notional=$X.XX < $5`
- Dust olan pair'de yeni sinyal geldiğinde normal açılmalı
- Gerçek $5+ pozisyon asla yanlış ignore edilmemeli

## Kullanıcı Not

User dust'ı **manuel** kapatacağını bildirdi. Fix dolayısıyla "zorunlu manuel cleanup" ortadan kalkmıyor — sadece dust sırasında bot kilitlenmesini önlüyor.

## Kaynak

- TAO trade screenshot (Bitget Order History, 2026-04-20/21)
- Commit: `d45cf04` (master)
