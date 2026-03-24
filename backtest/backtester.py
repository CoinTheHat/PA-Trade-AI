"""
Backtester â€” historical strategy testing engine.

Runs a strategy on historical data, simulates trades with
slippage + fees, tiered TP, and trailing stops.
Also records MAE/MFE metrics and AI decision snapshots when available.
"""

import json
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional

import numpy as np
import pandas as pd

from core.utils import get_logger
from core.signal_engine import run_core_analysis
from core.risk_manager import calculate_rr

logger = get_logger(__name__)


@dataclass
class BacktestTrade:
    """Single trade in backtest."""

    entry_time: datetime
    exit_time: Optional[datetime]
    direction: str
    entry_price: float
    stop_loss: float
    take_profit: list[float]
    exit_price: float = 0.0
    exit_reason: str = ""
    pnl: float = 0.0
    pnl_pct: float = 0.0
    risk_reward: float = 0.0
    confidence: int = 0
    fees: float = 0.0
    bars_held: int = 0
    mae_pct: float = 0.0
    mfe_pct: float = 0.0
    mae_r: float = 0.0
    mfe_r: float = 0.0
    mfe_capture_pct: float = 0.0
    concept: str = ""
    regime: str = ""
    tp1_taken: bool = False
    be_moved: bool = False
    trail_updates: int = 0
    funding_cost: float = 0.0
    bars_after_tp1: int = 0
    score_breakdown: dict = field(default_factory=dict)


@dataclass
class BacktestResult:
    """Complete backtest results."""

    strategy_name: str
    pair: str
    timeframe: str
    start_date: str
    end_date: str
    total_trades: int = 0
    winning_trades: int = 0
    losing_trades: int = 0
    win_rate: float = 0.0
    total_pnl: float = 0.0
    total_pnl_pct: float = 0.0
    max_drawdown_pct: float = 0.0
    profit_factor: float = 0.0
    avg_rr: float = 0.0
    expectancy_per_trade: float = 0.0
    avg_mae_r: float = 0.0
    avg_mfe_r: float = 0.0
    avg_mfe_capture_pct: float = 0.0
    sharpe_ratio: float = 0.0
    initial_balance: float = 0.0
    final_balance: float = 0.0
    trades: list[BacktestTrade] = field(default_factory=list)
    equity_curve: list[float] = field(default_factory=list)


