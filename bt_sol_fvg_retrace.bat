@echo off
echo ============================================
echo  BACKTEST: FVG Retrace - SOL/USDT 90d
echo ============================================
python scripts/run_pa_backtest.py --pair SOL/USDT --days 90 --concept fvg_retrace --exit-tf 1m --debug-log
pause
