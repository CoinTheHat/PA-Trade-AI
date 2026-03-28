#!/usr/bin/env python3
"""
analyze_trades.py - Backtest trade parameter analysis

Loads backtest trade JSONs and shows which scoring parameters
correlate with SL vs TP2 outcomes, so we can optimize scoring.

Usage:
    python scripts/analyze_trades.py logs/bt_custom_*_trades.json --concept fvg_retrace
    python scripts/analyze_trades.py logs/bt_custom_ETH_USDT_*_trades.json
    python scripts/analyze_trades.py logs/bt_custom_*_trades.json
"""

import sys
import json
import glob
import argparse
from collections import defaultdict, Counter
from pathlib import Path

_EXIT_MAP = {
    "stop_loss":     "SL",
    "take_profit_2": "TP2",
    "breakeven":     "BE",
    "be_exit":       "BE",
    "trailing_stop": "TRAIL",
    "max_holding":   "TIMEOUT",
    "end_of_data":   "EOD",
}


def _avg(lst):
    return sum(lst) / len(lst) if lst else None


def _ps(val):
    return f"{val:+7.2f}" if val is not None else "   N/A "


def _load_trades(patterns, concept=None, pair=None):
    all_files = []
    for pattern in patterns:
        expanded = glob.glob(pattern)
        if expanded:
            all_files.extend(expanded)
        elif Path(pattern).exists():
            all_files.append(pattern)
    if not all_files:
        print("[!] No files found")
        sys.exit(1)

    trades = []
    for fpath in sorted(set(all_files)):
        try:
            data = json.load(open(fpath, encoding="utf-8"))
            trades.extend(data.get("trades", []))
        except Exception as e:
            print(f"[!] Error loading {fpath}: {e}")

    for t in trades:
        if not t.get("exit_category"):
            er = t.get("exit_reason", "")
            t["exit_category"] = _EXIT_MAP.get(er, er.upper() if er else "UNKNOWN")
        if not t.get("sl_pct"):
            entry = t.get("entry_price", 0)
            sl = t.get("stop_loss", 0)
            t["sl_pct"] = abs(entry - sl) / entry * 100 if entry > 0 else 0.0
        for k, v in (t.get("score_breakdown") or {}).items():
            t[f"bd_{k}"] = v

    if concept:
        trades = [t for t in trades if t.get("concept") == concept]
    if pair:
        trades = [t for t in trades if t.get("pair") == pair]
    return trades, all_files


def print_overview(trades, all_files):
    print(f"\n{'='*70}")
    print(f"  TRADE ANALYSIS -- {len(trades)} trades from {len(all_files)} file(s)")
    print(f"{'='*70}")
    pairs = defaultdict(int)
    for t in trades:
        pairs[t.get("pair", "?")] += 1
    print(f"  Pairs: {dict(sorted(pairs.items()))}")
    concepts = defaultdict(int)
    for t in trades:
        concepts[t.get("concept", "?")] += 1
    if len(concepts) > 1:
        print(f"  Concepts: {dict(sorted(concepts.items()))}")
    groups = defaultdict(list)
    for t in trades:
        groups[t["exit_category"]].append(t)
    total = len(trades)
    print(f"\n  {'Category':<10} {'Count':>6} {'%':>6}  {'Avg MFE':>8}  {'Avg MAE':>8}")
    print(f"  {'-'*50}")
    for cat in ["TP2", "BE", "SL", "TRAIL", "TIMEOUT", "EOD"]:
        g = groups.get(cat, [])
        if not g:
            continue
        pct = len(g) / total * 100
        mfe = _avg([t.get("mfe_r", 0) for t in g])
        mae = _avg([t.get("mae_r", 0) for t in g])
        print(f"  {cat:<10} {len(g):>6} {pct:>5.1f}%  {mfe:>+8.2f}R  {mae:>+8.2f}R")
    return groups


def print_numeric_analysis(groups):
    sl_g  = groups.get("SL", [])
    be_g  = groups.get("BE", [])
    tp2_g = groups.get("TP2", [])
    if not sl_g and not tp2_g:
        return []
    params = [
        ("sl_pct",                    "SL Distance %"),
        ("mfe_r",                     "MFE (R)"),
        ("mae_r",                     "MAE (R)"),
        ("bars_held",                 "Bars Held"),
        ("confidence_score",          "Total Score"),
        ("bd_base",                   "Base Score"),
        ("bd_zone_quality",           "Zone Quality"),
        ("bd_htf_trend",              "HTF Trend"),
        ("bd_counter_trend",          "Counter Trend"),
        ("bd_mtf_trend",              "MTF Trend"),
        ("bd_ltf_trend",              "LTF Trend"),
        ("bd_premium_discount",       "Premium/Discount"),
        ("bd_pinbar_penalty",         "Pinbar Penalty"),
        ("bd_mtf_against",            "MTF Against"),
        ("bd_zone_confluence",        "Zone Confluence"),
        ("bd_ifvg_sweep_bonus",       "IFVG Sweep Bonus"),
        ("bd_inv_displacement_bonus", "Inv.Disp Bonus"),
        ("bd_engulfing_bonus",        "Engulfing Bonus"),
    ]
    print(f"\n{'='*70}")
    print(f"  NUMERIC PARAMETERS (avg per exit category)")
    print(f"  {'Parameter':<26} {'SL':>7} {'BE':>7} {'TP2':>7}  {'TP2-SL':>8}")
    print(f"  {'-'*58}")
    significant = []
    for key, label in params:
        sl_v  = [t[key] for t in sl_g  if isinstance(t.get(key), (int, float))]
        be_v  = [t[key] for t in be_g  if isinstance(t.get(key), (int, float))]
        tp2_v = [t[key] for t in tp2_g if isinstance(t.get(key), (int, float))]
        if not sl_v and not tp2_v:
            continue
        sa, ba, ta = _avg(sl_v), _avg(be_v), _avg(tp2_v)
        diff = (ta - sa) if (sa is not None and ta is not None) else None
        marker = ""
        if diff is not None:
            if abs(diff) >= 2.0:
                marker = " <<<"
            elif abs(diff) >= 1.0:
                marker = " <<"
            elif abs(diff) >= 0.5:
                marker = " <"
        print(f"  {label:<26} {_ps(sa)} {_ps(ba)} {_ps(ta)}  {_ps(diff)}{marker}")
        if diff is not None and abs(diff) >= 0.3:
            significant.append((abs(diff), label, key, sa, ta, len(sl_v), len(tp2_v)))
    return significant