class Backtester:
    """Historical strategy backtester."""

    def __init__(
        self,
        slippage_pct: float = 0.05,
        fee_pct: float = 0.0065,
        initial_balance: float = 10000.0,
        risk_per_trade_pct: float = 1.0,
        leverage: int = 1,
        trail_only: bool = False,
        funding_rate_8h: float = 0.01,
        be_offset_r: float = 0.2,
    ):
        self.slippage_pct = slippage_pct
        self.fee_pct = fee_pct
        self.initial_balance = initial_balance
        self.risk_per_trade_pct = risk_per_trade_pct
        self.leverage = leverage
        self.trail_only = trail_only
        self.funding_rate_8h = funding_rate_8h
        self.be_offset_r = be_offset_r

    def run(
        self,
        strategy,
        df_dict: dict[str, pd.DataFrame],
        config: dict,
        pair: str = "BTC/USDT",
    ) -> BacktestResult:
        """Run backtest on historical data.

        Args:
            strategy: Strategy instance
            df_dict: Multi-TF DataFrames
            config: Configuration dict
            pair: Trading pair name

        Returns:
            BacktestResult with all statistics.
        """
        # Run core analysis on all timeframes
        for tf_name, df in df_dict.items():
            swing_lengths = {"4h": 5, "1h": 3, "15m": 2, "1d": 7, "1w": 10}
            sl = swing_lengths.get(tf_name, 5)
            run_core_analysis(df, sl)

        # Use LTF for bar-by-bar simulation
        ltf_key = config.get("timeframes", {}).get("ltf", "15m")
        ltf_df = df_dict.get(ltf_key)

        if ltf_df is None:
            ltf_df = list(df_dict.values())[-1]

        balance = self.initial_balance
        equity_curve = [balance]
        trades: list[BacktestTrade] = []
        peak_balance = balance

        # Sliding window simulation
        window_size = 200  # Minimum bars needed for analysis
        total_bars = len(ltf_df)

        if total_bars < window_size + 50:
            logger.warning("Not enough data for backtest (%d bars)", total_bars)
            return self._build_result(strategy, pair, ltf_key, ltf_df, trades, equity_curve, balance)

        current_trade: Optional[dict] = None
        bars_in_trade = 0
        max_holding = config.get("max_holding_candles", 100)

        for i in range(window_size, total_bars):
            bar = ltf_df.iloc[i]
            bar_time = ltf_df.index[i]

            # Check exit conditions for open trade
            if current_trade:
                bars_in_trade += 1
                current_trade["_current_bar_idx"] = bars_in_trade  # for tp1_bar_idx tracking
                self._update_excursions(current_trade, bar)
                self._realize_partial_close(current_trade)
                exit_price, exit_reason = self._check_exit(
                    current_trade, bar, bars_in_trade, max_holding
                )

                if exit_price > 0:
                    # TP1 and the final exit can happen on the same bar.
                    self._realize_partial_close(current_trade)
                    # Apply slippage and fees
                    exit_price = self._apply_slippage(
                        exit_price, current_trade["direction"], closing=True,
                        atr=current_trade.get("atr", 0.0),
                    )
                    fee = exit_price * current_trade["amount"] * (self.fee_pct / 100)

                    # Calculate PnL
                    if current_trade["direction"] == "long":
                        pnl = (exit_price - current_trade["entry_price"]) * current_trade["amount"]
                    else:
                        pnl = (current_trade["entry_price"] - exit_price) * current_trade["amount"]

                    pnl -= fee
                    # Funding rate cost
                    hours_held = (bar_time - current_trade["entry_time"]).total_seconds() / 3600
                    funding_periods = hours_held / 8.0
                    total_amount_for_funding = current_trade.get("original_amount", current_trade["amount"])
                    funding_cost = current_trade["entry_price"] * total_amount_for_funding * (self.funding_rate_8h / 100) * funding_periods
                    pnl -= funding_cost
                    print(f"BT_DBG: FUNDING_COST ${funding_cost:.4f} ({hours_held:.1f}h held)")
                    pnl += current_trade.get("partial_pnl", 0.0)
                    fee += current_trade.get("partial_fee", 0.0)
                    total_amount = current_trade.get("original_amount", current_trade["amount"] * 2 if current_trade.get("partial_realized") else current_trade["amount"])
                    pnl_pct = (pnl / (current_trade["entry_price"] * total_amount)) * 100
                    self._finalize_excursion_metrics(current_trade, exit_price)

                    # Calculate bars_after_tp1 for time exit analysis
                    _tp1_bar = current_trade.get("tp1_bar_idx", 0)
                    _bars_after_tp1 = (bars_in_trade - _tp1_bar) if _tp1_bar > 0 else 0

                    trade = BacktestTrade(
                        entry_time=current_trade["entry_time"],
                        exit_time=bar_time,
                        direction=current_trade["direction"],
                        entry_price=current_trade["entry_price"],
                        stop_loss=current_trade["stop_loss"],
                        take_profit=current_trade["take_profit"],
                        exit_price=exit_price,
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
                        bars_after_tp1=_bars_after_tp1,
                    )
                    trades.append(trade)
                    self._log_trade_outcome(trade, strategy_name=current_trade.get("strategy_name", strategy.name), pair=pair)
                    balance += pnl
                    equity_curve.append(balance)

                    current_trade = None
                    bars_in_trade = 0
                    continue

            # Look for new entry (only if no open trade)
            if current_trade is None:
                # Build windowed df_dict for strategy
                windowed = {}
                for tf_name, df in df_dict.items():
                    # Find the corresponding bar index in this TF
                    tf_mask = df.index <= bar_time
                    if tf_mask.sum() >= 50:
                        windowed[tf_name] = df[tf_mask].iloc[-200:]

                if len(windowed) < len(df_dict):
                    continue

                # Run strategy
                try:
                    config["current_pair"] = pair
                    analysis = strategy.analyze(windowed, config)
                    if analysis is None:
                        continue

                    entry_setup = strategy.get_entry(windowed, analysis)
                    if entry_setup is None:
                        continue

                    # Apply slippage
                    bar_atr = float(bar["high"]) - float(bar["low"])
                    entry_price = self._apply_slippage(
                        entry_setup.entry_price, entry_setup.direction, closing=False,
                        atr=bar_atr,
                    )
                    fee = entry_price * self._calc_position_size(balance, entry_price, entry_setup.stop_loss) * (self.fee_pct / 100)

                    amount = self._calc_position_size(balance, entry_price, entry_setup.stop_loss)
                    if amount <= 0:
                        continue

                    tp_list = entry_setup.take_profit if isinstance(entry_setup.take_profit, list) else [entry_setup.take_profit]
                    rr = calculate_rr(entry_price, entry_setup.stop_loss, tp_list[-1]) if tp_list else 0

                    current_trade = {
                        "direction": entry_setup.direction,
                        "entry_price": entry_price,
                        "stop_loss": entry_setup.stop_loss,
                        "initial_stop_loss": entry_setup.stop_loss,
                        "take_profit": tp_list,
                        "amount": amount,
                        "original_amount": amount,
                        "entry_time": bar_time,
                        "rr": round(rr, 2),
                        "confidence": 0,
                        "breakeven_moved": False,
                        "strategy_name": strategy.name,
                        "max_favorable_abs": 0.0,
                        "max_adverse_abs": 0.0,
                        "trail_updates": 0,
                        "atr": bar_atr,
                    }
                    bars_in_trade = 0
                    balance -= fee

                except Exception as e:
                    logger.debug("Strategy error at bar %d: %s", i, e)
                    continue

        # Close any remaining open trade at last bar
        if current_trade:
            self._realize_partial_close(current_trade)
            last_bar = ltf_df.iloc[-1]
            exit_price = float(last_bar["close"])
            if current_trade["direction"] == "long":
                pnl = (exit_price - current_trade["entry_price"]) * current_trade["amount"]
            else:
                pnl = (current_trade["entry_price"] - exit_price) * current_trade["amount"]
            pnl += current_trade.get("partial_pnl", 0.0)
            # Funding rate cost
            eod_hours = (ltf_df.index[-1] - current_trade["entry_time"]).total_seconds() / 3600
            eod_total_amount = current_trade.get("original_amount", current_trade["amount"])
            eod_funding = current_trade["entry_price"] * eod_total_amount * (self.funding_rate_8h / 100) * (eod_hours / 8.0)
            pnl -= eod_funding
            self._finalize_excursion_metrics(current_trade, exit_price)

            total_amount = current_trade.get("original_amount", current_trade["amount"] * 2 if current_trade.get("partial_realized") else current_trade["amount"])
            _eod_tp1_bar = current_trade.get("tp1_bar_idx", 0)
            _eod_bars_after_tp1 = (bars_in_trade - _eod_tp1_bar) if _eod_tp1_bar > 0 else 0
            trade = BacktestTrade(
                entry_time=current_trade["entry_time"],
                exit_time=ltf_df.index[-1],
                direction=current_trade["direction"],
                entry_price=current_trade["entry_price"],
                stop_loss=current_trade["stop_loss"],
                take_profit=current_trade["take_profit"],
                exit_price=exit_price,
                exit_reason="end_of_data",
                pnl=round(pnl, 4),
                pnl_pct=round((pnl / (current_trade["entry_price"] * total_amount)) * 100, 2),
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
                bars_after_tp1=_eod_bars_after_tp1,
            )
            trades.append(trade)
            self._log_trade_outcome(trade, strategy_name=current_trade.get("strategy_name", strategy.name), pair=pair)
            balance += pnl
            equity_curve.append(balance)

        return self._build_result(strategy, pair, ltf_key, ltf_df, trades, equity_curve, balance)

    def _realize_partial_close(self, trade: dict, spread_bps: float | None = None) -> None:
        """Realize TP1 on 1/3 of the position once partial mode is active."""
        if not trade.get("partial_taken") or trade.get("partial_realized"):
            return

        tp1 = trade["take_profit"][0]
        trade_atr = trade.get("atr", 0.0)
        if spread_bps is None:
            partial_price = self._apply_slippage(tp1, trade["direction"], closing=True, atr=trade_atr)
        else:
            partial_price = self._apply_spread_and_slippage(
                tp1, trade["direction"], closing=True, spread_bps=spread_bps, atr=trade_atr,
            )

        partial_amount = trade["amount"] / 3.0
        if trade["direction"] == "long":
            partial_pnl = (partial_price - trade["entry_price"]) * partial_amount
        else:
            partial_pnl = (trade["entry_price"] - partial_price) * partial_amount

        partial_fee = partial_price * partial_amount * (self.fee_pct / 100)
        partial_pnl -= partial_fee
        trade["partial_realized"] = True
        trade["partial_pnl"] = partial_pnl
        trade["partial_fee"] = partial_fee
        trade["amount"] = trade["amount"] - partial_amount  # remaining 2/3

    def _update_trailing_stop_after_bar(
        self, trade: dict, bar_high: float, bar_low: float, risk: float,
    ) -> None:
        """Update the trailing stop using a closed bar for the next bar only.

        Uses 1.5x risk as trail distance to give TP2 room to breathe.
        With 1R trailing, most trades get clipped on minor pullbacks after TP1.
        """
        if risk <= 0:
            return

        trail_distance = risk * 2.5  # wider trail — less early clipping on pullbacks
        sl = float(trade["stop_loss"])
        old_sl = sl
        if trade["direction"] == "long":
            trail_sl = bar_high - trail_distance
            if trail_sl > sl:
                trade["stop_loss"] = trail_sl
                sl = trail_sl
        else:
            trail_sl = bar_low + trail_distance
            if trail_sl < sl:
                trade["stop_loss"] = trail_sl
                sl = trail_sl

        if sl != old_sl:
            trade["trail_updates"] = trade.get("trail_updates", 0) + 1
            print(f"BT_DBG: TRAILING_STOP #{trade['trail_updates']} SL={sl:.2f} (was {old_sl:.2f})")

    def _update_excursions(self, trade: dict, bar) -> None:
        """Track MAE/MFE stats using intrabar high/low."""
        entry = float(trade["entry_price"])
        base_sl = float(trade.get("initial_stop_loss", trade["stop_loss"]))
        risk = abs(entry - base_sl)
        if risk <= 0 or entry <= 0:
            return

        bar_high = float(bar["high"])
        bar_low = float(bar["low"])
        direction = trade["direction"]

        if direction == "long":
            favorable = max(0.0, bar_high - entry)
            adverse = max(0.0, entry - bar_low)
        else:
            favorable = max(0.0, entry - bar_low)
            adverse = max(0.0, bar_high - entry)

        trade["max_favorable_abs"] = max(float(trade.get("max_favorable_abs", 0.0)), favorable)
        trade["max_adverse_abs"] = max(float(trade.get("max_adverse_abs", 0.0)), adverse)

        mfe_abs = float(trade["max_favorable_abs"])
        mae_abs = float(trade["max_adverse_abs"])
        trade["mfe_pct"] = round((mfe_abs / entry) * 100, 3)
        trade["mae_pct"] = round((mae_abs / entry) * 100, 3)
        trade["mfe_r"] = round(mfe_abs / risk, 3)
        trade["mae_r"] = round(mae_abs / risk, 3)

        if "mfe_capture_pct" not in trade:
            trade["mfe_capture_pct"] = 0.0

    def _finalize_excursion_metrics(self, trade: dict, exit_price: float) -> None:
        """Finalize excursion-derived metrics using the actual exit price."""
        entry = float(trade["entry_price"])
        mfe_abs = float(trade.get("max_favorable_abs", 0.0))
        direction = trade["direction"]
        if direction == "long":
            realized_abs = max(0.0, float(exit_price) - entry)
        else:
            realized_abs = max(0.0, entry - float(exit_price))
        trade["mfe_capture_pct"] = round((realized_abs / mfe_abs) * 100, 2) if mfe_abs > 0 else 0.0

    def _log_trade_outcome(self, trade: BacktestTrade, strategy_name: str, pair: str) -> None:
        """Append backtest trade outcome telemetry for later AI-plan analysis."""
        payload = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "source": "backtest",
            "pair": pair,
            "strategy_name": strategy_name,
            "entry_time": trade.entry_time.isoformat() if trade.entry_time else None,
            "exit_time": trade.exit_time.isoformat() if trade.exit_time else None,
            "direction": trade.direction,
            "entry_price": trade.entry_price,
            "stop_loss": trade.stop_loss,
            "take_profit": trade.take_profit,
            "exit_price": trade.exit_price,
            "exit_reason": trade.exit_reason,
            "pnl": trade.pnl,
            "pnl_pct": trade.pnl_pct,
            "win_loss": "win" if trade.pnl > 0 else "loss",
            "bars_held": trade.bars_held,
            "mfe_pct": trade.mfe_pct,
            "mae_pct": trade.mae_pct,
            "mfe_r": trade.mfe_r,
            "mae_r": trade.mae_r,
            "mfe_capture_pct": trade.mfe_capture_pct,
            "concept": trade.concept,
            "tp1_taken": trade.tp1_taken,
            "be_moved": trade.be_moved,
            "trail_updates": trade.trail_updates,
            "bars_after_tp1": trade.bars_after_tp1,
            "score_breakdown": trade.score_breakdown,
        }
        try:
            os.makedirs("logs", exist_ok=True)
            with open("logs/ai_trade_outcomes.jsonl", "a", encoding="utf-8") as f:
                f.write(json.dumps(payload, ensure_ascii=False, default=str) + "\n")
        except Exception as e:
            logger.debug("Failed to write trade outcome telemetry: %s", e)

    def _check_exit(self, trade: dict, bar, bars_in_trade: int, max_holding: int) -> tuple[float, str]:
        """Check if current bar triggers an exit.

        Uses bar open to determine SL/TP priority on ambiguous bars.
        TP1 can still be followed by a same-bar breakeven exit, but trailing
        updates only become active on the next bar once the current bar closes.

        Returns:
            (exit_price, reason) or (0, "") if no exit.
        """
        direction = trade["direction"]
        sl = float(trade["stop_loss"])
        tp_list = trade["take_profit"]
        entry = float(trade["entry_price"])
        risk = abs(entry - float(trade.get("initial_stop_loss", sl)))
        dir_int = 1 if direction == "long" else -1

        bar_high = float(bar["high"])
        bar_low = float(bar["low"])

        # ── 3-Tier TP System ──
        # TP1: 0.8R (1/3 close, SL→entry+0.2R)
        # TP2: 1.8R (1/3 close, SL→1.0R)
        # TP3: 2.5R (1/3 close, full exit)
        tp1_price = round(entry + risk * 0.8 * dir_int, 8)
        tp2_price = round(entry + risk * 1.8 * dir_int, 8)
        tp3_price = tp_list[-1] if tp_list else round(entry + risk * 2.5 * dir_int, 8)

        tp1_taken = trade.get("tp1_taken", False)
        tp2_taken = trade.get("tp2_taken", False)

        # Determine current target
        if not tp1_taken:
            target_tp = tp1_price
        elif not tp2_taken:
            target_tp = tp2_price
        else:
            target_tp = tp3_price

        # Trail-only mode
        if self.trail_only and tp1_taken:
            target_tp = None

        # Check hits
        if direction == "long":
            sl_hit = bar_low <= sl
            tp_hit = target_tp is not None and bar_high >= target_tp
        else:
            sl_hit = bar_high >= sl
            tp_hit = target_tp is not None and bar_low <= target_tp

        # Pessimistic fill: same bar SL+TP → SL wins
        if sl_hit and tp_hit:
            tp_hit = False

        if tp_hit:
            base_sl = float(trade.get("initial_stop_loss", sl))
            _risk = abs(entry - base_sl)

            if not tp1_taken:
                # ── TP1 HIT (0.8R) — 1/3 close, SL→entry+0.2R ──
                trade["tp1_taken"] = True
                trade["partial_taken"] = True
                _be_off = self.be_offset_r
                new_sl = entry + _risk * _be_off * dir_int
                trade["stop_loss"] = new_sl
                trade["be_moved"] = True
                trade["breakeven_moved"] = True
                trade["tp1_bar_idx"] = trade.get("_current_bar_idx", 0)

                # Pessimistic: TP1 bar'da orijinal SL'e de değildiyse → SL say
                if direction == "long":
                    orig_sl_hit = bar_low <= base_sl
                else:
                    orig_sl_hit = bar_high >= base_sl
                if orig_sl_hit:
                    trade["tp1_taken"] = False
                    trade["partial_taken"] = False
                    trade["stop_loss"] = base_sl
                    trade["be_moved"] = False
                    return base_sl, "stop_loss"

                # Same bar TP2 check
                if direction == "long":
                    if bar_high >= tp2_price:
                        trade["tp2_taken"] = True
                        trade["stop_loss"] = entry + _risk * 1.0 * dir_int
                        if bar_high >= tp3_price:
                            return tp3_price, "take_profit_2"
                        return 0.0, ""
                else:
                    if bar_low <= tp2_price:
                        trade["tp2_taken"] = True
                        trade["stop_loss"] = entry + _risk * 1.0 * dir_int
                        if bar_low <= tp3_price:
                            return tp3_price, "take_profit_2"
                        return 0.0, ""

                # Same-bar BE check
                if direction == "long":
                    same_bar_be = bar_low <= new_sl
                else:
                    same_bar_be = bar_high >= new_sl
                if same_bar_be:
                    return new_sl, "breakeven"

                return 0.0, ""

            elif not tp2_taken:
                # ── TP2 HIT (1.8R) — 1/3 close, SL→1.0R ──
                trade["tp2_taken"] = True
                new_sl = entry + _risk * 1.0 * dir_int
                trade["stop_loss"] = new_sl
                trade["trail_updates"] = trade.get("trail_updates", 0) + 1

                # Same bar TP3 check
                if direction == "long":
                    if bar_high >= tp3_price:
                        return tp3_price, "take_profit_2"
                else:
                    if bar_low <= tp3_price:
                        return tp3_price, "take_profit_2"

                # Same bar new SL check
                if direction == "long":
                    if bar_low <= new_sl:
                        return new_sl, "trailing_stop"
                else:
                    if bar_high >= new_sl:
                        return new_sl, "trailing_stop"

                return 0.0, ""

            else:
                # ── TP3 HIT (2.5R) — full close ──
                return target_tp, "take_profit_2"

        if sl_hit:
            if tp1_taken:
                if tp2_taken:
                    # After TP2: SL at 1.0R — this is a profitable exit
                    return sl, "trailing_stop"
                # After TP1: SL at entry+0.2R — breakeven
                if abs(sl - entry) < risk * 0.5:
                    return sl, "breakeven"
                return sl, "trailing_stop"
            return sl, "stop_loss"

        # No trailing — after TP1, wait for TP2 or BE exit

        if bars_in_trade >= max_holding:
            return float(bar["close"]), "max_holding"

        return 0.0, ""

    def _apply_slippage(self, price: float, direction: str, closing: bool, atr: float = 0.0) -> float:
        """Apply volatility-adjusted slippage to a price."""
        base_slip = price * (self.slippage_pct / 100)
        if atr > 0:
            volatility_mult = min(atr / price / 0.005, 2.0)
            slip = base_slip * max(volatility_mult, 0.5)
            print(f"BT_DBG: SLIPPAGE vol_mult={volatility_mult:.2f}x slip=${slip:.4f}")
        else:
            slip = base_slip

        if direction == "long":
            return price + slip if not closing else price - slip
        else:
            return price - slip if not closing else price + slip

    def _calc_position_size(self, balance: float, entry: float, sl: float) -> float:
        """Calculate position size for backtest."""
        risk_amount = balance * (self.risk_per_trade_pct / 100)
        sl_distance = abs(entry - sl)
        if sl_distance == 0:
            return 0.0
        return risk_amount / sl_distance

    def _build_result(
        self, strategy, pair, timeframe, ltf_df, trades, equity_curve, final_balance
    ) -> BacktestResult:
        """Build BacktestResult from collected data."""
        winning = [t for t in trades if t.pnl > 0]
        losing = [t for t in trades if t.pnl <= 0]

        total_pnl = sum(t.pnl for t in trades)
        gross_profit = sum(t.pnl for t in winning) if winning else 0
        gross_loss = abs(sum(t.pnl for t in losing)) if losing else 0
        expectancy = (total_pnl / len(trades)) if trades else 0.0
        avg_mae_r = (sum(t.mae_r for t in trades) / len(trades)) if trades else 0.0
        avg_mfe_r = (sum(t.mfe_r for t in trades) / len(trades)) if trades else 0.0
        capture_values = [t.mfe_capture_pct for t in trades if t.mfe_r > 0]
        avg_capture = (sum(capture_values) / len(capture_values)) if capture_values else 0.0

        # Max drawdown
        max_dd = 0.0
        peak = self.initial_balance
        for eq in equity_curve:
            if eq > peak:
                peak = eq
            dd = (peak - eq) / peak * 100 if peak > 0 else 0
            if dd > max_dd:
                max_dd = dd

        # Sharpe ratio (annualized, assuming daily returns)
        if len(equity_curve) > 1:
            returns = np.diff(equity_curve) / np.array(equity_curve[:-1])
            sharpe = (np.mean(returns) / np.std(returns)) * np.sqrt(252) if np.std(returns) > 0 else 0
        else:
            sharpe = 0.0

        return BacktestResult(
            strategy_name=strategy.name,
            pair=pair,
            timeframe=timeframe,
            start_date=str(ltf_df.index[0]) if len(ltf_df) > 0 else "",
            end_date=str(ltf_df.index[-1]) if len(ltf_df) > 0 else "",
            total_trades=len(trades),
            winning_trades=len(winning),
            losing_trades=len(losing),
            win_rate=round(len(winning) / len(trades) * 100, 1) if trades else 0,
            total_pnl=round(total_pnl, 2),
            total_pnl_pct=round((final_balance - self.initial_balance) / self.initial_balance * 100, 2),
            max_drawdown_pct=round(max_dd, 2),
            profit_factor=round(gross_profit / gross_loss, 2) if gross_loss > 0 else float("inf"),
            avg_rr=round(sum(t.risk_reward for t in trades) / len(trades), 2) if trades else 0,
            expectancy_per_trade=round(expectancy, 2),
            avg_mae_r=round(avg_mae_r, 2),
            avg_mfe_r=round(avg_mfe_r, 2),
            avg_mfe_capture_pct=round(avg_capture, 1),
            sharpe_ratio=round(sharpe, 2),
            initial_balance=self.initial_balance,
            final_balance=round(final_balance, 2),
            trades=trades,
            equity_curve=equity_curve,
        )
