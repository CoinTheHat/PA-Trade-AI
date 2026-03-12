@echo off
chcp 65001 >nul
set PYTHONIOENCODING=utf-8
echo ============================================
echo  BACKTEST: FVG POI ANCHORED - SOL/USDT 30d
echo ============================================
python scripts/run_pa_backtest.py --pair SOL/USDT --days 30 --concepts fvg_poi_anchored --exit-tf 1m --debug-log > logs/bt_fvg_poi_anchored_SOL_30d.txt 2>&1
echo Done. Output: logs/bt_fvg_poi_anchored_SOL_30d.txt
pause
