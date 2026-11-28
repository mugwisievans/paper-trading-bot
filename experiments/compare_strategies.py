"""Strategy comparison used to choose the live strategy.
In-sample: 5 years to 2023-11-12. Out-of-sample: 2023-11-13 to 2026-11-12 (3 years).
Run from the repo root: python experiments/compare_strategies.py
"""
from dataclasses import dataclass, replace
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, ".")
from tradingbot import indicators as ind
from tradingbot.backtest import run_backtest
from tradingbot.config import load_config
from tradingbot.data import YahooPrices
from tradingbot.strategies import BUY, HOLD, SELL, FactorScore, SmaCross


@dataclass
class Trend200:
    band: float = 0.02
    name: str = "trend200"

    def evaluate(self, df):
        c = df["Close"]
        s = ind.sma(c, 200)
        out = pd.DataFrame({"close": c, "sma200": s})
        out["score"] = np.tanh((c / s - 1) / 0.05)
        sig = pd.Series(HOLD, index=c.index, dtype=object)
        sig[c > s * (1 + self.band)] = BUY
        sig[c < s * (1 - self.band)] = SELL
        sig[s.isna()] = HOLD
        out["signal"] = sig
        return out

    def explain(self, row):
        return []


@dataclass
class AlwaysIn:
    """Buy once and hold: the benchmark expressed as a strategy (pays the same fees)."""
    name: str = "buy&hold"

    def evaluate(self, df):
        c = df["Close"]
        out = pd.DataFrame({"close": c})
        out["score"] = pd.Series(1.0, index=c.index).where(ind.sma(c, 200).notna())
        out["signal"] = np.where(out["score"].notna(), BUY, HOLD)
        return out

    def explain(self, row):
        return []


def metrics(r):
    eq = r.equity
    rets = eq.pct_change().dropna()
    sharpe = rets.mean() / rets.std() * np.sqrt(365) if rets.std() > 0 else 0
    st = r.stats
    return dict(ret=st["total_return"], cagr=st["cagr"], mdd=st["max_drawdown"],
                sharpe=sharpe, trips=st["round_trips"], expo=st["exposure"], fees=st["fees"])


def main():
    cfg = load_config()
    full = list(cfg.symbols)
    core = ["SPY", "QQQ", "GLD", "BTC-USD"]
    prices = YahooPrices().history(full, 365 * 9 + 450)
    cut = pd.Timestamp("2023-11-12")
    insample = {s: df[df.index <= cut] for s, df in prices.items()}
    no_halt = replace(cfg.risk, max_drawdown_pct=1.0, max_daily_loss_pct=1.0)

    strategies = [AlwaysIn(), FactorScore(), FactorScore(buy_threshold=0.2, sell_threshold=-0.2),
                  SmaCross(), Trend200()]
    labels = ["buy&hold", "factor 0.35/0", "factor 0.2/-0.2", "sma 20/50", "trend200 ±2%"]

    for uni_name, uni in (("FULL watchlist (11)", full), ("CORE (SPY QQQ GLD BTC)", core)):
        for period, data, yrs in (("IN-SAMPLE 2018-11→2023-11", insample, 5),
                                  ("OUT-OF-SAMPLE 2023-11→2026-11", prices, 3)):
            print(f"\n== {uni_name} | {period} | no halt ==")
            print(f"{'strategy':<17}{'total':>9}{'CAGR':>8}{'maxDD':>8}{'Sharpe':>8}{'trips':>7}{'invested':>9}")
            sub0 = {s: data[s] for s in uni if s in data}
            b = run_backtest(SmaCross(), sub0, cfg.account, no_halt, yrs).benchmark
            bret = b.iloc[-1] / b.iloc[0] - 1
            bdays = (b.index[-1] - b.index[0]).days
            bsh = b.pct_change().dropna()
            print(f"{'EQUAL-WT HOLD':<17}{bret:>+9.0%}{(1 + bret) ** (365.25 / bdays) - 1:>+8.1%}"
                  f"{ind.max_drawdown(b):>8.0%}{bsh.mean() / bsh.std() * np.sqrt(365):>8.2f}{0:>7}{'100%':>9}  (no fees)")
            for lab, strat in zip(labels[1:], strategies[1:]):
                sub = {s: data[s] for s in uni if s in data}
                r = run_backtest(strat, sub, cfg.account, no_halt, yrs)
                m = metrics(r)
                halt = run_backtest(strat, sub, cfg.account, cfg.risk, yrs).stats["halted_on"]
                print(f"{lab:<17}{m['ret']:>+9.0%}{m['cagr']:>+8.1%}{m['mdd']:>8.0%}{m['sharpe']:>8.2f}"
                      f"{m['trips']:>7}{m['expo']:>9.0%}" + (f"  (20% halt would fire {halt})" if halt else ""))


if __name__ == "__main__":
    main()
