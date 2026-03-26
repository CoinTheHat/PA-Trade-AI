@echo off
chcp 65001 >nul
set PYTHONIOENCODING=utf-8
cd /d %~dp0

echo ============================================
echo   1 YILLIK 1m VERI INDIRME (4 pair)
echo   + BTC 15m resample (altcoin icin lazim)
echo   Sadece veri indirir, backtest CALISTIRMAZ
echo ============================================

python scripts/download_data.py --pairs BTC/USDT,ETH/USDT,SOL/USDT,PENGU/USDT --days 365 --btc-15m

pause
