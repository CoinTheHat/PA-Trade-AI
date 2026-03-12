@echo off
chcp 65001 >nul
set PYTHONIOENCODING=utf-8
echo ============================================
echo  BACKTEST: OB RETEST - SOL/USDT 30d
echo ============================================
python scripts/run_pa_backtest.py --pair SOL/USDT --days 30 --concepts ob_retest --exit-tf 1m --debug-log > logs/bt_ob_retest_SOL_30d.txt 2>&1
echo Done. Output: logs/bt_ob_retest_SOL_30d.txt
pause
