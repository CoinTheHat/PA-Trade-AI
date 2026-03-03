"""
Quick verification script for the AI Stateful Memory system.
Uses synthetic OHLCV data to bypass exchange connectivity issues.

Usage: python scripts/test_ai_memory.py
"""

import asyncio
import sys
import os
import json
import pandas as pd
import numpy as np

root_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.append(root_dir)

from core.utils import load_json_config
from ai.market_commentator import package_market_data, generate_ai_analysis, AI_ANALYSIS_TEMPLATE
from ai.llm_provider import get_provider


def make_synthetic_df(n=100, base_price=95500.0, bullish=True):
    """Create a simple synthetic OHLCV DataFrame simulating a post-breakout pullback."""
    np.random.seed(42)
    closes = []
    price = base_price
    for i in range(n):
        change = np.random.normal(0.0002 if bullish else -0.0002, 0.003)
        price *= (1 + change)
        closes.append(price)
    
    df = pd.DataFrame({
        "open": [c * np.random.uniform(0.998, 1.001) for c in closes],
        "high": [c * np.random.uniform(1.001, 1.005) for c in closes],
        "low":  [c * np.random.uniform(0.994, 0.999) for c in closes],
        "close": closes,
        "volume": np.random.uniform(100, 1000, n),
    })
    df.index = pd.date_range("2025-01-01", periods=n, freq="15min")
    return df


async def main():
    print("=" * 60)
    print("[TEST] AI Stateful Memory Verification (Offline Mode)")
    print("=" * 60)

    config = load_json_config(os.path.join(root_dir, "config", "config.json"))
    ai_cfg = config.get("ai", {})

    # --- 1. Simulate a previous memory note ---
    memory_file = os.path.join(root_dir, "data", "ai_memory.json")
    test_pair = "BTC/USDT"
    test_note = (
        "Resistance at 95000 was broken strongly. Waiting for pullback/retest to 95000 zone. "
        "If price retests and shows bullish engulfing, enter LONG. "
        "If price instead consolidates above 97000 and forms AMD/PO3, look for continuation."
    )
    os.makedirs(os.path.dirname(memory_file), exist_ok=True)
    with open(memory_file, "w") as f:
        json.dump({test_pair: test_note}, f, indent=2)

    print(f"[TEST] Planted test note for {test_pair}:")
    print(f"  '{test_note[:80]}...'")

    # --- 2. Create synthetic OHLCV data ---
    print(f"\n[TEST] Creating synthetic OHLCV data (simulates post-breakout consolidation)...")
    ltf_df = make_synthetic_df(100, base_price=96000.0, bullish=True)
    mtf_df = make_synthetic_df(50, base_price=95000.0, bullish=True)
    htf_df = make_synthetic_df(30, base_price=90000.0, bullish=True)
    
    df_dict = {"15m": ltf_df, "1h": mtf_df, "4h": htf_df}
    print(f"  ✓ Synthetic dataframes created (15m:{len(ltf_df)}, 1h:{len(mtf_df)}, 4h:{len(htf_df)} candles)")

    # --- 3. Check prompt injection ---
    market_data = package_market_data(
        pair=test_pair,
        df_dict=df_dict,
        config=config,
        supports=[],
        resistances=[],
        sellside_liq=None,
        buyside_liq=None,
        kill_zone="",
        momentum="N/A",
        previous_ai_note=test_note,
    )

    print("\n[TEST] Verifying memory injection in AI prompt...")
    full_prompt = AI_ANALYSIS_TEMPLATE.format(**market_data)

    if "ÖNCEKİ TARAMADAN NOTUN" in full_prompt:
        print("  ✓ Previous note header found in prompt!")
    else:
        print("  ✗ Previous note header MISSING from prompt!")

    if "95000" in full_prompt:
        print("  ✓ Previous note CONTENT found in prompt body!")
    else:
        print("  ✗ Previous note CONTENT missing from prompt body!")

    # --- 4. Run real AI analysis ---
    print(f"\n[TEST] Sending to AI ({ai_cfg.get('provider','?')} / {ai_cfg.get('model','?')})...")
    llm = get_provider(ai_cfg)
    result = await generate_ai_analysis(llm, test_pair, market_data, config=config)

    print("\n" + "=" * 60)
    print("[RESULT]")
    print("=" * 60)

    if result is None:
        print("  AI returned None — no note, no entry. This is valid behavior.")
        return

    entry = result.get("entry_price", 0)
    note_out = str(result.get("save_note_for_next_scan", "")).strip()
    analysis = result.get("analysis", "N/A")
    confidence = result.get("confidence", 0)
    best_concept = result.get("best_concept", "N/A")

    print(f"  Direction    : {result.get('direction', 'N/A')}")
    print(f"  Entry        : {entry}")
    print(f"  Confidence   : {confidence}")
    print(f"  Best Concept : {best_concept}")
    print(f"  Analysis(TR) : {analysis[:150]}")

    print("\n[MEMORY CHECK]")
    if entry == 0 or not entry:
        print("  ✓ AI did NOT enter (entry=0) — Anti-FOMO rule respected!")
    else:
        print(f"  ⚡ AI entered at {entry} — trade signal generated.")

    if note_out:
        print(f"  ✓ New memory note saved (English):\n    '{note_out}'")
        with open(memory_file, "w") as f:
            json.dump({test_pair: note_out}, f, indent=2)
        print(f"  ✓ Persisted to: {memory_file}")
    else:
        print("  [INFO] Note is empty — AI cleared its memory (either entered or no more setups).")
        with open(memory_file, "w") as f:
            json.dump({}, f)

    print("\n[TEST] ✓ All checks complete!")


if __name__ == "__main__":
    asyncio.run(main())
