"""
TradeAI — ICT/SMC Trading Bot entry point.

Railway and other platforms auto-detect this file.
"""

import asyncio

from scanner.market_scanner import MarketScanner


async def run():
    scanner = MarketScanner()
    await scanner.start()


if __name__ == "__main__":
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        pass
