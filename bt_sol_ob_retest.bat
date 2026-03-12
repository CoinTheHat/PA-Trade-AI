@echo off
echo ============================================
echo  BACKTEST: OB Retest - SOL/USDT 90d
echo ============================================
python scripts/run_pa_backtest.py --pair SOL/USDT --days 90 --concept ob_retest --exit-tf 1m --debug-log
pause
