## Task: Reduce rejection TTL values to minimize alert delay

### Problem
Tokens are first seen at ~$30-50k MC but alerts fire at ~$100-180k MC because rejection TTLs (15-20 min) cause tokens to pump 2-5x before being re-scanned. Average delay is 2.5x — half the upside is lost waiting.

### Changes
Find where rejection TTLs are defined (likely in `jobs/TokenScanJob.ts` or a config file) and update:

| Rejection Reason | Current TTL | New TTL | Why |
|---|---|---|---|
| Low Liquidity | 15 min | **3 min** | Liq can change fast in memecoins |
| High Liq Ratio (>70%) | 20 min | **3 min** | Same — ratio drops as buys come in |
| Whale Risk | 15 min | **5 min** | Whales can sell quickly, distribution changes |
| Bot Risk (low holders) | 15 min | **5 min** | Holders grow fast in early phase |
| Sniper Bundling | (current) | **5 min** | Re-check after initial sniper activity settles |
| Weak Score 45-50 | 2 min | **2 min** | Already fast, keep as is |
| Weak Score 40-45 | 5 min | **3 min** | Slight reduction |
| No Scenario Match | 10 min | **3 min** | Scenarios may match after metrics change |

### Important
- Do NOT change scan interval (60s) or any other timing
- Do NOT change gate thresholds — only TTL durations
- The token will still be rejected if it doesn't pass gates — we're just re-checking sooner

### Verify
1. `npx tsc --noEmit`
2. Log the TTL values on startup to confirm new values are active
3. Monitor first_seen_mc vs alert_mc gap over next 24h — should shrink significantly
