"""One trading step, shared by backtests and paper trading.

Given each symbol's Decision for a bar, the engine applies Risk limits, sells
what should be flat, then buys the highest-scoring BUY signals within the
position cap. Backtest and paper differ only in where prices come from.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

from .broker import Broker, Fill
from .risk import RiskGuard
from .strategies import BUY, HOLD, SELL, Strategy


@dataclass
class Decision:
    symbol: str
    signal: str
    score: float
    reasons: list[str] = field(default_factory=list)
    news_score: float | None = None
    combined_score: float | None = None
    note: str = ""

    @property
    def rank_score(self) -> float:
        return self.combined_score if self.combined_score is not None else self.score


def decision_at(strategy: Strategy, symbol: str, evaluated: pd.DataFrame, date) -> Decision | None:
    if date not in evaluated.index:
        return None
    row = evaluated.loc[date]
    score = row["score"]
    if pd.isna(score):
        return Decision(symbol, HOLD, float("nan"), strategy.explain(row))
    return Decision(symbol, row["signal"], float(score), strategy.explain(row))


def apply_news(d: Decision, news_score: float | None, weight: float, veto: float) -> Decision:
    """News can't be backtested (no free headline history), so it only adjusts live decisions:
    it blends into the ranking score and vetoes new buys when clearly negative."""
    if news_score is None or pd.isna(d.score):
        return d
    d.news_score = news_score
    d.combined_score = (1 - weight) * d.score + weight * news_score
    if d.signal == BUY and news_score <= veto:
        d.signal = HOLD
        d.note = f"buy vetoed: news sentiment {news_score:+.2f} <= {veto:+.2f}"
    return d


@dataclass
class StepResult:
    fills: list[Fill]
    equity_before: float
    notes: list[str]


class Engine:
    def __init__(self, broker: Broker, risk: RiskGuard):
        self.broker = broker
        self.risk = risk

    def step(self, date: str, decisions: dict[str, Decision],
             marks: dict[str, float], fill_prices: dict[str, float]) -> StepResult:
        """marks: latest known price per symbol (for equity); fill_prices: where orders execute.
        Symbols missing from fill_prices are not tradable this step (e.g. stock market closed)."""
        b, notes, fills = self.broker, [], []
        equity = b.equity(marks)
        was_halted = self.risk.state.halted
        self.risk.check(equity)

        if self.risk.state.halted:
            if not was_halted:
                notes.append(f"HALT: {self.risk.state.halt_reason}; liquidating")
            for sym in list(b.positions):
                if sym in fill_prices:
                    f = b.sell(sym, fill_prices[sym], date, reason="risk halt")
                    fills.append(f) if f else None
            return StepResult(fills, equity, notes)

        for sym in list(b.positions):
            d = decisions.get(sym)
            if d and d.signal == SELL and sym in fill_prices:
                f = b.sell(sym, fill_prices[sym], date, reason=f"signal SELL (score {d.score:+.2f})")
                fills.append(f) if f else None

        if self.risk.buys_blocked:
            notes.append(f"New buys blocked: {self.risk.block_reason}")
            return StepResult(fills, equity, notes)

        cap = self.risk.max_position_value(equity)
        candidates = sorted(
            (d for d in decisions.values()
             if d.signal == BUY and d.symbol not in b.positions and d.symbol in fill_prices),
            key=lambda d: d.rank_score, reverse=True,
        )
        for d in candidates:
            f = b.buy(d.symbol, cap, fill_prices[d.symbol], date,
                      reason=f"signal BUY (score {d.rank_score:+.2f})")
            if f:
                fills.append(f)
        return StepResult(fills, equity, notes)
