@echo off
echo ============================================
echo  BACKTEST: POI Edge - SOL/USDT 90d
echo ============================================
python scripts/run_pa_backtest.py --pair SOL/USDT --days 90 --concept poi_edge --exit-tf 1m --debug-log
pause
