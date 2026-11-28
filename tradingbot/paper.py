"""Paper trading: one daily step against live public prices, with saved state.

State lives in state/paper_account.json. Every fill is appended to
state/journal.csv (the tax/trade journal) and every run to state/equity.csv.
"""
from __future__ import annotations

import csv
import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, time, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

from .broker import Fill, PaperBroker
from .config import Config
from .data import is_crypto, market_today
from .engine import Decision, Engine, apply_news, decision_at
from .news import NewsSummary
from .risk import RiskGuard, RiskState
from .strategies import Strategy

NY = ZoneInfo("America/New_York")
LEVELS = ("paper", "approve-each", "autonomous")   # Automation levels, lowest first
FAILURES_TO_DEMOTE = 3
JOURNAL_FIELDS = ["run_at_utc", "mode", "date", "symbol", "side", "qty", "price", "notional",
                  "fee", "pnl", "cash_after", "reason"]


def stock_market_open(now: datetime) -> bool:
    t = now.astimezone(NY)
    return t.weekday() < 5 and time(9, 30) <= t.time() < time(16, 0)


@dataclass
class PaperRun:
    run_date: str
    decisions: dict[str, Decision] = field(default_factory=dict)
    fills: list[Fill] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    equity: float = 0.0
    tradable: list[str] = field(default_factory=list)
    skipped: bool = False


class PaperAccount:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.path: Path = cfg.state_dir / "paper_account.json"
        a = cfg.account
        self.broker = PaperBroker(a.starting_cash, a.fee_rate, a.slippage_bps, a.min_order)
        self.risk = RiskGuard(cfg.risk)
        self.last_run: str | None = None
        self.created: str = datetime.now(timezone.utc).isoformat(timespec="seconds")
        self.level: str = "paper"
        self.stopped: bool = False          # Kill switch (/stop): no orders at all until /start
        self.stop_reason: str = ""
        self.failures: int = 0              # consecutive failed daily runs
        self.tg_offset: int = 0             # last Telegram update processed
        if self.path.exists():
            d = json.loads(self.path.read_text(encoding="utf-8"))
            self.broker.load(d["broker"])
            self.risk.state = RiskState(**d["risk"])
            self.last_run = d.get("last_run")
            self.created = d.get("created", self.created)
            self.level = d.get("level", "paper")
            self.stopped = d.get("stopped", False)
            self.stop_reason = d.get("stop_reason", "")
            self.failures = d.get("failures", 0)
            self.tg_offset = d.get("tg_offset", 0)

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps({
            "created": self.created, "last_run": self.last_run, "level": self.level,
            "stopped": self.stopped, "stop_reason": self.stop_reason, "failures": self.failures,
            "tg_offset": self.tg_offset,
            "broker": self.broker.to_dict(), "risk": self.risk.to_dict(),
        }, indent=2), encoding="utf-8")

    def demote(self, reason: str) -> str:
        """Drop one Automation level. Paper is the floor."""
        i = LEVELS.index(self.level)
        if i == 0:
            return f"Demotion trigger ({reason}); already at the lowest level (paper)."
        self.level = LEVELS[i - 1]
        return f"DEMOTED to {self.level} ({reason}). Re-pass the Promotion gate to climb back."

    def record_failure(self) -> str | None:
        self.failures += 1
        msg = None
        if self.failures == FAILURES_TO_DEMOTE:
            msg = self.demote(f"{FAILURES_TO_DEMOTE} failed runs in a row")
        self.save()
        return msg

    def reset(self) -> None:
        self.path.unlink(missing_ok=True)
        self.__init__(self.cfg)


def append_csv(path: Path, fields: list[str], rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    new = not path.exists()
    with path.open("a", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
        if new:
            w.writeheader()
        w.writerows(rows)


@dataclass
class LiveView:
    decisions: dict[str, Decision]
    evaluations: dict[str, pd.DataFrame]   # strategy rows on completed bars
    marks: dict[str, float]                # latest price per symbol
    fill_prices: dict[str, float]          # only symbols whose market is open now


def live_decisions(cfg: Config, strategy: Strategy, prices: dict[str, pd.DataFrame],
                   news: dict[str, NewsSummary] | None, now: datetime) -> LiveView:
    """Decide on the last *completed* bar; trade at the latest quote if the market is open."""
    view = LiveView({}, {}, {}, {})
    for sym, df in prices.items():
        view.marks[sym] = float(df["Close"].iloc[-1])
        open_now = is_crypto(sym) or stock_market_open(now)
        has_today = df.index[-1].date() == market_today(sym, now)
        if has_today and open_now:
            completed = df.iloc[:-1]           # today's bar is still forming
            if sym in cfg.symbols:             # watch-only symbols are never traded
                view.fill_prices[sym] = view.marks[sym]
        else:
            completed = df
        ev = strategy.evaluate(completed)
        view.evaluations[sym] = ev
        d = decision_at(strategy, sym, ev, ev.index[-1])
        if d is None:
            continue
        ns = news.get(sym) if news else None
        if ns is not None:
            d = apply_news(d, ns.score, cfg.news.weight, cfg.news.veto)
        view.decisions[sym] = d
    return view


def run_paper_step(cfg: Config, account: PaperAccount, view: LiveView,
                   now: datetime | None = None, force: bool = False) -> PaperRun:
    now = now or datetime.now(timezone.utc)
    run = PaperRun(run_date=now.astimezone(NY).date().isoformat(), decisions=view.decisions,
                   tradable=sorted(view.fill_prices))
    if account.last_run == run.run_date and not force:
        run.skipped = True
        run.equity = account.broker.equity(view.marks)
        run.notes.append(f"Already ran on {run.run_date}; no new orders (use --force to run again)")
        return run

    marks = view.marks
    if account.stopped:
        run.notes.append(f"KILL SWITCH ON ({account.stop_reason}): no orders. Send /start to resume.")
    else:
        engine = Engine(account.broker, account.risk)
        res = engine.step(run.run_date, view.decisions, marks, view.fill_prices)
        run.fills, run.notes = res.fills, run.notes + res.notes
        if any(n.startswith("HALT") for n in res.notes):
            run.notes.append(account.demote("risk halt"))
    run.equity = account.broker.equity(marks)
    account.last_run = run.run_date
    account.failures = 0
    account.save()

    stamp = now.isoformat(timespec="seconds")
    append_csv(cfg.state_dir / "journal.csv", JOURNAL_FIELDS,
               [{"run_at_utc": stamp, "mode": "paper", **asdict(f)} for f in run.fills])
    append_csv(cfg.state_dir / "equity.csv", ["run_at_utc", "date", "equity", "cash", "positions"],
               [{"run_at_utc": stamp, "date": run.run_date, "equity": round(run.equity, 4),
                 "cash": round(account.broker.cash, 4), "positions": ";".join(account.broker.positions)}])
    return run
