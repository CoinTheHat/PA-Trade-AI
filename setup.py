from setuptools import setup, find_packages

setup(
    name="tradeai",
    version="0.1.0",
    description="ICT/SMC Price Action Trading Bot",
    packages=find_packages(),
    python_requires=">=3.10",
    install_requires=[
        "pandas>=2.0",
        "numpy>=1.24",
        "smartmoneyconcepts>=0.0.26",
        "ccxt>=4.0",
        "python-telegram-bot>=20.0",
        "anthropic>=0.40",
    ],
)
