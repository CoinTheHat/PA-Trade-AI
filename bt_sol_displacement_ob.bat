@echo off
echo ============================================
echo  BACKTEST: Displacement OB - SOL/USDT 90d
echo ============================================
python scripts/run_pa_backtest.py --pair SOL/USDT --days 90 --concept displacement_ob --exit-tf 1m --debug-log
pause
