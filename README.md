# PyIBQuant

[![Docs](https://github.com/RenormalizationTech/PyIBQuant/actions/workflows/docs.yml/badge.svg?branch=main)](https://renormalizationtech.github.io/PyIBQuant/)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)](https://www.python.org/downloads/)
[![License: Apache 2.0](https://img.shields.io/badge/license-Apache%202.0-blue)](LICENSE)

Use Python to download Interactive Brokers market data, backtest strategies on
frozen datasets, and run experimental strategies in an IBKR paper account.

**Paper trading only.** Observation is the default. Sending paper orders requires
explicit opt-in. Stopping a runner leaves filled positions open.

## Run your first backtest

With Python 3.11+ on macOS or Linux, run the following in a terminal.
The example uses synthetic data and needs no broker account.

```sh
git clone https://github.com/RenormalizationTech/PyIBQuant.git
cd PyIBQuant
python3 -m venv .venv
source .venv/bin/activate
python -m pip install .
python examples/quickstart_offline.py
```

Expect final equity of `997.0` in the equity backtest and `1000.0` in the general
simulator. Open `charts/quickstart/demo.html` to inspect the candles.

See the [0.1.0 release notes and limitations](CHANGELOG.md#010) and
[upgrade guide](docs/COMPATIBILITY.md) before using saved data or paper runs.

## Choose a workflow

| Goal | Start here |
| --- | --- |
| Get market data | [IBKR setup](docs/QUICKSTART.md) requires the official SDK and TWS or Gateway. [Yahoo Finance](docs/YAHOO.md) offers daily previews without TWS. |
| Study intraday prices | [Compare Berkshire with its public holdings](examples/BRK_study/README.md) using frozen trades and quotes. |
| Test a strategy | [Backtest a rule](docs/BACKTESTING.md) and [compare results on unseen data](docs/COMPARISON.md). |
| Rebalance a portfolio | [Compare scheduled weights with a benchmark](docs/BACKTESTING.md#rebalance-a-portfolio) using [synthetic prices](examples/portfolio_rebalance.py). |
| Run a paper strategy | [Check your account and limits](docs/WORKFLOWS.md) before [using a custom rule](docs/PROGRAMMABLE_PAPER.md). |
| Monitor a run | [Use the read-only live dashboard or export an HTML report](docs/DASHBOARD.md). |

[All guides and API references](docs/README.md) · [Examples](examples/) ·
[Contributing](CONTRIBUTING.md) · [Changelog](CHANGELOG.md)

PyIBQuant is an independent development project licensed under
[Apache 2.0](LICENSE). Interactive Brokers does not sponsor or endorse it.
