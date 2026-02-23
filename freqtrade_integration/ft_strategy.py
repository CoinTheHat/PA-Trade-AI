"""
Freqtrade Bridge — IStrategy wrapper for TradeAI strategies.

Allows TradeAI strategies to run inside Freqtrade's framework.
"""

from typing import Optional

import pandas as pd

try:
    from freqtrade.strategy.interface import IStrategy
    from freqtrade.strategy import DecimalParameter, IntParameter
    FREQTRADE_AVAILABLE = True
except ImportError:
    FREQTRADE_AVAILABLE = False

    # Stub for when Freqtrade is not installed
    class IStrategy:
        pass

from core.signal_engine import run_core_analysis, load_strategy


class TradeAIStrategy(IStrategy):
    """Freqtrade IStrategy bridge for TradeAI.

    Wraps TradeAI's strategy system to work with Freqtrade's
    backtesting and live trading infrastructure.
    """

    # Freqtrade settings
    INTERFACE_VERSION = 3
    timeframe = "15m"
    can_short = True

    # Strategy parameters
    stoploss = -0.05
    trailing_stop = True
    trailing_stop_positive = 0.01
    trailing_stop_positive_offset = 0.02
    trailing_only_offset_is_reached = True

    startup_candle_count = 200
    process_only_new_candles = True

    # TradeAI strategy name
    tradeai_strategy_name = "liquidity_sweep_bos_fvg"

    def __init__(self, config: dict) -> None:
        super().__init__(config)
        if not FREQTRADE_AVAILABLE:
            raise ImportError("Freqtrade is not installed")
        self._strategy = load_strategy(self.tradeai_strategy_name)

    def populate_indicators(self, dataframe: pd.DataFrame, metadata: dict) -> pd.DataFrame:
        """Run TradeAI core analysis pipeline."""
        try:
            run_core_analysis(dataframe, swing_length=5)
        except Exception as e:
            # Log but don't fail — Freqtrade will retry
            pass

        return dataframe

    def populate_entry_trend(self, dataframe: pd.DataFrame, metadata: dict) -> pd.DataFrame:
        """Generate entry signals using TradeAI strategy."""
        dataframe["enter_long"] = 0
        dataframe["enter_short"] = 0

        if len(dataframe) < self.startup_candle_count:
            return dataframe

        df_dict = {self.timeframe: dataframe}

        try:
            config = {"current_pair": metadata.get("pair", ""), "timeframes": {"ltf": self.timeframe}}
            analysis = self._strategy.analyze(df_dict, config)

            if analysis and analysis.get("setup_valid"):
                direction = analysis.get("setup_direction", 0)
                # Mark the last row as entry signal
                if direction == 1:
                    dataframe.iloc[-1, dataframe.columns.get_loc("enter_long")] = 1
                elif direction == -1:
                    dataframe.iloc[-1, dataframe.columns.get_loc("enter_short")] = 1
        except Exception:
            pass

        return dataframe

    def populate_exit_trend(self, dataframe: pd.DataFrame, metadata: dict) -> pd.DataFrame:
        """Generate exit signals."""
        dataframe["exit_long"] = 0
        dataframe["exit_short"] = 0

        # Exit signals are handled by stoploss and trailing stop
        # Additional exits via strategy's get_exit() could be added here

        return dataframe
