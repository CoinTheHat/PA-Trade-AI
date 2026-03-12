@echo off
chcp 65001 >nul
set PYTHONIOENCODING=utf-8
echo ============================================
echo  BACKTEST: DISPLACEMENT OB - BNB/USDT 90d
echo ============================================
python scripts/run_pa_backtest.py --pair BNB/USDT --days 90 --concepts displacement_ob --exit-tf 1m --debug-log > logs/bt_displacement_ob_BNB_USDT_90d.txt 2>&1
echo Done. Output: logs/bt_displacement_ob_BNB_USDT_90d.txt
pause
