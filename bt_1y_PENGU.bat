@echo off
chcp 65001 >nul
set PYTHONIOENCODING=utf-8
cd /d %~dp0
echo === 1Y Combined - PENGU/USDT (fvg_retrace,displacement_ob,breaker_block,sweep_mss,ifvg_entry) ===
python scripts/run_pa_backtest.py --pair PENGU/USDT --days 365 --load-data data/PENGU_USDT_1m_365d.csv --concepts fvg_retrace,displacement_ob,breaker_block,sweep_mss,ifvg_entry --exit-tf 1m --tp1-cap 0.8 --tp2-cap 2.5 --zone-dedup-hours 6 --tag 1y_combined_PENGU --debug-log
echo === DONE ===
pause
