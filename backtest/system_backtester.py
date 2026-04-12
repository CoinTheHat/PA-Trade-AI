"""
System Backtester -- replay the full signal engine (multi-strategy + AI roles).

This module is intentionally separate from the existing single-strategy
`Backtester` so the live system code path remains untouched.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime
from types import SimpleNamespace
from typing import Awaitable, Callable, Optional

import pandas as pd

from backtest.backtester import Backtester, BacktestTrade, BacktestResult
from core.signal_engine import Signal
from core.risk_manager import calculate_rr
from core.utils import get_logger

logger = get_logger(__name__)


SignalGenerator = Callable[..., Awaitable[Optional[Signal]]]


@dataclass
class SystemBacktestConfig:
    """Runtime knobs for system replay backtests."""

    window_size: int = 960  # 10 days of 15m data, consistent with live OHLCV_LIMITS
    min_bars_per_tf: int = 80
    max_bars_per_tf: int = 300  # default fallback; overridden per-TF in _build_windowed_df_dict
    max_holding_candles: int = 100
    one_position_only: bool = True
    entry_latency_bars: int = 1  # signal on close -> execute next bar open
    spread_bps: float = 2.0  # 0.02% baseline crypto spread proxy
    use_limit_entries: bool = True  # Limit entry: wait for price to reach zone (aligned with live LimitWatcher)
    market_entry_only: bool = False  # Disable market-only to use limit fill simulation
    signal_check_every_n: int = 1  # check every bar (aligned with live scan frequency)
    fill_window_bars: int = 32  # check next N bars for limit fill (32 x 15m = 8h, matches LimitWatcher)
    trail_only: bool = False  # after TP1, no TP2 — just trail the remaining half
    funding_rate_8h: float = 0.01  # % per 8h funding period (Bitget avg)
    zone_dedup_hours: float = 6.0  # 6h window — 0-6h repeats 64% WR (bad), 6h+ 87-91% (good). Aligned with live.
    cooldown_hours: float = 4.0  # post-SL cooldown (0 = disabled)
    be_offset_r: float = 0.0  # BE = exact entry (aligned with live position_manager)
    pair_cooldown_s: float = 900  # 15 min signal cooldown per pair (aligned with live SIGNAL_PAIR_COOLDOWN)
    duplicate_memory_hours: float = 4.0  # same pair+dir dedup window (aligned with live DUPLICATE_MEMORY_HOURS)
    confirm_bars: int = 0  # 0=disabled (immediate entry), N=wait up to N 15m bars for directional close confirmation
    reanalysis_enabled: bool = False  # Re-analyze at fill time (simulates live LimitWatcher)


def validate_ohlcv_df(df: pd.DataFrame) -> None:
    """Validate a local OHLCV dataframe for replay suitability."""
    required = {"open", "high", "low", "close", "volume"}
    missing = required - set(df.columns)
    if missing:
        raise ValueError(f"Missing OHLCV columns: {sorted(missing)}")
    if not isinstance(df.index, pd.DatetimeIndex):
        raise ValueError("OHLCV dataframe index must be DatetimeIndex")
    if df.index.has_duplicates:
        raise ValueError("OHLCV dataframe has duplicate timestamps")
    if not df.index.is_monotonic_increasing:
        raise ValueError("OHLCV dataframe index must be sorted ascending")
    # Basic OHLC integrity
    if ((df["low"] > df[["open", "high", "close"]].min(axis=1)) | (df["high"] < df[["open", "low", "close"]].max(axis=1))).any():
        raise ValueError("OHLC integrity check failed for one or more rows")


def resample_ohlcv(df: pd.DataFrame, timeframe: str) -> pd.DataFrame:
    """Resample OHLCV dataframe to a higher timeframe."""
    rule_map = {
        "15m": "15min",
        "30m": "30min",
        "1h": "1h",
        "2h": "2h",
        "4h": "4h",
        "6h": "6h",
        "12h": "12h",
        "1d": "1D",
    }
    if timeframe not in rule_map:
        raise ValueError(f"Unsupported resample timeframe: {timeframe}")
    rule = rule_map[timeframe]

    # Clear attrs before resample — cached smc DataFrames in attrs cause
    # "truth value of a DataFrame is ambiguous" inside pandas concat/finalize
    if df.attrs:
        df = df.copy()
        df.attrs.clear()

    out = df.resample(rule, label="right", closed="right").agg(
        {
            "open": "first",
            "high": "max",
            "low": "min",
            "close": "last",
            "volume": "sum",
        }
    )
    out = out.dropna(subset=["open", "high", "low", "close"])
    return out


def build_mtf_from_ltf(
    ltf_df: pd.DataFrame,
    ltf: str = "15m",
    mtf: str = "1h",
    htf: str = "4h",
    base_tf: str | None = None,
) -> dict[str, pd.DataFrame]:
    """Build aligned MTF dataframe dict from a single LTF dataframe.

    If base_tf is set (e.g. "5m"), the input data is at that resolution
    and ALL higher TFs including ltf are resampled from it.
    """
    df = ltf_df.copy()
    validate_ohlcv_df(df)
    if df.index.tz is None:
        df.index = df.index.tz_localize("UTC")
    else:
        df.index = df.index.tz_convert("UTC")

    if base_tf and base_tf != ltf:
        # Data is finer than LTF — resample everything from base
        ltf_resampled = resample_ohlcv(df, ltf)
        mtf_df = resample_ohlcv(df, mtf)
        htf_df = resample_ohlcv(df, htf)
        return {htf: htf_df, mtf: mtf_df, ltf: ltf_resampled}

    mtf_df = resample_ohlcv(df, mtf)
    htf_df = resample_ohlcv(df, htf)
    return {htf: htf_df, mtf: mtf_df, ltf: df}


class SystemBacktester(Backtester):
    """Replay the full signal engine in a backtest loop."""

    def __init__(
        self,
        *args,
        replay_config: SystemBacktestConfig | None = None,
        signal_generator: SignalGenerator | None = None,
        **kwargs,
    ):
        cfg = replay_config or SystemBacktestConfig()
        # Pass config to parent Backtester
        kwargs.setdefault("trail_only", cfg.trail_only)
        kwargs.setdefault("funding_rate_8h", cfg.funding_rate_8h)
        kwargs.setdefault("be_offset_r", cfg.be_offset_r)
        super().__init__(*args, **kwargs)
        self.replay_config = cfg
        if signal_generator is None:
            from backtest.pa_signal_generator import pa_signal_generator
            signal_generator = pa_signal_generator
        self.signal_generator = signal_generator

    async def run_async(
        self,
        df_dict: dict[str, pd.DataFrame],
        config: dict,
        risk_config: dict | None = None,
        ai_config: dict | None = None,
        pair: str = "BTC/USDT",
        result_name: str = "SystemReplay",
        exit_df: pd.DataFrame | None = None,
    ) -> BacktestResult:
        """Run a system-level replay backtest using `generate_signal()`."""
        tf_cfg = config.get("timeframes", {})
        htf_key = tf_cfg.get("htf", "4h")
        mtf_key = tf_cfg.get("mtf", "1h")
        ltf_key = tf_cfg.get("ltf", "15m")

        if ltf_key not in df_dict:
            raise ValueError(f"LTF '{ltf_key}' not found in df_dict")
        ltf_df = df_dict[ltf_key]
        validate_ohlcv_df(ltf_df)

        for tf_name, df in df_dict.items():
            validate_ohlcv_df(df)
            if df.index.tz is None:
                df.index = df.index.tz_localize("UTC")
            else:
                df.index = df.index.tz_convert("UTC")
            df.sort_index(inplace=True)
            df_dict[tf_name] = df

        # Validate and prepare exit_df for sub-bar exit simulation
        if exit_df is not None:
            validate_ohlcv_df(exit_df)
            if exit_df.index.tz is None:
                exit_df.index = exit_df.index.tz_localize("UTC")
            else:
                exit_df.index = exit_df.index.tz_convert("UTC")
            exit_df.sort_index(inplace=True)
            print(f"  Exit simulation: {len(exit_df)} sub-bars loaded")

        cfg = self.replay_config
        total_bars = len(ltf_df)
        if total_bars < cfg.window_size + cfg.entry_latency_bars + 10:
            raise ValueError(f"Not enough bars for system replay: {total_bars}")

        balance = self.initial_balance
        equity_curve = [balance]
        trades: list[BacktestTrade] = []
        current_trade: dict | None = None
        bars_in_trade = 0
        peak_balance = balance
        realized_daily_pnl: dict[str, float] = {}
        last_sl_time = None  # 4h cooldown after stop loss
        used_zones: dict[str, datetime] = {}  # zone fingerprint dedup (aligned with live)
        last_signal_time: datetime | None = None  # pair cooldown (aligned with live SIGNAL_PAIR_COOLDOWN)
        last_signal_levels: dict | None = None  # {direction, entry, sl, time} for duplicate memory
        # Confirmation candle state
        pending_confirmation: dict | None = None
        confirm_accepted = 0
        confirm_skipped = 0
        confirm_sl_before = 0
        reanalysis_pass_count = 0
        reanalysis_fail_count = 0

        replay_total = total_bars - cfg.window_size
        import sys as _sys
        for i in range(cfg.window_size, total_bars):
            # Progress log every 500 bars — write to stderr so it shows in terminal
            # even when stdout is redirected to file
            done = i - cfg.window_size
            if done % 500 == 0:
                pct = done / replay_total * 100
                print(f"  [{done}/{replay_total}] {pct:.0f}% -- trades: {len(trades)}", flush=True)
                _sys.stderr.write(f"\r  {pair} [{done}/{replay_total}] {pct:.0f}% -- trades: {len(trades)}  ")
                _sys.stderr.flush()

            bar = ltf_df.iloc[i]
            bar_time = ltf_df.index[i]

            # Open trade management
            if current_trade is not None:
                bars_in_trade += 1

                # Determine which bars to use for exit checks:
                # If exit_df is available, use its sub-bars (e.g. 5m within 15m)
                # for more granular trailing stop updates and exit detection.
                if exit_df is not None and i > cfg.window_size:
                    prev_time = ltf_df.index[i - 1]
                    sub_mask = (exit_df.index > prev_time) & (exit_df.index <= bar_time)
                    check_bars = exit_df.loc[sub_mask]
                    if len(check_bars) == 0:
                        # Fallback to the LTF bar itself
                        check_bars = ltf_df.iloc[i:i + 1]
                else:
                    check_bars = ltf_df.iloc[i:i + 1]

                exited = False
                exit_bar_time = bar_time
                for cb_pos in range(len(check_bars)):
                    cb = check_bars.iloc[cb_pos]
                    exit_bar_time = check_bars.index[cb_pos]
                    self._update_excursions(current_trade, cb)
                    self._realize_partial_close(current_trade, spread_bps=cfg.spread_bps)
                    exit_price, exit_reason = self._check_exit(
                        current_trade, cb, bars_in_trade, cfg.max_holding_candles
                    )
                    if exit_price > 0:
                        exited = True
                        break

                if exited:
                    self._realize_partial_close(current_trade, spread_bps=cfg.spread_bps)
                    exit_price = self._apply_spread_and_slippage(
                        exit_price, current_trade["direction"], closing=True, spread_bps=cfg.spread_bps, atr=current_trade.get("atr", 0.0)
                    )
                    fee = exit_price * current_trade["amount"] * (self.fee_pct / 100)

                    if current_trade["direction"] == "long":
                        pnl = (exit_price - current_trade["entry_price"]) * current_trade["amount"]
                    else:
                        pnl = (current_trade["entry_price"] - exit_price) * current_trade["amount"]
                    pnl -= fee
                    pnl += current_trade.get("partial_pnl", 0.0)
                    # Funding rate cost
                    hours_held = (exit_bar_time - current_trade["entry_time"]).total_seconds() / 3600
                    funding_periods = hours_held / 8.0
                    total_amount_for_funding = current_trade.get("original_amount", current_trade["amount"])
                    funding_cost = current_trade["entry_price"] * total_amount_for_funding * (self.funding_rate_8h / 100) * funding_periods
                    pnl -= funding_cost
                    print(f"BT_DBG: FUNDING_COST ${funding_cost:.4f} ({hours_held:.1f}h held)")
                    fee += current_trade.get("partial_fee", 0.0)
                    total_amount = current_trade.get("original_amount", current_trade["amount"] * 2 if current_trade.get("partial_realized") else current_trade["amount"])
                    pnl_pct = (pnl / (current_trade["entry_price"] * total_amount)) * 100
                    self._finalize_excursion_metrics(current_trade, exit_price)
                    trade = BacktestTrade(
                        entry_time=current_trade["entry_time"],
                        exit_time=exit_bar_time,
                        direction=current_trade["direction"],
                        entry_price=current_trade["entry_price"],
                        stop_loss=current_trade["initial_stop_loss"],
                        take_profit=current_trade["take_profit"],
                        exit_price=round(exit_price, 8),
                        exit_reason=exit_reason,
                        pnl=round(pnl, 4),
                        pnl_pct=round(pnl_pct, 2),
                        risk_reward=current_trade.get("rr", 0),
                        confidence=current_trade.get("confidence", 0),
                        fees=round(fee, 4),
                        bars_held=bars_in_trade,
                        mae_pct=current_trade.get("mae_pct", 0.0),
                        mfe_pct=current_trade.get("mfe_pct", 0.0),
                        mae_r=current_trade.get("mae_r", 0.0),
                        mfe_r=current_trade.get("mfe_r", 0.0),
                        mfe_capture_pct=current_trade.get("mfe_capture_pct", 0.0),
                        concept=current_trade.get("concept", ""),
                        regime=current_trade.get("regime", ""),
                        tp1_taken=bool(current_trade.get("tp1_taken")),
                        be_moved=bool(current_trade.get("be_moved")),
                        trail_updates=current_trade.get("trail_updates", 0),
                        funding_cost=round(funding_cost, 4),
                        score_breakdown=current_trade.get("score_breakdown", {}),
                        confirm_bars_waited=current_trade.get("confirm_bars_waited", 0),
                        original_entry_price=current_trade.get("original_entry_price", 0.0),
                        zone_timeframe=current_trade.get("zone_timeframe", ""),
                        scan_hierarchy=current_trade.get("scan_hierarchy", ""),
                        sl_pct=current_trade.get("sl_pct", 0.0),
                    )
                    trades.append(trade)
                    self._log_trade_outcome(trade, strategy_name=current_trade.get("strategy_name", result_name), pair=pair)
                    # Enhanced exit debug with trade lifecycle
                    init_sl = current_trade.get("initial_stop_loss", 0)
                    final_sl = float(current_trade.get("stop_loss", init_sl))
                    entry_p = current_trade["entry_price"]
                    risk_abs = abs(entry_p - init_sl)
                    sl_moved_r = abs(final_sl - init_sl) / risk_abs if risk_abs > 0 else 0
                    partial_pnl_val = current_trade.get("partial_pnl", 0.0)
                    remaining_pnl = pnl - partial_pnl_val
                    tp1_flag = "Y" if current_trade.get("tp1_taken") else "N"
                    be_flag = "Y" if current_trade.get("be_moved") else "N"
                    trail_n = current_trade.get("trail_updates", 0)
                    mfe_r = current_trade.get("mfe_r", 0)
                    mae_r = current_trade.get("mae_r", 0)
                    mfe_cap = current_trade.get("mfe_capture_pct", 0)
                    # MFE waste: how much R was left on the table
                    realized_r = (pnl / (risk_abs * total_amount)) if (risk_abs > 0 and total_amount > 0) else 0
                    mfe_waste = mfe_r - realized_r if mfe_r > realized_r else 0

                    print(f"  <<< EXIT #{len(trades)} @ {exit_bar_time} | {exit_reason} "
                          f"| exit={exit_price:.2f} PnL={pnl:+.2f} ({pnl_pct:+.2f}%) "
                          f"| bars={bars_in_trade}")
                    print(f"      SL: {init_sl:.2f} → {final_sl:.2f} (moved {sl_moved_r:.1f}R) "
                          f"| TP1={tp1_flag} BE={be_flag} trail_updates={trail_n}")
                    print(f"      MFE={mfe_r:.2f}R MAE={mae_r:.2f}R capture={mfe_cap:.0f}% waste={mfe_waste:.2f}R "
                          f"| partial_pnl={partial_pnl_val:+.2f} remaining={remaining_pnl:+.2f}")
                    # Score breakdown for data collection
                    bd = current_trade.get("score_breakdown", {})
                    if bd:
                        bd_str = " | ".join(f"{k}={v}" for k, v in bd.items() if k != "base")
                        print(f"      BREAKDOWN: base={bd.get('base', '?')} | {bd_str}")

                    balance += pnl
                    equity_curve.append(balance)
                    peak_balance = max(peak_balance, balance)
                    day_key = exit_bar_time.strftime("%Y-%m-%d")
                    realized_daily_pnl[day_key] = realized_daily_pnl.get(day_key, 0.0) + pnl
                    # Record SL time for 4h cooldown
                    if exit_reason == "stop_loss":
                        last_sl_time = exit_bar_time
                        print(f"BT_DBG: COOLDOWN_START 4h from {exit_bar_time}")
                    current_trade = None
                    bars_in_trade = 0

            # Entry logic (1 position at a time in MVP)
            if current_trade is not None and cfg.one_position_only:
                continue

            # ── Confirmation candle check (runs every bar, before signal generation) ──
            if pending_confirmation is not None and cfg.confirm_bars > 0:
                pc = pending_confirmation
                pc["bars_waited"] = pc.get("bars_waited", 0) + 1
                pc_bars = pc["bars_waited"]
                sl_val = pc["stop_loss"]
                pc_dir = pc["direction"]

                # 1. SL check: did price hit original SL before confirmation?
                sl_hit_before = False
                if pc_dir == "long" and float(bar["low"]) <= sl_val:
                    sl_hit_before = True
                elif pc_dir == "short" and float(bar["high"]) >= sl_val:
                    sl_hit_before = True
                if sl_hit_before:
                    print(f"BT_DBG: CONFIRM_SL_BEFORE {pc_dir} SL={sl_val:.2f} hit on bar {pc_bars}")
                    confirm_sl_before += 1
                    pending_confirmation = None
                    continue

                # 2. Directional close check (doji = not confirmed)
                bar_open_c = float(bar["open"])
                bar_close_c = float(bar["close"])
                confirmed = False
                if pc_dir == "long" and bar_close_c > bar_open_c:
                    confirmed = True
                elif pc_dir == "short" and bar_close_c < bar_open_c:
                    confirmed = True

                if confirmed:
                    # Entry at confirmation bar's close
                    confirm_entry = bar_close_c
                    orig_entry = pc["original_entry"]
                    slip_from_orig = abs(confirm_entry - orig_entry) / orig_entry * 100

                    # Max distance filter: skip if > 1.5% from original entry
                    if slip_from_orig > 1.5:
                        print(f"BT_DBG: CONFIRM_TOO_FAR {pc_dir} orig={orig_entry:.2f} "
                              f"confirm={confirm_entry:.2f} ({slip_from_orig:.2f}%)")
                        confirm_skipped += 1
                        pending_confirmation = None
                        continue

                    # Validate SL is on correct side
                    if pc_dir == "long" and sl_val >= confirm_entry:
                        confirm_skipped += 1
                        pending_confirmation = None
                        continue
                    if pc_dir == "short" and sl_val <= confirm_entry:
                        confirm_skipped += 1
                        pending_confirmation = None
                        continue

                    # Validate minimum risk (at least 0.1% of entry)
                    fill_risk = abs(confirm_entry - sl_val)
                    min_fill_risk = confirm_entry * 0.001
                    if fill_risk < min_fill_risk:
                        confirm_skipped += 1
                        pending_confirmation = None
                        continue

                    # Recalculate TPs from new entry with R-based caps
                    risk = abs(confirm_entry - sl_val)
                    tp1_cap_r = config.get("tp1_cap_r", 0.8)
                    tp2_cap_r = config.get("tp2_cap_r", 2.5)
                    if pc_dir == "long":
                        new_tp1 = round(confirm_entry + risk * tp1_cap_r, 8)
                        new_tp2 = round(confirm_entry + risk * tp2_cap_r, 8)
                    else:
                        new_tp1 = round(confirm_entry - risk * tp1_cap_r, 8)
                        new_tp2 = round(confirm_entry - risk * tp2_cap_r, 8)

                    # Apply slippage
                    entry_price = self._apply_spread_and_slippage(
                        confirm_entry, pc_dir, closing=False,
                        atr=abs(float(bar["high"]) - float(bar["low"])),
                        spread_bps=cfg.spread_bps,
                    ) if hasattr(self, '_apply_spread_and_slippage') else self._apply_slippage(
                        confirm_entry, pc_dir, closing=False,
                        atr=abs(float(bar["high"]) - float(bar["low"])),
                    )

                    sig = pc["signal"]
                    fill_time = bar_time

                    # Override signal TPs
                    sig_tp_list = [new_tp1, new_tp2]
                    rr = calculate_rr(entry_price, sl_val, new_tp2)

                    amount = self._calc_position_size(balance, entry_price, sl_val)
                    if amount <= 0:
                        confirm_skipped += 1
                        pending_confirmation = None
                        continue

                    fee = entry_price * amount * (self.fee_pct / 100)
                    balance -= fee
                    equity_curve.append(balance)

                    risk_abs = abs(entry_price - sl_val)
                    sl_pct = (risk_abs / entry_price * 100) if entry_price > 0 else 0
                    concept = (sig.metadata or {}).get("concept", "?")
                    print(f"  >>> CONFIRMED TRADE #{len(trades)+1} @ {fill_time} | {pc_dir} "
                          f"| entry={entry_price:.2f} (orig={orig_entry:.2f}, waited {pc_bars} bars) "
                          f"SL={sl_val:.2f} (SL%={sl_pct:.2f}%) "
                          f"TP1={new_tp1:.2f} TP2={new_tp2:.2f} "
                          f"| risk=${risk_abs:.0f} RR={rr:.1f} "
                          f"| score={sig.confidence_score} "
                          f"| {sig.trigger_reason}")
                    breakdown = sig.confidence_breakdown or {}
                    if breakdown:
                        bd_str = " | ".join(f"{k}={v}" for k, v in breakdown.items())
                        print(f"  >>> SCORE: {bd_str}")
                    confirm_type = (sig.metadata or {}).get("confirmation", "?")
                    print(f"  >>> META: concept={concept} confirm={confirm_type}")

                    # Determine regime
                    regime = "unknown"
                    htf_data = None
                    try:
                        windowed_c = self._build_windowed_df_dict(
                            df_dict=df_dict, bar_time=bar_time,
                            min_bars_per_tf=cfg.min_bars_per_tf,
                            max_bars_per_tf=cfg.max_bars_per_tf,
                        )
                        if windowed_c:
                            htf_data = windowed_c.get(htf_key)
                    except Exception:
                        pass
                    if htf_data is not None and "trend" in htf_data.columns:
                        last_trend = int(htf_data["trend"].iloc[-1])
                        regime = "bull" if last_trend == 1 else ("bear" if last_trend == -1 else "range")

                    current_trade = {
                        "direction": pc_dir,
                        "entry_price": round(entry_price, 8),
                        "stop_loss": sl_val,
                        "initial_stop_loss": sl_val,
                        "take_profit": [float(tp) for tp in sig_tp_list],
                        "amount": amount,
                        "original_amount": amount,
                        "entry_time": fill_time,
                        "rr": round(rr, 2),
                        "confidence": int(sig.confidence_score),
                        "breakeven_moved": False,
                        "strategy_name": sig.strategy_name,
                        "max_favorable_abs": 0.0,
                        "max_adverse_abs": 0.0,
                        "trail_updates": 0,
                        "concept": concept,
                        "atr": abs(float(bar["high"]) - float(bar["low"])),
                        "regime": regime,
                        "score_breakdown": breakdown,
                        "confirm_bars_waited": pc_bars,
                        "original_entry_price": orig_entry,
                    }

                    # Mark zone as used for dedup
                    sig_meta = sig.metadata or {}
                    zt = sig_meta.get("zone_top")
                    zb = sig_meta.get("zone_bottom")
                    if zt and zb and cfg.zone_dedup_hours > 0:
                        sig_concept_c = sig_meta.get("concept", sig.strategy_name or "")
                        zone_fp_c = f"{sig_concept_c}|{pc_dir}|{float(zt):.6g}|{float(zb):.6g}"
                        used_zones[zone_fp_c] = bar_time
                    bars_in_trade = 0
                    confirm_accepted += 1
                    pending_confirmation = None
                    continue
                else:
                    # Not confirmed yet — check timeout
                    if pc_bars >= cfg.confirm_bars:
                        print(f"BT_DBG: CONFIRM_TIMEOUT {pc_dir} no confirm in {cfg.confirm_bars} bars")
                        confirm_skipped += 1
                        pending_confirmation = None
                    continue  # block new signal generation while waiting

            # Post-SL cooldown — skip signal generation
            if last_sl_time is not None and cfg.cooldown_hours > 0:
                from datetime import timedelta
                cooldown_end = last_sl_time + timedelta(hours=cfg.cooldown_hours)
                if bar_time < cooldown_end:
                    continue
                else:
                    print(f"BT_DBG: COOLDOWN_END at {bar_time}")
                    last_sl_time = None

            # Skip signal generation on non-check bars for speed
            if (i - cfg.window_size) % cfg.signal_check_every_n != 0:
                continue

            if i + cfg.entry_latency_bars >= total_bars:
                break

            windowed = self._build_windowed_df_dict(
                df_dict=df_dict,
                bar_time=bar_time,
                min_bars_per_tf=cfg.min_bars_per_tf,
                max_bars_per_tf=cfg.max_bars_per_tf,
            )
            if windowed is None:
                continue

            drawdown_pct = ((peak_balance - balance) / peak_balance * 100) if peak_balance > 0 else 0.0
            day_key = bar_time.strftime("%Y-%m-%d")
            daily_pnl = realized_daily_pnl.get(day_key, 0.0)
            daily_pnl_pct = (daily_pnl / self.initial_balance * 100) if self.initial_balance > 0 else 0.0
            account_state = {
                "balance": balance,
                "open_trades": 1 if current_trade else 0,
                "daily_pnl_pct": daily_pnl_pct,
                "drawdown_pct": drawdown_pct,
            }

            local_config = dict(config)
            local_config["current_pair"] = pair

            try:
                signal = await self.signal_generator(
                    df_dict=windowed,
                    strategy=None,
                    config=local_config,
                    risk_config=risk_config,
                    account_state=account_state,
                    force_entry=False,
                    ai_config=ai_config,
                )
            except Exception as e:
                logger.debug("System signal generation error at %s: %s", bar_time, e)
                continue

            if signal is None:
                continue

            # ── Detailed signal log for live comparison ──
            _sig_meta = signal.metadata or {}
            _sig_concept = _sig_meta.get("concept", signal.strategy_name or "?")
            _sig_ztf = _sig_meta.get("zone_tf", "?")
            _sig_bd = _sig_meta.get("score_breakdown", {})
            print(f"BT_SIGNAL: {pair} {signal.direction} {_sig_concept} score={signal.confidence_score} "
                  f"rr={signal.risk_reward:.2f} entry={signal.entry_price:.6f} sl={signal.stop_loss:.6f} "
                  f"zone_tf={_sig_ztf} confirm={_sig_bd.get('confirm','?')}")

            # ── Min stop distance filter — aligned with live (0.15% crypto) ──
            stop_dist_pct = abs(signal.entry_price - signal.stop_loss) / signal.entry_price * 100 if signal.entry_price > 0 else 0
            min_stop_pct = 0.15  # crypto default (live: scanner/market_scanner.py)
            if stop_dist_pct < min_stop_pct:
                print(f"BT_FILTER: {pair} {_sig_concept} REJECTED — min_stop_dist {stop_dist_pct:.3f}% < {min_stop_pct}%")
                continue

            # ── Pair signal cooldown — aligned with live SIGNAL_PAIR_COOLDOWN ──
            if last_signal_time is not None and cfg.pair_cooldown_s > 0:
                elapsed = (bar_time - last_signal_time).total_seconds()
                if elapsed < cfg.pair_cooldown_s:
                    print(f"BT_FILTER: {pair} {_sig_concept} REJECTED — pair_cooldown ({elapsed:.0f}s < {cfg.pair_cooldown_s}s)")
                    continue

            # ── Duplicate memory — aligned with live DUPLICATE_MEMORY_HOURS ──
            # Same pair + same direction within window + SL not shifted > 3x risk → skip
            if last_signal_levels is not None and cfg.duplicate_memory_hours > 0:
                age_h = (bar_time - last_signal_levels["time"]).total_seconds() / 3600
                if age_h < cfg.duplicate_memory_hours:
                    if last_signal_levels.get("direction") == signal.direction:
                        old_risk = abs(last_signal_levels["entry"] - last_signal_levels["sl"])
                        sl_shift = abs(float(signal.stop_loss) - last_signal_levels["sl"])
                        if old_risk == 0 or sl_shift < old_risk * 3:
                            print(f"BT_DBG: DUPLICATE_MEM {pair} {signal.direction} skipped "
                                  f"(same dir as {age_h:.1f}h ago, SL shift={sl_shift:.4f} < 3x risk={old_risk*3:.4f})")
                            continue

            # ── Zone fingerprint dedup — aligned with live ──
            sig_meta = signal.metadata or {}
            zt = sig_meta.get("zone_top")
            zb = sig_meta.get("zone_bottom")
            sig_concept = sig_meta.get("concept", signal.strategy_name or "")
            if zt and zb and cfg.zone_dedup_hours > 0:
                zone_fp = f"{sig_concept}|{signal.direction}|{float(zt):.6g}|{float(zb):.6g}"
                if zone_fp in used_zones:
                    zone_age_h = (bar_time - used_zones[zone_fp]).total_seconds() / 3600
                    if zone_age_h < cfg.zone_dedup_hours:
                        print(f"BT_DBG: ZONE_DEDUP {pair} {sig_concept} skipped (same zone {zone_age_h:.1f}h ago)")
                        continue
                    else:
                        del used_zones[zone_fp]

            # Record signal for cooldown + duplicate memory tracking
            last_signal_time = bar_time
            last_signal_levels = {
                "direction": signal.direction,
                "entry": float(signal.entry_price),
                "sl": float(signal.stop_loss),
                "time": bar_time,
            }

            # ── Confirmation candle: stash signal and wait ──
            if cfg.confirm_bars > 0:
                pending_confirmation = {
                    "signal": signal,
                    "direction": signal.direction,
                    "stop_loss": float(signal.stop_loss),
                    "signal_bar_idx": i,
                    "signal_bar_time": bar_time,
                    "bars_waited": 0,
                    "original_entry": float(signal.entry_price),
                }
                print(f"BT_DBG: CONFIRM_PENDING {signal.direction} entry={signal.entry_price:.2f} "
                      f"SL={signal.stop_loss:.2f} waiting up to {cfg.confirm_bars} bars")
                continue  # don't enter yet, wait for confirmation

            # ── Fill window: check next N bars for limit entry fill ──
            first_fill_idx = i + cfg.entry_latency_bars
            if first_fill_idx >= total_bars:
                break

            signal_entry = float(signal.entry_price)
            meta = signal.metadata or {}

            # Market-entry concepts (e.g. liq_sweep): fill at next bar's open
            if meta.get("market_entry", False):
                if exit_df is not None:
                    # Use first 1m bar AFTER the signal bar closes (not within it).
                    # bar_time is the signal bar's open timestamp; the bar closes at
                    # the next LTF bar's timestamp.  Fill from that point onward.
                    next_bar_time = ltf_df.index[first_fill_idx]
                    sub_mask = exit_df.index >= next_bar_time
                    sub_after = exit_df.loc[sub_mask]
                    if len(sub_after) == 0:
                        break
                    fill_time = sub_after.index[0]
                    entry_price = float(sub_after.iloc[0]["open"])
                else:
                    fill_bar = ltf_df.iloc[first_fill_idx]
                    fill_time = ltf_df.index[first_fill_idx]
                    entry_price = float(fill_bar["open"])
                print(f"BT_DBG: MARKET_FILL {signal.direction} open={entry_price:.2f} (signal={signal_entry:.2f})")

                # Max slippage control: reject if fill deviates > 0.75% from signal
                slippage_pct = abs(entry_price - signal_entry) / signal_entry * 100
                if slippage_pct > 0.75:
                    print(f"BT_DBG: MARKET_FILL_REJECT slippage={slippage_pct:.2f}% > 0.75% "
                          f"(signal={signal_entry:.2f} fill={entry_price:.2f})")
                    continue

                # Validate SL is on correct side after market fill slippage
                sl_val = float(signal.stop_loss)
                if signal.direction == "long" and sl_val >= entry_price:
                    print(f"BT_DBG: MARKET_FILL_REJECT SL={sl_val:.2f} >= entry={entry_price:.2f} for long")
                    continue
                if signal.direction == "short" and sl_val <= entry_price:
                    print(f"BT_DBG: MARKET_FILL_REJECT SL={sl_val:.2f} <= entry={entry_price:.2f} for short")
                    continue

                # Validate minimum risk after slippage (at least 0.1% of entry)
                fill_risk = abs(entry_price - sl_val)
                min_fill_risk = entry_price * 0.001  # 0.1%
                if fill_risk < min_fill_risk:
                    print(f"BT_DBG: MARKET_FILL_REJECT risk={fill_risk:.2f} < min {min_fill_risk:.2f}")
                    continue
            else:
                # Limit order: scan fill window for price reaching limit order level
                # The limit order sits at signal.entry_price (set by PA engine).
                # For longs: buy limit at entry → fill when bar_low <= entry
                # For shorts: sell limit at entry → fill when bar_high >= entry
                limit_price = signal_entry
                filled = False
                fill_time = None

                if exit_df is not None:
                    # Use sub-bar (1m/5m) data for precise fill detection
                    # Start from next LTF bar (signal bar must close first)
                    next_bar_time_lim = ltf_df.index[first_fill_idx]
                    fill_window_end = ltf_df.index[min(first_fill_idx + cfg.fill_window_bars - 1, total_bars - 1)]
                    sub_mask = (exit_df.index >= next_bar_time_lim) & (exit_df.index <= fill_window_end)
                    fill_candidates = exit_df.loc[sub_mask]
                    for fc_i in range(len(fill_candidates)):
                        fc = fill_candidates.iloc[fc_i]
                        fc_h = float(fc["high"])
                        fc_l = float(fc["low"])
                        if signal.direction == "long" and fc_l <= limit_price:
                            filled = True
                            fill_time = fill_candidates.index[fc_i]
                            break
                        if signal.direction == "short" and fc_h >= limit_price:
                            filled = True
                            fill_time = fill_candidates.index[fc_i]
                            break
                else:
                    # Original LTF fill check
                    last_fill_idx = min(first_fill_idx + cfg.fill_window_bars, total_bars)
                    for fi in range(first_fill_idx, last_fill_idx):
                        fb = ltf_df.iloc[fi]
                        fb_h = float(fb["high"])
                        fb_l = float(fb["low"])
                        if signal.direction == "long" and fb_l <= limit_price:
                            filled = True
                            fill_time = ltf_df.index[fi]
                            break
                        if signal.direction == "short" and fb_h >= limit_price:
                            filled = True
                            fill_time = ltf_df.index[fi]
                            break

                if not filled:
                    zone_top = meta.get("zone_top", signal_entry)
                    zone_bottom = meta.get("zone_bottom", signal_entry)
                    print(f"BT_DBG: FILL_MISS {signal.direction} entry={signal_entry:.2f} zone=[{zone_bottom:.2f}-{zone_top:.2f}]")
                    continue

                # Fill at limit order price (= signal.entry_price from PA engine)
                entry_price = limit_price
                print(f"BT_DBG: FILL_OK {signal.direction} entry={entry_price:.2f} sl={signal.stop_loss:.2f} tp={signal.take_profit}")

            # ── Re-analysis: simulate live LimitWatcher at fill time ──
            # Mirrors live _limitwatcher_reanalyze exactly:
            # 1. Fresh data up to fill_time
            # 2. run_core_analysis on each TF
            # 3. PA Engine scan WITHOUT btc_df (live doesn't pass BTC)
            # 4. Check if any valid match in same direction exists
            if cfg.reanalysis_enabled and not meta.get("market_entry", False):
                ra_windowed = self._build_windowed_df_dict(
                    df_dict=df_dict,
                    bar_time=fill_time,
                    min_bars_per_tf=cfg.min_bars_per_tf,
                    max_bars_per_tf=cfg.max_bars_per_tf,
                )
                if ra_windowed:
                    from core.pa_engine import PAEngine as _RAPAEngine
                    from core.signal_engine import run_core_analysis as _ra_rca
                    for _ra_tf, _ra_df in ra_windowed.items():
                        if _ra_df is not None and len(_ra_df) > 0:
                            _ra_rca(_ra_df)
                    # No BTC data — live _limitwatcher_reanalyze doesn't pass btc_df
                    # Reanalysis mode: skip confirmation check (live doesn't re-check)
                    _ra_config = dict(local_config)
                    _ra_config["_reanalysis_mode"] = True
                    _ra_engine = _RAPAEngine(_ra_config, risk_config or {})
                    _ra_result = _ra_engine.scan(
                        ra_windowed, pair,
                        local_config.get("market_type", "crypto"),
                    )
                    # Live check: any valid match in same direction?
                    if _ra_result.best_match and _ra_result.best_match.direction == signal.direction:
                        reanalysis_pass_count += 1
                    else:
                        reanalysis_fail_count += 1
                        print(f"BT_REANALYSIS: FAIL {signal.direction} at {fill_time} "
                              f"(original score={signal.confidence_score})")
                        continue  # Skip entry — conditions no longer valid

            amount = self._calc_position_size(balance, entry_price, signal.stop_loss)
            if amount <= 0:
                continue

            fee = entry_price * amount * (self.fee_pct / 100)
            balance -= fee
            equity_curve.append(balance)

            tp_list = signal.take_profit[:] if isinstance(signal.take_profit, list) else [signal.take_profit]
            rr = calculate_rr(entry_price, signal.stop_loss, tp_list[-1]) if tp_list else 0.0

            # Debug: show trade details
            risk_abs = abs(entry_price - signal.stop_loss)
            sl_pct = (risk_abs / entry_price * 100) if entry_price > 0 else 0
            print(f"  >>> TRADE #{len(trades)+1} @ {fill_time} | {signal.direction} "
                  f"| entry={entry_price:.2f} SL={signal.stop_loss:.2f} (SL%={sl_pct:.2f}%) "
                  f"TP1={tp_list[0]:.2f} TP2={tp_list[-1]:.2f} "
                  f"| risk=${risk_abs:.0f} RR={rr:.1f} "
                  f"| score={signal.confidence_score} "
                  f"| {signal.trigger_reason}")
            # Detailed score breakdown for debugging
            breakdown = signal.confidence_breakdown or {}
            if breakdown:
                bd_str = " | ".join(f"{k}={v}" for k, v in breakdown.items())
                print(f"  >>> SCORE: {bd_str}")
            # Confirmation type
            confirm = (signal.metadata or {}).get("confirmation", "?")
            concept = (signal.metadata or {}).get("concept", "?")
            print(f"  >>> META: concept={concept} confirm={confirm}")

            # Determine regime from HTF trend
            regime = "unknown"
            htf_data = windowed.get(htf_key)
            if htf_data is not None and "trend" in htf_data.columns:
                last_trend = int(htf_data["trend"].iloc[-1])
                regime = "bull" if last_trend == 1 else ("bear" if last_trend == -1 else "range")

            current_trade = {
                "direction": signal.direction,
                "entry_price": round(entry_price, 8),
                "stop_loss": float(signal.stop_loss),
                "initial_stop_loss": float(signal.stop_loss),
                "take_profit": [float(tp) for tp in tp_list],
                "amount": amount,
                "original_amount": amount,
                "entry_time": fill_time,
                "rr": round(rr, 2),
                "confidence": int(signal.confidence_score),
                "breakeven_moved": False,
                "strategy_name": signal.strategy_name,
                "max_favorable_abs": 0.0,
                "max_adverse_abs": 0.0,
                "trail_updates": 0,
                "concept": concept,
                "atr": float(ltf_df.iloc[i]["high"]) - float(ltf_df.iloc[i]["low"]),
                "regime": regime,
                "score_breakdown": breakdown,
                "confirm_bars_waited": 0,
                "original_entry_price": 0.0,
                "zone_timeframe": (signal.metadata or {}).get("zone_timeframe", ""),
                "scan_hierarchy": signal.timeframe or "",
                "sl_pct": sl_pct,
            }

            # Mark zone as used for dedup (aligned with live)
            if zt and zb and cfg.zone_dedup_hours > 0:
                zone_fp = f"{sig_concept}|{signal.direction}|{float(zt):.6g}|{float(zb):.6g}"
                used_zones[zone_fp] = bar_time
            bars_in_trade = 0

            # Immediate post-fill exit check: scan remaining sub-bars
            # between fill_time and current 15m bar close.
            if exit_df is not None and fill_time < bar_time:
                post_fill = exit_df.loc[(exit_df.index > fill_time) & (exit_df.index <= bar_time)]
                for pf_i in range(len(post_fill)):
                    pf_bar = post_fill.iloc[pf_i]
                    self._update_excursions(current_trade, pf_bar)
                    self._realize_partial_close(current_trade, spread_bps=cfg.spread_bps)
                    ex_p, ex_r = self._check_exit(current_trade, pf_bar, 1, cfg.max_holding_candles)
                    if ex_p > 0:
                        self._realize_partial_close(current_trade, spread_bps=cfg.spread_bps)
                        ex_p = self._apply_spread_and_slippage(ex_p, current_trade["direction"], closing=True, spread_bps=cfg.spread_bps, atr=current_trade.get("atr", 0.0))
                        fee2 = ex_p * current_trade["amount"] * (self.fee_pct / 100)
                        if current_trade["direction"] == "long":
                            pnl2 = (ex_p - current_trade["entry_price"]) * current_trade["amount"]
                        else:
                            pnl2 = (current_trade["entry_price"] - ex_p) * current_trade["amount"]
                        pnl2 -= fee2
                        pnl2 += current_trade.get("partial_pnl", 0.0)
                        # Funding rate cost (fast exit — usually minimal)
                        fast_hours = (post_fill.index[pf_i] - current_trade["entry_time"]).total_seconds() / 3600
                        fast_funding = current_trade["entry_price"] * current_trade.get("original_amount", current_trade["amount"]) * (self.funding_rate_8h / 100) * (fast_hours / 8.0)
                        pnl2 -= fast_funding
                        fee2 += current_trade.get("partial_fee", 0.0)
                        ta2 = current_trade.get("original_amount", current_trade["amount"] * 2 if current_trade.get("partial_realized") else current_trade["amount"])
                        self._finalize_excursion_metrics(current_trade, ex_p)
                        trade = BacktestTrade(
                            entry_time=current_trade["entry_time"],
                            exit_time=post_fill.index[pf_i],
                            direction=current_trade["direction"],
                            entry_price=current_trade["entry_price"],
                            stop_loss=current_trade["initial_stop_loss"],
                            take_profit=current_trade["take_profit"],
                            exit_price=round(ex_p, 8),
                            exit_reason=ex_r,
                            pnl=round(pnl2, 4),
                            pnl_pct=round((pnl2 / (current_trade["entry_price"] * ta2)) * 100, 2),
                            risk_reward=current_trade.get("rr", 0),
                            confidence=current_trade.get("confidence", 0),
                            fees=round(fee2, 4),
                            bars_held=0,
                            mae_pct=current_trade.get("mae_pct", 0.0),
                            mfe_pct=current_trade.get("mfe_pct", 0.0),
                            mae_r=current_trade.get("mae_r", 0.0),
                            mfe_r=current_trade.get("mfe_r", 0.0),
                            mfe_capture_pct=current_trade.get("mfe_capture_pct", 0.0),
                            concept=current_trade.get("concept", ""),
                            regime=current_trade.get("regime", ""),
                            tp1_taken=bool(current_trade.get("tp1_taken")),
                            be_moved=bool(current_trade.get("be_moved")),
                            trail_updates=current_trade.get("trail_updates", 0),
                            funding_cost=round(fast_funding, 4),
                            score_breakdown=current_trade.get("score_breakdown", {}),
                            confirm_bars_waited=current_trade.get("confirm_bars_waited", 0),
                            original_entry_price=current_trade.get("original_entry_price", 0.0),
                            sl_pct=current_trade.get("sl_pct", 0.0),
                        )
                        trades.append(trade)
                        self._log_trade_outcome(trade, strategy_name=current_trade.get("strategy_name", result_name), pair=pair)
                        balance += pnl2
                        equity_curve.append(balance)
                        peak_balance = max(peak_balance, balance)
                        current_trade = None
                        bars_in_trade = 0
                        print(f"BT_DBG: FAST_EXIT {ex_r} within fill bar")
                        break

        # EOD close
        if current_trade is not None:
            self._realize_partial_close(current_trade, spread_bps=cfg.spread_bps)
            last_bar = ltf_df.iloc[-1]
            exit_price = self._apply_spread_and_slippage(
                float(last_bar["close"]), current_trade["direction"], closing=True, spread_bps=cfg.spread_bps, atr=current_trade.get("atr", 0.0)
            )
            if current_trade["direction"] == "long":
                pnl = (exit_price - current_trade["entry_price"]) * current_trade["amount"]
            else:
                pnl = (current_trade["entry_price"] - exit_price) * current_trade["amount"]
            pnl += current_trade.get("partial_pnl", 0.0)
            # Funding rate cost
            eod_hours = (ltf_df.index[-1] - current_trade["entry_time"]).total_seconds() / 3600
            eod_funding = current_trade["entry_price"] * current_trade.get("original_amount", current_trade["amount"]) * (self.funding_rate_8h / 100) * (eod_hours / 8.0)
            pnl -= eod_funding
            self._finalize_excursion_metrics(current_trade, exit_price)
            total_amount = current_trade.get("original_amount", current_trade["amount"] * 2 if current_trade.get("partial_realized") else current_trade["amount"])
            trade = BacktestTrade(
                entry_time=current_trade["entry_time"],
                exit_time=ltf_df.index[-1],
                direction=current_trade["direction"],
                entry_price=current_trade["entry_price"],
                stop_loss=current_trade["initial_stop_loss"],
                take_profit=current_trade["take_profit"],
                exit_price=round(exit_price, 8),
                exit_reason="end_of_data",
                pnl=round(pnl, 4),
                pnl_pct=round((pnl / (current_trade["entry_price"] * total_amount)) * 100, 2),
                risk_reward=current_trade.get("rr", 0),
                confidence=current_trade.get("confidence", 0),
                bars_held=bars_in_trade,
                mae_pct=current_trade.get("mae_pct", 0.0),
                mfe_pct=current_trade.get("mfe_pct", 0.0),
                mae_r=current_trade.get("mae_r", 0.0),
                mfe_r=current_trade.get("mfe_r", 0.0),
                mfe_capture_pct=current_trade.get("mfe_capture_pct", 0.0),
                concept=current_trade.get("concept", ""),
                regime=current_trade.get("regime", ""),
                tp1_taken=bool(current_trade.get("tp1_taken")),
                be_moved=bool(current_trade.get("be_moved")),
                trail_updates=current_trade.get("trail_updates", 0),
                funding_cost=round(eod_funding, 4),
                score_breakdown=current_trade.get("score_breakdown", {}),
                confirm_bars_waited=current_trade.get("confirm_bars_waited", 0),
                original_entry_price=current_trade.get("original_entry_price", 0.0),
                sl_pct=current_trade.get("sl_pct", 0.0),
            )
            trades.append(trade)
            self._log_trade_outcome(trade, strategy_name=current_trade.get("strategy_name", result_name), pair=pair)
            balance += pnl
            equity_curve.append(balance)

        _sys.stderr.write(f"\r  {pair} [DONE] 100% -- {len(trades)} trades, balance: {balance:.0f}          \n")
        _sys.stderr.flush()

        # Confirmation candle summary
        if cfg.confirm_bars > 0:
            total_signals = confirm_accepted + confirm_skipped + confirm_sl_before
            print(f"\n  CONFIRMATION STATS: {cfg.confirm_bars}-bar window")
            print(f"    Signals: {total_signals} | Confirmed: {confirm_accepted} "
                  f"| Skipped: {confirm_skipped} | SL-before: {confirm_sl_before}")
            if total_signals > 0:
                print(f"    Confirm rate: {confirm_accepted/total_signals*100:.1f}%")

        # Re-analysis summary
        if cfg.reanalysis_enabled:
            ra_total = reanalysis_pass_count + reanalysis_fail_count
            print(f"\n  REANALYSIS STATS (LimitWatcher simulation):")
            print(f"    Total: {ra_total} | Pass: {reanalysis_pass_count} | Fail: {reanalysis_fail_count}")
            if ra_total > 0:
                print(f"    Pass rate: {reanalysis_pass_count/ra_total*100:.1f}% | "
                      f"Filtered out: {reanalysis_fail_count} trades")

        strategy_stub = SimpleNamespace(name=result_name)
        return self._build_result(strategy_stub, pair, ltf_key, ltf_df, trades, equity_curve, balance)

    def run(
        self,
        df_dict: dict[str, pd.DataFrame],
        config: dict,
        risk_config: dict | None = None,
        ai_config: dict | None = None,
        pair: str = "BTC/USDT",
        result_name: str = "SystemReplay",
        exit_df: pd.DataFrame | None = None,
    ) -> BacktestResult:
        """Sync wrapper for `run_async`."""
        return asyncio.run(
            self.run_async(
                df_dict=df_dict,
                config=config,
                risk_config=risk_config,
                ai_config=ai_config,
                pair=pair,
                result_name=result_name,
                exit_df=exit_df,
            )
        )

    # Per-TF window sizes: LTF needs more context for zone detection,
    # HTFs naturally have fewer bars covering more time.
    TF_MAX_BARS: dict[str, int] = {
        "5m": 900,   # ~3 days
        "15m": 960,  # ~10 days (aligned with live OHLCV_LIMITS)
        "30m": 480,  # ~10 days
        "1h": 336,   # ~14 days
        "4h": 200,   # ~33 days
        "1d": 90,    # ~90 days
    }

    # Canonical TF ordering (smallest â†' largest) for explicit LTF detection
    TF_ORDER: list[str] = ["1m", "3m", "5m", "15m", "30m", "1h", "2h", "4h", "6h", "12h", "1d", "1w"]

    def _build_windowed_df_dict(
        self,
        df_dict: dict[str, pd.DataFrame],
        bar_time: datetime,
        min_bars_per_tf: int,
        max_bars_per_tf: int,
    ) -> dict[str, pd.DataFrame] | None:
        """Create lookahead-safe per-timeframe windows up to `bar_time`.

        Only the LTF strictly requires *min_bars_per_tf*.
        Higher TFs are included if they have at least 20 bars (enough for
        swing detection + ATR), otherwise they are omitted from the dict
        so the PA Engine can still run on the available data.
        """
        out: dict[str, pd.DataFrame] = {}

        # Explicit LTF: smallest TF by canonical ordering (not bar count heuristic)
        ltf_name = min(
            df_dict.keys(),
            key=lambda tf: self.TF_ORDER.index(tf) if tf in self.TF_ORDER else 999,
        )
        htf_min = 20  # minimum bars for higher TFs (swing detection + ATR)

        for tf_name, df in df_dict.items():
            mask = df.index <= bar_time
            n_bars = int(mask.sum())
            if tf_name == ltf_name:
                if n_bars < min_bars_per_tf:
                    return None
            else:
                if n_bars < htf_min:
                    continue  # skip this TF, not enough data yet
            # Use per-TF window size, fall back to config default
            tf_max = self.TF_MAX_BARS.get(tf_name, max_bars_per_tf)
            out[tf_name] = df.loc[mask].iloc[-tf_max:].copy()
        return out

    def _apply_spread_and_slippage(self, price: float, direction: str, closing: bool, spread_bps: float, atr: float = 0.0) -> float:
        """Apply spread proxy + slippage to execution price."""
        spread = price * (spread_bps / 10_000)
        half = spread / 2.0
        if direction == "long":
            px = price + half if not closing else price - half
        else:
            px = price - half if not closing else price + half
        return self._apply_slippage(px, direction=direction, closing=closing, atr=atr)


def load_ohlcv_file(path: str) -> pd.DataFrame:
    """Load OHLCV data from CSV or Parquet with flexible column naming."""
    lower = path.lower()
    if lower.endswith(".parquet"):
        df = pd.read_parquet(path)
    else:
        df = pd.read_csv(path)

    cols = {c.lower(): c for c in df.columns}
    if "timestamp" in cols:
        ts_col = cols["timestamp"]
    elif "time" in cols:
        ts_col = cols["time"]
    elif "datetime" in cols:
        ts_col = cols["datetime"]
    else:
        # Assume index is time-like
        ts_col = None

    if ts_col:
        df[ts_col] = pd.to_datetime(df[ts_col], utc=True)
        df = df.set_index(ts_col)
    elif not isinstance(df.index, pd.DatetimeIndex):
        raise ValueError("No timestamp column found (expected timestamp/time/datetime)")

    # Normalize common column aliases
    rename_map = {}
    aliases = {
        "open": ["open", "o"],
        "high": ["high", "h"],
        "low": ["low", "l"],
        "close": ["close", "c"],
        "volume": ["volume", "v", "vol"],
    }
    for target, names in aliases.items():
        for name in names:
            if name in cols:
                rename_map[cols[name]] = target
                break
    df = df.rename(columns=rename_map)
    df = df[["open", "high", "low", "close", "volume"]].copy()
    for c in ["open", "high", "low", "close", "volume"]:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df = df.dropna()
    df = df.sort_index()
    if df.index.tz is None:
        df.index = df.index.tz_localize("UTC")
    else:
        df.index = df.index.tz_convert("UTC")
    validate_ohlcv_df(df)
    return df
