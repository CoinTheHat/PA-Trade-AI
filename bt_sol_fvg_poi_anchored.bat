@echo off
echo ============================================
echo  BACKTEST: FVG POI Anchored - SOL/USDT 90d
echo ============================================
python scripts/run_pa_backtest.py --pair SOL/USDT --days 90 --concept fvg_poi_anchored --exit-tf 1m --debug-log
pause
