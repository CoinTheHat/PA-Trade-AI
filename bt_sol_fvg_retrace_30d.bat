@echo off
chcp 65001 >nul
set PYTHONIOENCODING=utf-8
echo ============================================
echo  BACKTEST: FVG RETRACE - SOL/USDT 30d
echo ============================================
python scripts/run_pa_backtest.py --pair SOL/USDT --days 30 --concepts fvg_retrace --exit-tf 1m --debug-log > logs/bt_fvg_retrace_SOL_30d.txt 2>&1
echo Done. Output: logs/bt_fvg_retrace_SOL_30d.txt
pause
