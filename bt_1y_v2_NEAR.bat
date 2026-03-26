@echo off
chcp 65001 >nul
set PYTHONIOENCODING=utf-8
cd /d %~dp0
echo === 1Y Combined v2 - NEAR/USDT ===
python scripts/run_pa_backtest.py --pair NEAR/USDT --days 365 --load-data data/NEAR_USDT_1m_365d.csv --btc-15m-path data/BTC_USDT_15m_365d_v2.csv --concepts fvg_retrace,displacement_ob,breaker_block,sweep_mss,ifvg_entry --exit-tf 1m --tp1-cap 0.8 --tp2-cap 2.5 --zone-dedup-hours 6 --tag 1y_v2_NEAR --debug-log
echo === DONE ===
pause
