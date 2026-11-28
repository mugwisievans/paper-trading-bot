"""Promotion gate 2 (Paper -> Live Approve-each): measurable checks.

Fidelity replays a backtest over the paper period and compares trades. The
backtest decides on bar t and fills on the next bar, so each backtest fill is
dated by the bar it executes on, which is the day the paper bot trades.
Expected sources of mismatch: news vetoes (live only) and missed or late runs.
"""
from __future__ import annotations

import csv
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone

import pandas as pd

from .backtest import run_backtest
from .paper import NY, PaperAccount
from .strategies import Strategy

MIN_WEEKS, MIN_ROUND_TRIPS, MAX_MISSED, MIN_MATCH, MAX_EQUITY_GAP = 8, 3, 2, 0.90, 0.05
RUN_TIME = time(10, 30)  # scheduled 10:00 New York; allow 30 minutes before counting a run as missed


@dataclass
class Check:
    name: str
    passed: bool
    detail: str


@dataclass
class Gate2Report:
    period_start: date
    weeks: float
    round_trips: int
    missed_runs: list[date]
    trade_match: float
    equity_gap: float | None
    halted: bool
    paper_only: list[tuple] = field(default_factory=list)
    backtest_only: list[tuple] = field(default_factory=list)
    checks: list[Check] = field(default_factory=list)

    @property
    def automatic_passed(self) -> bool:
        return all(c.passed for c in self.checks)

    def one_line(self) -> str:
        gap = "n/a" if self.equity_gap is None else f"{self.equity_gap:+.1%}"
        return (f"Gate 2: week {self.weeks:.1f}/{MIN_WEEKS} · {self.round_trips}/{MIN_ROUND_TRIPS} round trips · "
                f"{len(self.missed_runs)} missed runs (max {MAX_MISSED}) · trade match {self.trade_match:.0%} · "
                f"equity gap {gap} · {'HALT' if self.halted else 'no halt'}")


def _read_journal(account: PaperAccount) -> list[dict]:
    path = account.cfg.state_dir / "journal.csv"
    if not path.exists():
        return []
    with path.open(encoding="utf-8") as fh:
        return [r for r in csv.DictReader(fh) if r["mode"] == "paper" and r["run_at_utc"] >= account.created]


def _run_dates(account: PaperAccount) -> set[date]:
    path = account.cfg.state_dir / "equity.csv"
    if not path.exists():
        return set()
    with path.open(encoding="utf-8") as fh:
        return {date.fromisoformat(r["date"]) for r in csv.DictReader(fh) if r["run_at_utc"] >= account.created}


def expected_run_dates(start: date, now: datetime) -> list[date]:
    """Every calendar day after the account was created, up to today if today's run time has passed."""
    local = now.astimezone(NY)
    last = local.date() if local.time() >= RUN_TIME else local.date() - timedelta(days=1)
    d, out = start + timedelta(days=1), []
    while d <= last:
        out.append(d)
        d += timedelta(days=1)
    return out


def gate2_report(account: PaperAccount, strategy: Strategy, prices: dict[str, pd.DataFrame],
                 now: datetime | None = None) -> Gate2Report:
    now = now or datetime.now(timezone.utc)
    cfg = account.cfg
    created = datetime.fromisoformat(account.created)
    start = created.astimezone(NY).date()

    journal = _read_journal(account)
    paper = {(date.fromisoformat(r["date"]), r["symbol"], r["side"]) for r in journal}
    round_trips = sum(r["side"] == "SELL" for r in journal)
    halted = account.risk.state.halted or any(r["reason"] == "risk halt" for r in journal)

    traded = {s: df for s, df in prices.items() if s in cfg.symbols}
    backtest, eq_gap = set(), None
    if traded:
        try:
            r = run_backtest(strategy, traded, cfg.account, cfg.risk, years=None, start=pd.Timestamp(start))
            for f in r.fills:
                idx = traded[f.symbol].index
                pos = idx.searchsorted(pd.Timestamp(f.date), side="right")
                if pos < len(idx):
                    backtest.add((idx[pos].date(), f.symbol, f.side))
            marks = {s: float(df["Close"].iloc[-1]) for s, df in traded.items()}
            bt_eq = float(r.equity.iloc[-1]) if len(r.equity) else cfg.account.starting_cash
            eq_gap = account.broker.equity(marks) / bt_eq - 1
        except ValueError:
            pass
    today = now.astimezone(NY).date()
    backtest = {t for t in backtest if t[0] <= today}

    union = paper | backtest
    match = len(paper & backtest) / len(union) if union else 1.0
    missed = sorted(set(expected_run_dates(start, now)) - _run_dates(account))
    weeks = (now - created).total_seconds() / (7 * 86400)

    rep = Gate2Report(start, weeks, round_trips, missed, match, eq_gap, halted,
                      sorted(paper - backtest), sorted(backtest - paper))
    rep.checks = [
        Check("Paper period", weeks >= MIN_WEEKS, f"{weeks:.1f} of {MIN_WEEKS} weeks"),
        Check("Round trips", round_trips >= MIN_ROUND_TRIPS, f"{round_trips} of {MIN_ROUND_TRIPS}"),
        Check("Reliability", len(missed) <= MAX_MISSED,
              f"{len(missed)} missed runs (max {MAX_MISSED})" + (f": {', '.join(map(str, missed[-5:]))}" if missed else "")),
        Check("Fidelity: trades", match >= MIN_MATCH, f"{match:.0%} of trades match the replayed backtest (min {MIN_MATCH:.0%})"),
        Check("Fidelity: equity", eq_gap is not None and abs(eq_gap) <= MAX_EQUITY_GAP,
              "n/a" if eq_gap is None else f"paper vs backtest equity {eq_gap:+.1%} (max ±{MAX_EQUITY_GAP:.0%})"),
        Check("No risk halt", not halted, "halt occurred" if halted else "none"),
    ]
    return rep


MANUAL_CHECKS = (
    "You can explain every paper trade from the Market brief",
    "Broker chosen, account opened and funded by ACH",
    "Visa check done (international student adviser / immigration attorney) if on F-1, J-1 or H-1B",
)


def format_report(rep: Gate2Report) -> str:
    L = [f"Promotion gate 2 — paper since {rep.period_start}", ""]
    L += [f"  [{'PASS' if c.passed else '....'}] {c.name}: {c.detail}" for c in rep.checks]
    L += [f"  [ you] {m}" for m in MANUAL_CHECKS]
    if rep.paper_only or rep.backtest_only:
        L.append("")
        L += [f"  paper only:    {d} {s} {side}" for d, s, side in rep.paper_only]
        L += [f"  backtest only: {d} {s} {side}" for d, s, side in rep.backtest_only]
        L.append("  (common causes: a news veto, a missed or late run, or a stock run outside market hours)")
    L += ["", "  Automatic checks: " + ("ALL PASSED" if rep.automatic_passed else "not yet")]
    return "\n".join(L)
