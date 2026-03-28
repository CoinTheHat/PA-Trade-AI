#!/usr/bin/env python3
"""
analyze_trades.py — Trade parameter analysis

Loads backtest trade JSON(s) and shows which parameters correlate with
SL vs TP2 vs BE outcomes. Helps identify what to tune.

Usage:
    python scripts/analyze_trades.py logs/bt_custom_*_trades.json
    python scripts/analyze_trades.py logs/bt_custom_BTC_USDT_365d_1y_combined_BTC_trades.json
    python scripts/analyze_trades.py logs/ --concept fvg_retrace
    python scripts/analyze_trades.py logs/ --concept ifvg_entry --pair SOL/USDT
"""

from __future__ import annotations
import sys
import json
import glob
import argparse
from pathlib import Path
from collections import defaultdict


# ── Helpers ─────────────────────────────────────────────────────────────────

def _exit_category(exit_reason: str, tp1_taken: bool = False) -> str:
    mapping = {
        "stop_loss":     "SL",
        "take_profit_2": "TP2",
        "breakeven":     "BE",
        "be_exit":       "BE",
        "trailing_stop": "TRAIL",
        "max_holding":   "TIMEOUT",
        "end_of_data":   "EOD",
    }
    return mapping.get(exit_reason, exit_reason.upper() if exit_reason else "UNKNOWN")


def _avg(values: list) -> float | None:
    numeric = [v for v in values if isinstance(v, (int, float)) and v is not None]
    return sum(numeric) / len(numeric) if numeric else None


def _pct(count: int, total: int) -> str:
    return f"{count / total * 100:.1f}%" if total > 0 else "  N/A"


def _fmt(val: float | None, decimals: int = 2) -> str:
    if val is None:
        return "    N/A"
    return f"{val:+8.{decimals}f}"


# ── Main ─────────────────────────────────────────────────────────────────────

