@echo off
chcp 65001 >nul
set PYTHONIOENCODING=utf-8
echo ============================================
echo  BACKTEST: TUM STRATEJILER - SOL/USDT 90d
echo ============================================
python scripts/run_pa_backtest.py --pair SOL/USDT --days 90 --concepts ob_retest,fvg_poi_anchored,fvg_retrace,displacement_ob,poi_edge --exit-tf 1m --debug-log > logs/bt_all_SOL_90d.txt 2>&1
echo Done. Output: logs/bt_all_SOL_90d.txt
pause