def print_categorical_analysis(groups):
    all_t = [t for g in groups.values() for t in g]
    cat_params = [
        ("bd_confirm",    "Confirmation Type"),
        ("bd_zone_tf",    "Zone Timeframe (bd)"),
        ("zone_timeframe","Zone Timeframe"),
        ("direction",     "Direction"),
        ("concept",       "Concept"),
    ]
    print(f"\n{'='*70}")
    print(f"  CATEGORICAL PARAMETERS")
    for key, label in cat_params:
        counts = defaultdict(lambda: defaultdict(int))
        for t in all_t:
            v = str(t.get(key, ""))
            if not v:
                continue
            counts[v][t.get("exit_category", "UNK")] += 1
            counts[v]["total"] += 1
        if not counts or not any(counts[v]["total"] >= 3 for v in counts):
            continue
        print(f"\n  {label}:")
        print(f"    {'Value':<15} {'Total':>6}  {'SL%':>6}  {'BE%':>6}  {'TP2%':>6}")
        print(f"    {'-'*46}")
        for val in sorted(counts.keys(), key=lambda x: -counts[x]["total"]):
            vc = counts[val]
            tot = vc["total"]
            if tot < 3:
                continue
            print(
                f"    {val:<15} {tot:>6}  "
                f"{vc.get('SL',0)/tot*100:>5.1f}%  "
                f"{vc.get('BE',0)/tot*100:>5.1f}%  "
                f"{vc.get('TP2',0)/tot*100:>5.1f}%"
            )


def print_mfe_analysis(groups):
    sl_g  = groups.get("SL", [])
    tp2_g = groups.get("TP2", [])
    if not sl_g:
        return
    print(f"\n{'='*70}")
    print(f"  MFE ANALYSIS")
    mfe0 = [t for t in sl_g if t.get("mfe_r", 999) < 0.2]
    print(f"\n  SL with MFE<0.2R (never favorable): {len(mfe0)}/{len(sl_g)} ({len(mfe0)/len(sl_g)*100:.1f}%)")
    if mfe0:
        print(f"  Patterns in immediate-SL trades:")
        for key in ["bd_counter_trend", "bd_mtf_against", "bd_zone_quality", "sl_pct", "bd_confirm", "zone_timeframe"]:
            vals = [t.get(key) for t in mfe0 if t.get(key) is not None]
            if not vals:
                continue
            if all(isinstance(v, (int, float)) for v in vals):
                print(f"    {key:<32}: avg={_avg(vals):+.2f}")
            else:
                top = Counter(str(v) for v in vals).most_common(3)
                print(f"    {key:<32}: " + "  ".join(f"{v}({c})" for v, c in top))
    sl_mfe  = [t.get("mfe_r", 0) for t in sl_g]
    tp2_mfe = [t.get("mfe_r", 0) for t in tp2_g]
    print(f"\n  SL  avg MFE={_avg(sl_mfe):+.2f}R  max={max(sl_mfe):.2f}R  (>=1R: {sum(1 for x in sl_mfe if x >= 1)})")
    if tp2_mfe:
        print(f"  TP2 avg MFE={_avg(tp2_mfe):+.2f}R  max={max(tp2_mfe):.2f}R")


def print_key_findings(significant):
    if not significant:
        return
    significant.sort(reverse=True)
    print(f"\n{'='*70}")
    print(f"  KEY FINDINGS (by impact)")
    for diff, label, key, sa, ta, ns, nt in significant[:12]:
        direction = "higher=better" if ta > sa else "lower=better"
        print(f"  > {label:<26}: SL={sa:+.2f}  TP2={ta:+.2f}  diff={ta-sa:+.2f}  ({direction})  [sl={ns} tp2={nt}]")
    print(f"\n  ACTIONABLE:")
    for diff, label, key, sa, ta, ns, nt in significant[:6]:
        if ns < 5 or nt < 5:
            continue
        if ta > sa:
            print(f"  -> {label}: raise minimum threshold to filter low-value SL trades")
        else:
            print(f"  -> {label}: add/increase penalty to reduce high-value SL triggers")


def main():
    p = argparse.ArgumentParser(description="Analyze backtest trade JSON files")
    p.add_argument("files", nargs="+", help="Trade JSON files (glob ok)")
    p.add_argument("--concept", help="Filter by concept (fvg_retrace, ifvg_entry, etc.)")
    p.add_argument("--pair",    help="Filter by pair (e.g. ETH/USDT)")
    args = p.parse_args()

    trades, all_files = _load_trades(args.files, args.concept, args.pair)
    if not trades:
        print("No trades found.")
        sys.exit(1)

    groups = print_overview(trades, all_files)
    significant = print_numeric_analysis(groups)
    print_categorical_analysis(groups)
    print_mfe_analysis(groups)
    print_key_findings(significant)
    print(f"\n{'='*70}\n")


if __name__ == "__main__":
    main()
