"""Backtest: replay history through the same Engine used for paper trading.

Decisions use bar t's close; orders fill at bar t+1's open (plus slippage and
fees), so nothing trades on information it couldn't have had.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace

import pandas as pd

from .broker import Fill, PaperBroker
from .config import AccountConfig, RiskConfig
from .engine import Engine, decision_at
from .indicators import max_drawdown
from .risk import RiskGuard
from .strategies import Strategy


@dataclass
class BacktestResult:
    equity: pd.Series
    benchmark: pd.Series
    fills: list[Fill]
    stats: dict = field(default_factory=dict)


def _stats(equity: pd.Series, bench: pd.Series, fills: list[Fill], start_cash: float,
           exposure: float) -> dict:
    days = max((equity.index[-1] - equity.index[0]).days, 1)
    final = float(equity.iloc[-1])
    sells = [f for f in fills if f.side == "SELL"]
    total = final / start_cash - 1
    return {
        "start": equity.index[0].date().isoformat(),
        "end": equity.index[-1].date().isoformat(),
        "final_equity": final,
        "total_return": total,
        "cagr": (final / start_cash) ** (365.25 / days) - 1 if final > 0 else -1.0,
        "max_drawdown": max_drawdown(equity),
        "round_trips": len(sells),
        "win_rate": (sum(f.pnl > 0 for f in sells) / len(sells)) if sells else None,
        "fees": sum(f.fee for f in fills),
        "exposure": exposure,
        "benchmark_return": float(bench.iloc[-1] / start_cash - 1) if len(bench) else None,
        "benchmark_max_drawdown": max_drawdown(bench) if len(bench) else None,
    }


def run_backtest(strategy: Strategy, prices: dict[str, pd.DataFrame], account: AccountConfig,
                 risk: RiskConfig, years: float | None = 3,
                 max_position_pct: float | None = None, start: pd.Timestamp | None = None) -> BacktestResult:
    """years: trailing window ending at the last bar. start: explicit first decision date (overrides years)."""
    if max_position_pct is not None:
        risk = replace(risk, max_position_pct=max_position_pct)
    explicit_start = start
    evals = {s: strategy.evaluate(df) for s, df in prices.items()}
    firsts = [e["score"].first_valid_index() for e in evals.values()]
    if not firsts or any(f is None for f in firsts):
        raise ValueError("Not enough history for every symbol to warm up the strategy")
    start = max(firsts)
    last = max(df.index[-1] for df in prices.values())
    if explicit_start is not None:
        start = max(start, explicit_start)
    elif years:
        start = max(start, last - pd.Timedelta(days=int(years * 365.25)))

    next_open = {s: df["Open"].shift(-1) for s, df in prices.items()}
    dates = sorted({d for df in prices.values() for d in df.index if d >= start})

    broker = PaperBroker(account.starting_cash, account.fee_rate, account.slippage_bps, account.min_order)
    engine = Engine(broker, RiskGuard(risk))
    marks: dict[str, float] = {}
    curve, fills, invested_days, halted_on = {}, [], 0, None

    for d in dates:
        decisions, fill_px = {}, {}
        for s, df in prices.items():
            if d not in df.index:
                continue
            marks[s] = float(df.at[d, "Close"])
            dec = decision_at(strategy, s, evals[s], d)
            if dec:
                decisions[s] = dec
            nxt = next_open[s].get(d)
            if nxt is not None and not pd.isna(nxt):
                fill_px[s] = float(nxt)
        res = engine.step(d.date().isoformat(), decisions, marks, fill_px)
        fills.extend(res.fills)
        if halted_on is None and engine.risk.state.halted:
            halted_on = d.date().isoformat()
        curve[d] = broker.equity(marks)
        invested_days += bool(broker.positions)

    equity = pd.Series(curve).sort_index()
    # Benchmark: split starting cash equally across symbols on day one and hold.
    closes = pd.DataFrame({s: df["Close"] for s, df in prices.items()}).sort_index().ffill()
    closes = closes[closes.index >= start].dropna(axis=1, how="any")
    bench = (closes / closes.iloc[0]).mean(axis=1) * account.starting_cash
    bench = bench.reindex(equity.index).ffill()

    stats = _stats(equity, bench, fills, account.starting_cash, invested_days / len(dates))
    stats["halted_on"] = halted_on
    stats["halt_reason"] = engine.risk.state.halt_reason
    return BacktestResult(equity, bench, fills, stats)
