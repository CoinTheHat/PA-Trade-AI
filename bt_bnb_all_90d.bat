@echo off
chcp 65001 >nul
set PYTHONIOENCODING=utf-8
echo ============================================
echo  BACKTEST: TUM STRATEJILER - BNB/USDT 90d
echo ============================================
python scripts/run_pa_backtest.py --pair BNB/USDT --days 90 --concepts ob_retest,fvg_poi_anchored,fvg_retrace,displacement_ob,poi_edge --exit-tf 1m --debug-log > logs/bt_all_BNB_USDT_90d.txt 2>&1
echo Done. Output: logs/bt_all_BNB_USDT_90d.txt
pause
