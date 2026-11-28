"""Command line: python -m tradingbot <command>.

  daily     fetch prices + news, paper-trade one step, write today's Market brief
  brief     same analysis and brief, but place no paper trades
  backtest  replay history for the watchlist (no news), per symbol and as a portfolio
  status    show the paper account at current prices
  reset     start the paper account over (or just clear a risk halt)
  check     Promotion gate 2 progress: fidelity vs replayed backtest, reliability, round trips
  listen    keep polling Telegram for /stop /start /status (Ctrl+C to quit)
  telegram-setup  find your chat id (send your bot a message first) and save it
  telegram-test   send a test message
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import traceback
import urllib.request
from dataclasses import asdict, replace
from datetime import datetime, timezone

from .backtest import run_backtest
from .brief import build_brief
from .config import load_config
from .data import YahooPrices
from .gates import format_report, gate2_report
from .notify import Telegram, handle_commands, summary_text
from .news import SentimentScorer, YahooNews, gather_news
from .paper import NY, PaperAccount, live_decisions, run_paper_step
from .strategies import make_strategy


def _fetch(cfg, symbols, years):
    days = int(years * 365.25) + 450  # warm-up for 200-day average and 1-year volatility norm
    print(f"Fetching {len(symbols)} symbols, {days} days of daily bars…")
    prices = YahooPrices().history(list(symbols), days)
    missing = sorted(set(symbols) - set(prices))
    if missing:
        print(f"  no data for: {', '.join(missing)}")
    return prices


def _backtests(cfg, strategy, prices, years):
    # Per-symbol runs measure the strategy itself, so the halt/daily-loss limits are off there;
    # the portfolio run uses the real limits from config.toml.
    no_halt = replace(cfg.risk, max_drawdown_pct=1.0, max_daily_loss_pct=1.0)
    per_symbol = {}
    for s, df in prices.items():
        try:
            per_symbol[s] = run_backtest(strategy, {s: df}, cfg.account, no_halt, years, max_position_pct=1.0)
        except ValueError as exc:
            print(f"  backtest skipped for {s}: {exc}")
    try:
        traded = {s: df for s, df in prices.items() if s in cfg.symbols} or prices
        portfolio = run_backtest(strategy, traded, cfg.account, cfg.risk, years)
    except ValueError:
        portfolio = None
    return per_symbol, portfolio


def cmd_analyse(args, place_trades: bool) -> int:
    cfg = load_config()
    strategy = make_strategy(args.strategy or cfg.strategy.name, cfg.strategy.buy_threshold,
                             cfg.strategy.sell_threshold)
    symbols = args.symbols or cfg.all_symbols
    years = args.years or cfg.backtest_years
    now = datetime.now(timezone.utc)
    prices = _fetch(cfg, symbols, years)
    if not prices:
        print("No price data; check your internet connection.")
        return 1

    news = {}
    if cfg.news.enabled and not args.no_news:
        print("Reading news headlines…")
        news = gather_news(list(prices), YahooNews(), SentimentScorer())

    view = live_decisions(cfg, strategy, prices, news, now)
    account = PaperAccount(cfg)
    tg = None if args.no_telegram else Telegram.from_secrets(cfg.root)
    if tg:
        for line in handle_commands(account, tg):   # apply any /stop or /start sent since the last run
            print(f"  {line}")
    run = run_paper_step(cfg, account, view, now, force=args.force) if place_trades else None
    gate = gate2_report(account, strategy, prices, now) if account.level == "paper" else None
    gate_line = gate.one_line() if gate else None

    per_symbol, portfolio = ({}, None) if args.no_backtest else _backtests(cfg, strategy, prices, years)
    date = now.astimezone(NY).date().isoformat()
    md = build_brief(date, strategy.name, prices, view, news, per_symbol, portfolio, account, run, years,
                     traded=set(cfg.symbols), gate_report=format_report(gate) if gate else None)
    cfg.reports_dir.mkdir(exist_ok=True)
    out = cfg.reports_dir / f"brief-{date}.md"
    out.write_text(md, encoding="utf-8")

    print()
    for d in sorted(view.decisions.values(), key=lambda d: d.rank_score if d.rank_score == d.rank_score else -9, reverse=True):
        tag = "" if d.symbol in cfg.symbols else " (watch-only)"
        print(f"  {d.symbol:<8} {d.signal:<4} score {d.rank_score:+.2f}{tag}  {d.note}")
    if run:
        for n in run.notes:
            print(f"  note: {n}")
        for f in run.fills:
            print(f"  PAPER {f.side} {f.symbol} {f.qty:.6f} @ {f.price:,.2f} (${f.notional:,.2f}) — {f.reason}")
        if not run.fills and not run.skipped:
            print("  no paper trades this run")
        print(f"  paper equity ${account.broker.equity(view.marks):,.2f}, cash ${account.broker.cash:,.2f}")
    print(f"\nBrief written to {out}")

    if gate_line:
        print(f"  {gate_line}")
    if tg:
        tg.send_message(summary_text(date, view, account, run, gate_line))
        tg.send_document(out, caption=f"Market brief {date}")
        print("Sent to Telegram.")
    return 0


def cmd_daily(args) -> int:
    """daily, with a Telegram alert if anything goes wrong."""
    try:
        return cmd_analyse(args, place_trades=True)
    except Exception:
        tb = traceback.format_exc()
        print(tb, file=sys.stderr)
        cfg = load_config()
        demote_note = PaperAccount(cfg).record_failure()
        tg = Telegram.from_secrets(cfg.root)
        if tg:
            try:
                tg.send_message("⚠️ Daily trading-sim run failed\n\n" + "\n".join(tb.strip().splitlines()[-6:])
                                + (f"\n\n{demote_note}" if demote_note else ""))
            except Exception as exc:
                print(f"Telegram alert also failed: {exc}", file=sys.stderr)
        return 1


def cmd_telegram_setup(args) -> int:
    cfg = load_config()
    path = cfg.root / "secrets.toml"
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    m = re.search(r'token\s*=\s*"([^"]+)"', text)
    if not m:
        print('Put your bot token in secrets.toml first:\n[telegram]\ntoken = "123:ABC"\nchat_id = ""')
        return 1
    with urllib.request.urlopen(f"https://api.telegram.org/bot{m.group(1)}/getUpdates", timeout=30) as r:
        updates = json.load(r)["result"]
    chats = [u["message"]["chat"] for u in updates
             if "message" in u and u["message"]["chat"]["type"] == "private"]
    if not chats:
        print("No messages found. Open your bot in Telegram, tap Start, send 'hi', then run this again.")
        return 1
    chat = chats[-1]
    line = f'chat_id = "{chat["id"]}"'
    text = re.sub(r'chat_id\s*=\s*"[^"]*"', line, text) if "chat_id" in text else text.rstrip() + f"\n{line}\n"
    path.write_text(text, encoding="utf-8")
    print(f"Saved chat id for {chat.get('first_name', '')} ({chat['id']}).")
    return 0


def cmd_check(args) -> int:
    cfg = load_config()
    account = PaperAccount(cfg)
    strategy = make_strategy(cfg.strategy.name, cfg.strategy.buy_threshold, cfg.strategy.sell_threshold)
    prices = _fetch(cfg, cfg.symbols, 1)
    print(f"Automation level: {account.level} · kill switch {'ON' if account.stopped else 'off'}\n")
    print(format_report(gate2_report(account, strategy, prices)))
    return 0


def cmd_listen(args) -> int:
    cfg = load_config()
    tg = Telegram.from_secrets(cfg.root)
    if not tg:
        print("Telegram not configured; run telegram-setup first.")
        return 1
    print("Listening for /stop /start /status /help … (Ctrl+C to quit)")
    while True:
        try:
            for line in handle_commands(PaperAccount(cfg), tg, timeout=50):
                print(f"  {datetime.now():%H:%M} {line}")
        except KeyboardInterrupt:
            return 0
        except Exception as exc:  # network blip: wait and retry
            print(f"  poll error: {exc}")
            import time as _t
            _t.sleep(30)


def cmd_telegram_test(args) -> int:
    tg = Telegram.from_secrets(load_config().root)
    if not tg:
        print("Telegram not configured; run telegram-setup first.")
        return 1
    tg.send_message("✅ Trading sim connected. You'll get the daily brief here.")
    print("Test message sent.")
    return 0


def cmd_backtest(args) -> int:
    cfg = load_config()
    strategy = make_strategy(args.strategy or cfg.strategy.name, cfg.strategy.buy_threshold,
                             cfg.strategy.sell_threshold)
    years = args.years or cfg.backtest_years
    prices = _fetch(cfg, args.symbols or cfg.symbols, years)
    per_symbol, portfolio = _backtests(cfg, strategy, prices, years)
    print(f"\nStrategy '{strategy.name}', last {years} years, ${cfg.account.starting_cash:.0f} start, "
          f"fee {cfg.account.fee_rate:.2%}, slippage {cfg.account.slippage_bps:.0f} bps\n")
    print("Per symbol (traded alone, risk halt off):")
    print(f"{'Symbol':<9}{'Strategy':>10}{'Buy&hold':>10}{'MaxDD':>8}{'B&H DD':>8}{'Trips':>7}{'Win%':>7}")
    for s, r in sorted(per_symbol.items(), key=lambda kv: kv[1].stats["total_return"], reverse=True):
        st = r.stats
        win = f"{st['win_rate']:.0%}" if st["win_rate"] is not None else "–"
        print(f"{s:<9}{st['total_return']:>+10.1%}{st['benchmark_return']:>+10.1%}"
              f"{-st['max_drawdown']:>+8.1%}{-st['benchmark_max_drawdown']:>+8.1%}{st['round_trips']:>7}{win:>7}")
    if portfolio:
        st = portfolio.stats
        print(f"\nPortfolio {st['start']}→{st['end']}: strategy {st['total_return']:+.1%} "
              f"(CAGR {st['cagr']:+.1%}, max DD {st['max_drawdown']:.1%}, fees ${st['fees']:.2f}, "
              f"invested {st['exposure']:.0%} of days) vs buy&hold {st['benchmark_return']:+.1%} "
              f"(max DD {st['benchmark_max_drawdown']:.1%})")
        if st["halted_on"]:
            print(f"  RISK HALT on {st['halted_on']} ({st['halt_reason']}): sold everything and stopped trading.")
        cfg.reports_dir.mkdir(exist_ok=True)
        path = cfg.reports_dir / f"backtest-{strategy.name}-fills.csv"
        with path.open("w", newline="", encoding="utf-8") as fh:
            rows = [asdict(f) for f in portfolio.fills]
            if rows:
                w = csv.DictWriter(fh, fieldnames=list(rows[0]))
                w.writeheader()
                w.writerows(rows)
        print(f"Portfolio fills written to {path}")
    return 0


def cmd_status(args) -> int:
    cfg = load_config()
    account = PaperAccount(cfg)
    b = account.broker
    prices = YahooPrices().history(list(b.positions), 10) if b.positions else {}
    marks = {s: float(df["Close"].iloc[-1]) for s, df in prices.items()}
    eq = b.equity(marks)
    print(f"Paper account (created {account.created}, last run {account.last_run or 'never'})")
    print(f"  equity ${eq:,.2f} ({eq / cfg.account.starting_cash - 1:+.1%}), cash ${b.cash:,.2f}")
    if account.risk.state.halted:
        print(f"  HALTED: {account.risk.state.halt_reason} — run `reset --halt-only` to resume")
    for s, p in b.positions.items():
        px = marks.get(s, p.avg_price)
        print(f"  {s:<8} qty {p.qty:.6f} avg {p.avg_price:,.2f} now {px:,.2f} P&L {p.qty * px / p.cost - 1:+.1%}")
    return 0


def cmd_reset(args) -> int:
    cfg = load_config()
    account = PaperAccount(cfg)
    if args.halt_only:
        account.risk.reset_halt(account.broker.equity({}))
        account.save()
        print("Risk halt cleared; peak equity reset to current equity.")
        return 0
    if not args.yes:
        print("This deletes the paper account state (journal.csv is kept). Re-run with --yes.")
        return 1
    account.reset()
    print(f"Paper account reset to ${cfg.account.starting_cash:.2f}.")
    return 0


def main(argv=None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(prog="tradingbot", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("daily", "brief", "backtest"):
        sp = sub.add_parser(name)
        sp.add_argument("--strategy", choices=["factor", "sma"])
        sp.add_argument("--symbols", nargs="+")
        sp.add_argument("--years", type=int)
        if name != "backtest":
            sp.add_argument("--no-news", action="store_true")
            sp.add_argument("--no-backtest", action="store_true")
            sp.add_argument("--force", action="store_true", help="run again even if already ran today")
            sp.add_argument("--no-telegram", action="store_true")
    sub.add_parser("status")
    sub.add_parser("check")
    sub.add_parser("listen")
    sub.add_parser("telegram-setup")
    sub.add_parser("telegram-test")
    rp = sub.add_parser("reset")
    rp.add_argument("--halt-only", action="store_true")
    rp.add_argument("--yes", action="store_true")
    args = p.parse_args(argv)
    if args.cmd == "daily":
        return cmd_daily(args)
    if args.cmd == "check":
        return cmd_check(args)
    if args.cmd == "listen":
        return cmd_listen(args)
    if args.cmd == "telegram-setup":
        return cmd_telegram_setup(args)
    if args.cmd == "telegram-test":
        return cmd_telegram_test(args)
    if args.cmd == "brief":
        return cmd_analyse(args, place_trades=False)
    if args.cmd == "backtest":
        return cmd_backtest(args)
    if args.cmd == "status":
        return cmd_status(args)
    return cmd_reset(args)


if __name__ == "__main__":
    raise SystemExit(main())
