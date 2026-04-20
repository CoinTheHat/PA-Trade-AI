---
title: Parity Logs Added (both bots)
tags: [decision, parity, logging, 2026-04]
date: 2026-04-18
status: active
related:
  - "[[concepts/forming_candle_parity]]"
  - "[[decisions/2026-04-18-align-lighter-to-bitget]]"
  - "[[entities/files/market_scanner]]"
---

# Parity Logs Added — Bitget + Lighter

## Karar

İki bota A/B diff log'ları eklendi. Aynı bar ve sinyal olay'larını yapılandırılmış formatta yazıyor. PARITY_LOG env var ile aç/kapa.

## Neden

Lighter migration sonrası iki bot farklı sinyal üretebiliyor muydu? Log'suz görmek zor. Ham stdout ile diff etmek için structured format lazım.

## Log Formatı

### PARITY-BAR
Her `scan_pair` başında, hierarchy için fetch edilen tüm TF'ler için:

```
[PARITY-BAR] <pair> <tf> bars=<N> last_ts=<epoch> o=<O> h=<H> l=<L> c=<C> sha=<md5_8char>
```

`sha` = son 10 bar'ın md5 fingerprint'i. İki bot'un aynı pair+tf için aynı sha'ya sahip olması → tam parity.

### PARITY-SIG
Her `_handle_signal` (valid) ve `_save_filtered_signal` (near_miss) çağrısında:

```
[PARITY-SIG] <pair> <tf> concept=<X> dir=<long|short> score=<S> rr=<RR> \
             entry=<E> sl=<SL> tp1=<T1> tp2=<T2> outcome=<valid|near_miss> \
             reason=<hard_reject sebep veya boş>
```

## Implementation

`scanner/market_scanner.py` başında env var kontrolü:
```python
_PARITY_LOG_ENABLED = os.environ.get("PARITY_LOG", "0") in ("1", "true", "True", "yes", "on")

def _parity_bar(pair, tf, df): ...
def _parity_sig(pair, hier, concept, direction, score, rr, entry, sl, tps, outcome, reason=""): ...
```

Çağrılar:
- `scan_pair` içinde `df_dict = filtered` sonrası → `_parity_bar(pair, tf, df)` her TF için
- `_handle_signal` başında → `_parity_sig(... outcome="valid")`
- `_save_filtered_signal` başında → `_parity_sig(... outcome="near_miss", reason=...)`

## Commits

- Bitget: `0c57186` (master, pushed to PA-Trade-AI.git)
- Lighter: `d5e16b1` (lighter-integration, pushed to Pa-Lighter.git/main)

## Nasıl Aç/Kapa

Railway env vars: `PARITY_LOG=1` → açık. Default kapalı (overhead nedeniyle).

## Bulgu

İlk açılışta 15m forming divergence + 1d off-by-one yakalandı → [[decisions/2026-04-18-align-lighter-to-bitget]] ile fix edildi.
