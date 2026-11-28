"""Daily Market brief: trends, news, scores, decisions and backtested track record, as Markdown."""
from __future__ import annotations

import math

import pandas as pd

from .backtest import BacktestResult
from .engine import Decision
from .news import NewsSummary, describe
from .paper import LiveView, PaperAccount, PaperRun


def _pct(x) -> str:
    return "n/a" if x is None or (isinstance(x, float) and math.isnan(x)) else f"{x:+.1%}"


def _money(x: float) -> str:
    return f"${x:,.2f}"


def _trend_word(t) -> str:
    return {1.0: "strong up", 0.5: "up", -0.5: "down", -1.0: "strong down"}.get(t, "–")


def build_brief(date: str, strategy_name: str, prices: dict[str, pd.DataFrame], view: LiveView,
                news: dict[str, NewsSummary], per_symbol: dict[str, BacktestResult],
                portfolio: BacktestResult | None, account: PaperAccount | None,
                run: PaperRun | None, years: int, traded: set[str] | None = None,
                gate_report: str | None = None) -> str:
    traded = traded if traded is not None else set(view.decisions)
    L: list[str] = []
    ds = view.decisions
    ranked = sorted(ds.values(), key=lambda d: (-1e9 if math.isnan(d.rank_score) else d.rank_score), reverse=True)
    counts = {k: sum(d.signal == k for d in ds.values()) for k in ("BUY", "HOLD", "SELL")}

    L += [f"# Market brief — {date}", "",
          f"_Simulation only. Strategy: **{strategy_name}**. Not financial advice._", "",
          f"**Signals:** {counts['BUY']} BUY · {counts['HOLD']} HOLD · {counts['SELL']} SELL. "
          f"**Strongest:** " + ", ".join(f"{d.symbol} ({d.rank_score:+.2f})" for d in ranked[:3]
                                         if not math.isnan(d.rank_score)), ""]

    L += ["## Watchlist", "",
          "| Symbol | Price | 1 day | 1 month | Trend | RSI | News | Technical | Final score | Signal |",
          "|---|---:|---:|---:|---|---:|---|---:|---:|---|"]
    for d in ranked:
        df, ev = prices[d.symbol], view.evaluations[d.symbol]
        row = ev.iloc[-1]
        c = df["Close"]
        r1d = c.iloc[-1] / c.iloc[-2] - 1 if len(c) > 1 else None
        r1m = c.iloc[-1] / c.iloc[-22] - 1 if len(c) > 22 else None
        ns = news.get(d.symbol)
        news_txt = describe(ns.score if ns else None) + (f" ({ns.score:+.2f})" if ns and ns.score is not None else "")
        rsi = row.get("rsi", float("nan"))
        sig = d.signal + (" ⚠" if d.note else "") + ("" if d.symbol in traded else " · watch")
        L.append(f"| {d.symbol} | {view.marks[d.symbol]:,.2f} | {_pct(r1d)} | {_pct(r1m)} | "
                 f"{_trend_word(row.get('trend'))} | {'' if pd.isna(rsi) else f'{rsi:.0f}'} | {news_txt} | "
                 f"{d.score:+.2f} | {d.rank_score:+.2f} | {sig} |")
    L += ["", "**Technical** = price-based score that decides BUY (≥ buy threshold) / SELL (≤ sell threshold). "
              "**Final score** blends in news sentiment and sets buy priority; clearly negative news vetoes a buy. "
              "News can't be backtested, so it only affects live decisions. "
              f"**Traded:** {', '.join(sorted(traded))}. Rows marked *watch* are analysed but never traded.", ""]

    if account is not None:
        b = account.broker
        eq = b.equity(view.marks)
        start = account.cfg.account.starting_cash
        L += ["## Paper account", "",
              f"Equity **{_money(eq)}** ({_pct(eq / start - 1)} since start, {_money(start)}) · "
              f"cash {_money(b.cash)} · peak {_money(account.risk.state.peak_equity)} · "
              f"level **{account.level}**" + (" · **KILL SWITCH ON**" if account.stopped else "")
              + (f" · **HALTED: {account.risk.state.halt_reason}**" if account.risk.state.halted else ""), ""]
        if b.positions:
            L += ["| Holding | Qty | Avg cost | Price | Value | P&L |", "|---|---:|---:|---:|---:|---:|"]
            for s, p in b.positions.items():
                px = view.marks.get(s, p.avg_price)
                L.append(f"| {s} | {p.qty:.6f} | {p.avg_price:,.2f} | {px:,.2f} | "
                         f"{_money(p.qty * px)} | {_pct(p.qty * px / p.cost - 1)} |")
            L.append("")
        if run is not None:
            if run.fills:
                L += ["**Today's simulated trades:**", ""]
                L += [f"- {f.side} {f.symbol}: {f.qty:.6f} @ {f.price:,.2f} = {_money(f.notional)} "
                      f"(fee {_money(f.fee)}{'' if f.side == 'BUY' else f', P&L {_money(f.pnl)}'}) — {f.reason}"
                      for f in run.fills]
            else:
                L.append("**Today's simulated trades:** none.")
            for n in run.notes:
                L.append(f"- _{n}_")
            closed = sorted((set(ds) & traded) - set(run.tradable))
            if closed:
                L.append(f"- _Not tradable right now (market closed): {', '.join(closed)}_")
            L.append("")

    if gate_report:
        L += ["## Promotion gate progress", "", "```", gate_report, "```", ""]

    L += [f"## Track record — backtest, last {years} years", "",
          "What this strategy *would have* done with $50 of fake money, including fees and slippage, "
          "each symbol traded alone (loss halt off, to show the strategy itself), compared with simply buying and holding it. "
          "Past results are not a forecast.", "",
          "| Symbol | Strategy | Buy & hold | Strategy worst drop | B&H worst drop | Round trips | Win rate |",
          "|---|---:|---:|---:|---:|---:|---:|"]
    for s, r in sorted(per_symbol.items(), key=lambda kv: kv[1].stats["total_return"], reverse=True):
        st = r.stats
        L.append(f"| {s} | {_pct(st['total_return'])} | {_pct(st['benchmark_return'])} | "
                 f"{_pct(-st['max_drawdown'])} | {_pct(-st['benchmark_max_drawdown'])} | "
                 f"{st['round_trips']} | {f"{st['win_rate']:.0%}" if st['win_rate'] is not None else 'n/a'} |")
    if portfolio is not None:
        st = portfolio.stats
        L += ["", f"**Traded symbols as a portfolio** ({st['start']} → {st['end']}, position cap per config.toml): "
                  f"strategy {_pct(st['total_return'])} (≈{_pct(st['cagr'])}/yr, worst drop {_pct(-st['max_drawdown'])}, "
                  f"fees {_money(st['fees'])}) vs equal-weight buy & hold {_pct(st['benchmark_return'])} "
                  f"(worst drop {_pct(-st['benchmark_max_drawdown'])}). "
                  f"Invested {st['exposure']:.0%} of days."
                  + (f" **Risk halt on {st['halted_on']}** ({st['halt_reason']}): the bot sold everything and "
                     f"stopped, as the limit requires." if st.get("halted_on") else "")]
    L.append("")

    L += ["## Why — per symbol", ""]
    for d in ranked:
        L.append(f"### {d.symbol} — {d.signal} ({d.rank_score:+.2f})")
        L += [f"- {r}" for r in d.reasons]
        if d.note:
            L.append(f"- **{d.note}**")
        ns = news.get(d.symbol)
        if ns and ns.headlines:
            L.append(f"- News ({len(ns.headlines)} headlines, last 7 days, {describe(ns.score)}):")
            for h in ns.headlines[:3]:
                link = f"[{h.title}]({h.url})" if h.url else h.title
                L.append(f"  - {h.sentiment:+.2f} {link} — {h.source}, {h.published:%d %b}")
        L.append("")

    L += ["---", "_Prices: Yahoo Finance via yfinance (unofficial, personal use). "
                 "News sentiment is a word-list score, not a prediction. Simulation only — no real orders._"]
    return "\n".join(L)
