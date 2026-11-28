# paper-trading-bot

[![tests](https://github.com/mugwisievans/paper-trading-bot/actions/workflows/tests.yml/badge.svg)](https://github.com/mugwisievans/paper-trading-bot/actions/workflows/tests.yml)
![python](https://img.shields.io/badge/python-3.12%2B-blue) ![license](https://img.shields.io/badge/license-MIT-green)

**A daily multi-factor trading bot that paper-trades US$50 of fake money across SPY, QQQ, GLD and BTC, with risk limits, a Telegram kill switch and promotion gates set before any results existed.**

> **Simulation only. Not financial advice.** It never places real orders and needs no broker account or API keys.

![Out-of-sample backtest: return and worst drop vs buy-and-hold](docs/backtest.png)

## The problem

Most hobby trading bots go live on the strength of one good backtest. This one is built the other way round: decide in advance what evidence would justify each step towards real money, then make the bot produce that evidence, including the boring parts (missed runs, fidelity between backtest and paper, explainable trades).

## What I built

- **Daily analysis** of 11 markets; 4 are paper-traded, 7 are watch-only.
- **Technical score** (−1 to +1): trend vs 50/200-day averages (40%), 3-month momentum (30%), RSI (10%), volatility vs its 1-year norm (20%). BUY ≥ 0.2, SELL ≤ −0.2.
- **News sentiment**: Yahoo Finance headlines from the last 7 days, scored with VADER, newer headlines weighted more. 20% of the live score; strongly negative news vetoes a buy.
- **One engine** for backtests and paper trading: sells first, then buys the highest-scoring BUYs, max 25% of equity per holding, 0.1% fee + 0.1% slippage per side.
- **Risk limits**: equity down ≥ 5% since the last run → no new buys. ≥ 30% below peak → sell everything and halt.
- **Automation levels** `paper` → `approve-each` → `autonomous`, with automatic demotion after a risk halt or 3 failed runs. Gate rules: [docs/promotion-gates.md](docs/promotion-gates.md).
- **Telegram**: daily summary + full brief, failure alerts, and `/stop` `/start` `/status` commands from the owner's chat only.
- **`check` command** that measures progress on Gate 2: weeks run, round trips, missed runs, and whether a replayed backtest makes the same trades.

```
yfinance prices ─┐
                 ├─> indicators + news score ─> engine ─> paper account ─> brief / Telegram
Yahoo headlines ─┘                                ▲            │
                                      risk limits ┘            └─> journal.csv, equity.csv
```

## Results

Strategy chosen on 2018-11 → 2023-11 data, then checked out of sample on 2023-11 → 2026-11 (core four, after costs):

| Strategy | Total return | Worst drop | Sharpe |
|---|---|---|---|
| Buy and hold (equal weight) | **+89%** | 18% | 1.11 |
| **factor 0.2/−0.2 (chosen)** | +61% | **13%** | 1.23 |
| SMA 20/50 crossover | +61% | 14% | 1.23 |
| 200-day trend ±2% | +74% | 12% | 1.25 |

- The chosen strategy **made less than buying and holding**, with a smaller worst drop and a better Sharpe ratio. The aim is a smoother ride, not beating the market on profit.
- The simple 200-day trend rule did slightly better out of sample. It was not chosen because it ranked last in-sample, and switching after seeing out-of-sample results would defeat the point of the test.
- Full comparison, including the 11-market watchlist: [experiments/compare_strategies.out.txt](experiments/compare_strategies.out.txt).
- Gate 1 (backtest → paper) passed on 2026-11-12. Paper trading has been running since then; Gate 2 needs at least 8 weeks and 3 round trips.

## Stack

Python 3.12+, pandas, NumPy, yfinance, vaderSentiment, Telegram Bot API, Windows Task Scheduler, pytest.

## Run it locally

```bash
git clone https://github.com/mugwisievans/paper-trading-bot.git
cd paper-trading-bot
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
pytest

python -m tradingbot backtest --strategy factor --years 3
python -m tradingbot daily --no-telegram     # one paper-trading step, writes reports/brief-<date>.md
python -m tradingbot status
```

| Command | What it does |
|---|---|
| `daily` | Fetch prices and news, score every symbol, paper-trade one step, write the brief. Once per day; `--force` re-runs. |
| `brief` | Same analysis and brief, no trades. |
| `backtest [--strategy sma\|factor] [--years 3] [--symbols SPY BTC-USD]` | Replay history against buy-and-hold. |
| `status` | Paper account at current prices. |
| `check` | Progress on Gate 2. |
| `reset --yes` / `reset --halt-only` | Start over / clear a risk halt. |
| `telegram-setup` / `telegram-test` / `listen` | Telegram setup, test message, live command polling. |

All settings live in [config.toml](config.toml). For Telegram, copy `secrets.example.toml` to `secrets.toml` and add your own bot token.

**Scheduling (Windows):** `powershell -ExecutionPolicy Bypass -File schedule_daily.ps1` creates a daily task at 10:00 New York time that wakes the PC and catches up after a missed start.

## Status and limits

- Paper trading since November 2026. No live trading until Gate 2 is passed.
- Backtests are history, not a forecast.
- yfinance data is unofficial and for personal use. The news score is a word list and sometimes misreads headlines.
- Costs are modelled as a flat 0.1% + 0.1% slippage; real costs depend on the broker.

Vocabulary: [GLOSSARY.md](GLOSSARY.md).

## License

MIT, see [LICENSE](LICENSE).
