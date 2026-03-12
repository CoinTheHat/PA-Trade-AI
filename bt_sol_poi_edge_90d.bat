@echo off
chcp 65001 >nul
set PYTHONIOENCODING=utf-8
echo ============================================
echo  BACKTEST: POI EDGE - SOL/USDT 90d
echo ============================================
python scripts/run_pa_backtest.py --pair SOL/USDT --days 90 --concepts poi_edge --exit-tf 1m --debug-log > logs/bt_poi_edge_SOL_90d.txt 2>&1
echo Done. Output: logs/bt_poi_edge_SOL_90d.txt
pause
