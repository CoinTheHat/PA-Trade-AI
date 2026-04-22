---
title: Lighter Parity Round 2 — 1w TF, strict HTF, 1h exceptions
tags: [decision, lighter, parity, 2026-04]
date: 2026-04-22
status: active
related:
  - "[[decisions/2026-04-20-lighter-parity-fixes]]"
  - "[[syntheses/2026-04-22-lighter-vs-bitget-chatgpt-audit]]"
  - "[[entities/exchanges/lighter]]"
---

# Lighter Parity Fixes — Round 2

## Bağlam

Round 1 (2026-04-20): [[decisions/2026-04-20-lighter-parity-fixes]] — 1w/1d/4h hierarchy re-enabled, W-SAT resample, WL enforce, BE level, .dockerignore.

Round 1 sonrası Lighter hâlâ 0 tracked_signal üretti (48 saat). ChatGPT parity audit ([[syntheses/2026-04-22-lighter-vs-bitget-chatgpt-audit]]) **3 atlanmış kritik bulgu** ortaya çıkardı:

## Fix'ler (Commit `bd1179d`, Pa-Lighter.git/main)

### 1. `ALL_SCAN_TFS` — `1w` eklendi (CRITICAL)

**Eski:**
```python
ALL_SCAN_TFS = ["5m", "15m", "1h", "4h", "1d"]  # 1w dropped
```

**Yeni:**
```python
ALL_SCAN_TFS = ["5m", "15m", "1h", "4h", "1d", "1w"]
```

Round 1'de `SCAN_HIERARCHIES`'e `1w/1d/4h` geri eklenmişti ama `ALL_SCAN_TFS`'e 1w eklenmemiş — yani analysis_loop 1w data fetch etmiyor → `scan_pair()` içinde silent fallback `list(df_dict.values())[0]` (genelde 15m) kullanıyor. Sonuç: 1w HTF trend garbage, hiç swing/position setup yok.

**Kanıt (fix sonrası)**: Scan cycle #1 sonrasında ilk kez `SETUP STORED: XAU/USDT short zone=[4763.78-4778.09] conf=86 strategy=PA (fvg_retrace) tf=1w/1d/4h tier=A` — 1w/1d/4h hierarchy ilk kez gerçekten çalıştı.

### 2. `scan_pair` — Strict HTF check (silent fallback kaldırıldı)

**Eski:**
```python
htf_df = df_dict.get(htf, list(df_dict.values())[0])
mtf_df = df_dict.get(mtf, list(df_dict.values())[1] if len(df_dict) > 1 else htf_df)
ltf_df = df_dict.get(ltf, list(df_dict.values())[-1])
```

**Yeni:**
```python
_missing = [tf for tf in (htf, mtf, ltf) if tf not in df_dict or df_dict[tf] is None or df_dict[tf].empty]
if _missing:
    logger.warning("scan_pair: %s missing TF data %s ...", pair, _missing)
    return None
htf_df = df_dict[htf]
mtf_df = df_dict[mtf]
ltf_df = df_dict[ltf]
```

Round 1'deki 1w TF eksikliği silent fallback yüzünden görünmez kalmıştı. Bu fix aynı cinsten silent bug'ları erken yakalar.

### 3. `_1h_trade_pairs` + `_1h_trade_combos` — Lighter'a port

Bitget'te 2026-04-20'de eklenmişti ([[decisions/2026-04-20-cl-1h-trade-eligibility]], [[decisions/2026-04-20-cl-1h-trade-eligibility]] extensions). Lighter'a yansıtılmamıştı.

**Config schema eklendi:**
```json
"_1h_trade_pairs": [],
"_1h_trade_combos": {}
```

**Scanner mantığı:**
```python
_1h_pair_ok = (ltf == "1h" and pair in _1h_trade_pairs)
_1h_combo_ok = (ltf == "1h" and pair in _1h_trade_combos
                 and match.concept_name in _1h_trade_combos.get(pair, []))
_1h_trade_ok = _1h_pair_ok or _1h_combo_ok
_4h_trade_ok = (ltf == "4h" and match.concept_name in _4h_whitelist)
if ltf in ("1h", "4h") and not (_4h_trade_ok or _1h_trade_ok):
    # near-miss
```

Şu an boş, Lighter kendi verisi birikince doldurulacak.

### 4. Defensive bid/ask extraction (sonradan yetersiz çıktı)

`exchange/lighter_exchange.py::get_ticker` response'undan farklı field adlarını probe etti (`best_bid`, `bid_price`, vs). Amaç: SDK bid/ask sunuyorsa yakalamak.

**Deploy sonrası log**: Hepsi `bid_raw=None ask_raw=None` → SDK'da bu alanlar **yok**. `orderBookDetails` endpoint bid/ask expose etmiyor.

Bu fix yetersiz kaldı → [[decisions/2026-04-22-lighter-bbo-fix]] ile gerçek endpoint (`orderBookOrders`) eklendi.

## İzlenecek

- `1w forced-resample ... W-SAT` INFO satırları log'da (artık görülüyor)
- `SETUP STORED: ... tf=1w/1d/4h` — swing tier setup'ları (XAU gördük, başka pair'ler takip edilecek)
- `scan_pair: %s missing TF data` WARNING — hiç çıkmamalı artık

## Kaynak

- [[syntheses/2026-04-22-lighter-vs-bitget-chatgpt-audit]]
- Commit: `bd1179d` (Pa-Lighter.git/main)