def main():
    p = argparse.ArgumentParser(description="Analyze backtest trade JSON files")
    p.add_argument("files", nargs="+", help="Trade JSON files or directory (glob supported)")
    p.add_argument("--concept", help="Filter by concept (e.g. fvg_retrace)")
    p.add_argument("--pair",    help="Filter by pair (e.g. BTC/USDT)")
    p.add_argument("--direction", choices=["long", "short"], help="Filter by direction")
    p.add_argument("--min-group", type=int, default=5,
                   help="Min trades per group to show in tables (default: 5)")
    args = p.parse_args()

    # ── Collect files ────────────────────────────────────────────────────────
    all_files: list[str] = []
    for pattern in args.files:
        path = Path(pattern)
        if path.is_dir():
            all_files.extend(str(f) for f in path.glob("*_trades.json"))
        else:
            expanded = glob.glob(pattern)
            if expanded:
                all_files.extend(expanded)
            elif path.exists():
                all_files.append(pattern)

    if not all_files:
        print("No trade JSON files found!")
        sys.exit(1)

    # ── Load trades ──────────────────────────────────────────────────────────
    trades: list[dict] = []
    for fpath in sorted(all_files):
        try:
            with open(fpath, "r", encoding="utf-8") as f:
                data = json.load(f)
            batch = data.get("trades", [])
            trades.extend(batch)
        except Exception as e:
            print(f"  [WARN] Could not load {fpath}: {e}")

    print(f"\nLoaded {len(trades)} trades from {len(all_files)} file(s)")

    # ── Filters ──────────────────────────────────────────────────────────────
    if args.concept:
        trades = [t for t in trades if t.get("concept") == args.concept]
        print(f"  concept filter '{args.concept}': {len(trades)} trades")
    if args.pair:
        trades = [t for t in trades if t.get("pair") == args.pair]
        print(f"  pair filter '{args.pair}': {len(trades)} trades")
    if args.direction:
        trades = [t for t in trades if t.get("direction") == args.direction]
        print(f"  direction filter '{args.direction}': {len(trades)} trades")

    if not trades:
        print("No trades after filtering!")
        sys.exit(1)

    # ── Enrich trades ────────────────────────────────────────────────────────
    for t in trades:
        # exit_category (may already be in JSON from new export)
        if "exit_category" not in t:
            t["exit_category"] = _exit_category(
                t.get("exit_reason", ""), t.get("tp1_taken", False)
            )

        # sl_pct (may already be in JSON)
        if "sl_pct" not in t or t["sl_pct"] == 0:
            entry = t.get("entry_price", 0)
            sl    = t.get("stop_loss", 0)
            if entry > 0 and sl > 0:
                t["sl_pct"] = abs(entry - sl) / entry * 100

        # Flatten score_breakdown → bd_* columns
        bd = t.get("score_breakdown", {})
        for k, v in bd.items():
            t[f"bd_{k}"] = v

    # ── Group by exit category ───────────────────────────────────────────────
    groups: dict[str, list[dict]] = defaultdict(list)
    for t in trades:
        groups[t["exit_category"]].append(t)

    sl_g   = groups.get("SL",   [])
    tp2_g  = groups.get("TP2",  [])
    be_g   = groups.get("BE",   [])

    # ── SECTION 1: Overview ──────────────────────────────────────────────────
    total = len(trades)
    print("\n" + "=" * 72)
    print("  EXIT CATEGORY BREAKDOWN")
    print("=" * 72)
    print(f"  {'Category':<10} {'Count':>6} {'%':>7}   {'avg pnl_r':>10}   {'avg mfe_r':>10}")
    print("  " + "-" * 55)
    for cat in ["TP2", "BE", "SL", "TRAIL", "TIMEOUT", "EOD"]:
        g = groups.get(cat, [])
        if not g:
            continue
        avg_r   = _avg([t.get("risk_reward", 0) for t in g])
        avg_mfe = _avg([t.get("mfe_r", 0) for t in g])
        print(f"  {cat:<10} {len(g):>6} {_pct(len(g), total):>7}   "
              f"{_fmt(avg_r):>10}   {_fmt(avg_mfe):>10}")

    if not sl_g and not tp2_g:
        print("\n[!] No SL or TP2 trades found — nothing to compare.")
        return

    # ── SECTION 2: Numeric parameter comparison ──────────────────────────────
    numeric_params = [
        # (json_key,               display_label)
        ("sl_pct",                 "SL Distance %"),
        ("confidence_score",       "Conf. Score"),
        ("mfe_r",                  "MFE (R)"),
        ("mae_r",                  "MAE (R)"),
        ("bars_held",              "Bars Held"),
        ("bd_base",                "Score Base"),
        ("bd_zone_quality",        "Zone Quality"),
        ("bd_htf_trend",           "HTF Trend"),
        ("bd_counter_trend",       "Counter Trend"),
        ("bd_mtf_trend",           "MTF Trend"),
        ("bd_ltf_trend",           "LTF Trend"),
        ("bd_premium_discount",    "Premium/Discount"),
        ("bd_pinbar_penalty",      "Pinbar Penalty"),
        ("bd_mtf_against",         "MTF Against"),
        ("bd_ifvg_sweep_bonus",    "IFVG Sweep Bonus"),
        ("bd_inv_displacement_bonus", "InvDisp Bonus"),
        ("bd_btc_conflict",        "BTC Conflict"),
        ("bd_btc_trend",           "BTC Trend"),
    ]

    print("\n" + "=" * 72)
    print("  NUMERIC PARAMETERS  (avg per exit category)")
    print(f"  {'Parameter':<26}  {'SL':>9}  {'BE':>9}  {'TP2':>9}  {'TP2-SL':>9}")
    print("  " + "-" * 62)

    significant: list[tuple[float, str, str, float, float]] = []

    for key, label in numeric_params:
        sl_vals  = [t[key] for t in sl_g  if key in t and isinstance(t[key], (int, float))]
        be_vals  = [t[key] for t in be_g  if key in t and isinstance(t[key], (int, float))]
        tp2_vals = [t[key] for t in tp2_g if key in t and isinstance(t[key], (int, float))]

        if not sl_vals and not tp2_vals:
            continue

        sl_avg  = _avg(sl_vals)
        be_avg  = _avg(be_vals)
        tp2_avg = _avg(tp2_vals)

        diff = (tp2_avg - sl_avg) if (sl_avg is not None and tp2_avg is not None) else None
        marker = "  ◄◄" if diff is not None and abs(diff) >= 0.8 else ""

        print(f"  {label:<26}  {_fmt(sl_avg)}  {_fmt(be_avg)}  {_fmt(tp2_avg)}  {_fmt(diff)}{marker}")

        if diff is not None and abs(diff) >= 0.3:
            significant.append((abs(diff), label, key,
                                 sl_avg if sl_avg else 0.0,
                                 tp2_avg if tp2_avg else 0.0))

    # ── SECTION 3: Categorical parameters ────────────────────────────────────
    cat_params = [
        ("bd_confirm",       "Confirmation Type"),
        ("bd_zone_tf",       "Zone TF (breakdown)"),
        ("zone_timeframe",   "Zone TF (stored)"),
        ("direction",        "Direction"),
        ("concept",          "Concept"),
    ]

    print("\n" + "=" * 72)
    print("  CATEGORICAL PARAMETERS  (% distribution per category)")
    print("=" * 72)

    for key, label in cat_params:
        # Collect unique values
        val_data: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
        for t in trades:
            v = str(t.get(key) or "N/A")
            cat = t.get("exit_category", "UNK")
            val_data[v][cat]    += 1
            val_data[v]["_tot"] += 1

        present = {k: v for k, v in val_data.items()
                   if v["_tot"] >= args.min_group}
        if not present:
            continue

        print(f"\n  {label}:")
        print(f"  {'Value':<18} {'Tot':>5}  {'SL%':>7}  {'BE%':>7}  {'TP2%':>7}")

        for val in sorted(present, key=lambda x: -present[x]["_tot"]):
            vc  = present[val]
            tot = vc["_tot"]
            s_  = _pct(vc.get("SL", 0),  tot)
            b_  = _pct(vc.get("BE", 0),  tot)
            t_  = _pct(vc.get("TP2", 0), tot)
            print(f"  {val:<18} {tot:>5}  {s_:>7}  {b_:>7}  {t_:>7}")

    # ── SECTION 4: MFE=0 deep-dive ───────────────────────────────────────────
    print("\n" + "=" * 72)
    print("  MFE ANALYSIS  (trades that never went in our favor)")
    print("=" * 72)

    mfe0_sl = [t for t in sl_g if t.get("mfe_r", 999) < 0.1]
    if sl_g:
        print(f"\n  SL trades with MFE < 0.1R: {len(mfe0_sl)}/{len(sl_g)}"
              f"  ({_pct(len(mfe0_sl), len(sl_g))} of all SLs)")
    else:
        print("  No SL trades.")

    if mfe0_sl:
        print("  Common patterns in MFE≈0 SLs:")
        for key in ["bd_counter_trend", "bd_zone_quality", "bd_confirm",
                    "zone_timeframe", "sl_pct", "direction", "concept"]:
            vals = [t.get(key) for t in mfe0_sl if t.get(key) is not None]
            if not vals:
                continue
            if all(isinstance(v, (int, float)) for v in vals):
                print(f"    {key:<28}: avg = {sum(vals)/len(vals):+.2f}")
            else:
                from collections import Counter
                top = Counter(str(v) for v in vals).most_common(4)
                print(f"    {key:<28}: " + "  ".join(f"{v}({c})" for v, c in top))

    # ── SECTION 5: SL distribution by sl_pct bucket ──────────────────────────
    print("\n" + "=" * 72)
    print("  SL DISTANCE % BUCKETS")
    print("=" * 72)

    buckets = {"<0.5%": [], "0.5-0.8%": [], "0.8-1.2%": [], "1.2-1.8%": [], ">1.8%": []}
    for t in trades:
        sp = t.get("sl_pct", 0)
        if sp < 0.5:
            buckets["<0.5%"].append(t)
        elif sp < 0.8:
            buckets["0.5-0.8%"].append(t)
        elif sp < 1.2:
            buckets["0.8-1.2%"].append(t)
        elif sp < 1.8:
            buckets["1.2-1.8%"].append(t)
        else:
            buckets[">1.8%"].append(t)

    print(f"\n  {'Bucket':<12} {'Tot':>5}  {'SL%':>7}  {'BE%':>7}  {'TP2%':>7}  {'avg_mfe':>9}")
    for bname, blist in buckets.items():
        if len(blist) < args.min_group:
            continue
        s_  = sum(1 for t in blist if t.get("exit_category") == "SL")
        b_  = sum(1 for t in blist if t.get("exit_category") == "BE")
        t_  = sum(1 for t in blist if t.get("exit_category") == "TP2")
        tot = len(blist)
        avg_mfe = _avg([t.get("mfe_r", 0) for t in blist])
        print(f"  {bname:<12} {tot:>5}  {_pct(s_, tot):>7}  {_pct(b_, tot):>7}"
              f"  {_pct(t_, tot):>7}  {_fmt(avg_mfe):>9}")

    # ── SECTION 6: Key findings ───────────────────────────────────────────────
    if significant:
        significant.sort(reverse=True)
        print("\n" + "=" * 72)
        print("  KEY FINDINGS  (parameters with biggest SL↔TP2 difference)")
        print("=" * 72)
        for diff, label, key, sl_avg, tp2_avg in significant[:12]:
            direction = "higher = better ↑" if tp2_avg > sl_avg else "lower = better ↓"
            print(f"  ► {label:<28}  SL={sl_avg:+.2f}  TP2={tp2_avg:+.2f}"
                  f"  Δ={tp2_avg - sl_avg:+.2f}  ({direction})")

    print("\n" + "=" * 72)
    print(f"  Total trades analyzed: {total}")
    if args.concept:
        print(f"  Concept: {args.concept}")
    if args.pair:
        print(f"  Pair: {args.pair}")
    print("=" * 72 + "\n")


if __name__ == "__main__":
    main()
