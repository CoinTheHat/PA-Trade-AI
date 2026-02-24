import asyncio
import pandas as pd
from notifications.telegram_bot import TelegramBot
from core.signal_engine import Signal
from datetime import datetime
from copy import deepcopy

# Mock config
config = {"timeframes": {"htf": "4h", "mtf": "1h", "ltf": "15m"}}

# Dummy data
df = pd.DataFrame({
    'timestamp': pd.date_range(start='2024-01-01', periods=200, freq='15min'),
    'open': [100.0]*200,
    'high': [102.0]*200,
    'low': [98.0]*200,
    'close': [101.0]*200,
    'volume': [1000.0]*200
})
df.set_index('timestamp', inplace=True)
df_dict = {'4h': df.copy(), '1h': df.copy(), '15m': df.copy()}

class MockExchange:
    async def get_ohlcv(self, pair, tf, limit=500):
        return df_dict[tf]

class MockScanner:
    def __init__(self):
        self.exchange = MockExchange()

async def test_chart():
    import logging
    logging.basicConfig(level=logging.DEBUG)
    
    bot = TelegramBot("dummy", 123, scanner=MockScanner(), config=config)
    bot.app = True # pretend it's started
    
    # Send a dummy signal
    signal = Signal(
        pair="BTC/USDT", direction="long", entry_price=101.0, stop_loss=99.0, take_profit=[103.0], 
        risk_reward=2.0, confidence_score=85, confidence_breakdown={}, strategy_name="pa_qml", 
        trigger_reason="Test", timeframe="15m", timestamp=datetime.now(), metadata={}
    )
    
    # We simulate what send_signal does internally:
    chart_path = None
    try:
        from notifications.chart_generator import extract_analysis_data, generate_chart
        htf = signal.metadata.get("scan_htf") or bot.config.get("timeframes", {}).get("htf", "4h")
        mtf = signal.metadata.get("scan_mtf") or bot.config.get("timeframes", {}).get("mtf", "1h")
        ltf = signal.metadata.get("scan_ltf") or bot.config.get("timeframes", {}).get("ltf", "15m")
        df_dict_local = {}
        for tf in [htf, mtf, ltf]:
            df_dict_local[tf] = await bot.scanner.exchange.get_ohlcv(signal.pair, tf, limit=500)
        from core.signal_engine import run_core_analysis
        swing_lengths = {"4h": 5, "1h": 3, "15m": 2, "1d": 7, "1w": 10}
        for tf_name, df_tf in df_dict_local.items():
            run_core_analysis(df_tf, swing_lengths.get(tf_name, 5))
        
        ltf_df = df_dict_local.get(ltf, list(df_dict_local.values())[-1])
        sig_config = dict(bot.config)
        sig_config["timeframes"] = {"htf": htf, "mtf": mtf, "ltf": ltf}
        chart_data = extract_analysis_data(signal.pair, df_dict_local, sig_config, signal)
        chart_data["score"] = signal.confidence_score
        chart_path = generate_chart(signal.pair, ltf_df, chart_data, signal=signal)
        print("Chart path:", chart_path)
    except Exception as e:
        import traceback
        traceback.print_exc()

if __name__ == "__main__":
    asyncio.run(test_chart())
