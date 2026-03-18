@echo off
echo === RAW BACKTEST: zone-dedup=0, cooldown=4 (sadece dedup kapali) ===
python scripts/run_pa_backtest.py --pair HYPE/USDT --load-data data/HYPE_USDT_1m_60d.csv --days 60 --exit-tf 1m --concepts fvg_retrace,displacement_ob,ob_retest,liq_sweep_cisd --tp1-cap 0.8 --tp2-cap 2.5 --zone-dedup-hours 0 --cooldown-hours 4 --tag raw_no_dedup
pause
