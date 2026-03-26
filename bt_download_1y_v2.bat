@echo off
chcp 65001 >nul
set PYTHONIOENCODING=utf-8
cd /d %~dp0
echo ============================================
echo   ADA/TAO/DOT/NEAR 1m + BTC 15m (1 yil)
echo   Sadece veri indirir, backtest CALISTIRMAZ
echo ============================================

echo [1/4] ADA/USDT 1m 365d indiriliyor...
python scripts/download_data.py --pairs ADA/USDT --days 365

echo [2/4] TAO/USDT 1m 365d indiriliyor...
python scripts/download_data.py --pairs TAO/USDT --days 365

echo [3/4] DOT/USDT 1m 365d indiriliyor...
python scripts/download_data.py --pairs DOT/USDT --days 365

echo [4/4] NEAR/USDT 1m 365d indiriliyor...
python scripts/download_data.py --pairs NEAR/USDT --days 365

echo.
echo BTC 15m yeniden olusturuluyor (zaman hizalamasi)...
python -c "import sys; sys.path.insert(0,'.'); from scripts.run_pa_backtest import fetch_ohlcv; df = fetch_ohlcv('BTC/USDT', '15m', 365, futures=True); df.to_csv('data/BTC_USDT_15m_365d_v2.csv'); print(f'OK: {len(df)} bars')"

echo.
echo ============================================
echo   TAMAMLANDI - Backtest batlari calistirabilirsin
echo ============================================
pause
