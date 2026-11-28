from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd
import pytest

from tradingbot import indicators as ind
from tradingbot.backtest import run_backtest
from tradingbot.broker import PaperBroker
from tradingbot.config import AccountConfig, Config, RiskConfig
from tradingbot.engine import Decision, Engine, apply_news
from tradingbot.news import Headline, SentimentScorer
from tradingbot.paper import PaperAccount, live_decisions, run_paper_step
from tradingbot.risk import RiskGuard
from tradingbot.strategies import BUY, HOLD, SELL, FactorScore, SmaCross


def frame(closes, start="2023-01-02", freq="D"):
    closes = np.asarray(closes, dtype=float)
    idx = pd.date_range(start, periods=len(closes), freq=freq)
    opens = np.concatenate([[closes[0]], closes[:-1]])
    return pd.DataFrame({"Open": opens, "High": np.maximum(opens, closes) * 1.001,
                         "Low": np.minimum(opens, closes) * 0.999, "Close": closes,
                         "Volume": 1e6}, index=idx)


def random_walk(n=800, seed=1, drift=0.0005):
    rng = np.random.default_rng(seed)
    return 100 * np.exp(np.cumsum(rng.normal(drift, 0.02, n)))


# --- indicators -------------------------------------------------------------

def test_sma_and_rsi_basics():
    s = pd.Series([1, 2, 3, 4, 5], dtype=float)
    assert ind.sma(s, 3).tolist()[2:] == [2.0, 3.0, 4.0]
    rising = pd.Series(np.arange(1, 40, dtype=float))
    assert ind.rsi(rising, 14).iloc[-1] == 100.0
    falling = pd.Series(np.arange(40, 1, -1, dtype=float))
    assert ind.rsi(falling, 14).iloc[-1] == pytest.approx(0.0)


def test_max_drawdown():
    assert ind.max_drawdown(pd.Series([100, 120, 90, 130])) == pytest.approx(0.25)


# --- strategies: no look-ahead ---------------------------------------------

@pytest.mark.parametrize("strategy", [SmaCross(), FactorScore()])
def test_strategy_rows_do_not_depend_on_future_bars(strategy):
    df = frame(random_walk(700))
    full = strategy.evaluate(df)
    cut = 500
    partial = strategy.evaluate(df.iloc[:cut])
    pd.testing.assert_frame_equal(full.iloc[:cut], partial, check_dtype=False)


def test_sma_cross_signals_follow_the_averages():
    closes = np.concatenate([np.full(60, 100.0), np.linspace(100, 150, 60), np.linspace(150, 90, 80)])
    ev = SmaCross().evaluate(frame(closes))
    assert ev["signal"].iloc[:49].eq(HOLD).all()          # warm-up
    assert ev["signal"].iloc[110] == BUY                    # after the rise
    assert ev["signal"].iloc[-1] == SELL                    # after the fall


def test_factor_score_bounds_and_uptrend():
    up = frame(100 * np.exp(np.linspace(0, 1.0, 400)))
    ev = FactorScore().evaluate(up)
    last = ev.iloc[-1]
    assert last["trend"] == 1.0 and last["score"] > 0.35 and last["signal"] == BUY
    assert ev["score"].dropna().between(-1, 1).all()


# --- broker -----------------------------------------------------------------

def test_paper_broker_fees_slippage_and_pnl():
    b = PaperBroker(cash=50, fee_rate=0.001, slippage_bps=10, min_order=1)
    f = b.buy("X", 20, 100.0, "d1")
    assert f.price == pytest.approx(100.1)
    assert f.fee == pytest.approx(0.02)
    assert b.cash == pytest.approx(50 - 20.02)
    s = b.sell("X", 110.0, "d2")
    gross = f.qty * 110 * 0.999
    assert s.pnl == pytest.approx(gross * 0.999 - 20.02)
    assert "X" not in b.positions
    assert b.buy("Y", 0.5, 10, "d3") is None   # below min order


def test_buy_never_spends_more_than_cash():
    b = PaperBroker(cash=10, fee_rate=0.001)
    b.buy("X", 100, 5.0, "d")
    assert b.cash >= -1e-9


# --- risk + engine ----------------------------------------------------------

def test_engine_caps_positions_and_ranks_by_score():
    b = PaperBroker(cash=100, fee_rate=0, slippage_bps=0)
    e = Engine(b, RiskGuard(RiskConfig(max_position_pct=0.25)))
    ds = {s: Decision(s, BUY, sc) for s, sc in [("A", 0.4), ("B", 0.9), ("C", 0.6)]}
    res = e.step("d", ds, {"A": 1, "B": 1, "C": 1}, {"A": 1, "B": 1, "C": 1})
    assert [f.symbol for f in res.fills] == ["B", "C", "A"]
    assert all(f.notional == pytest.approx(25) for f in res.fills)


def test_engine_skips_symbols_without_fill_price():
    b = PaperBroker(cash=100, fee_rate=0, slippage_bps=0)
    e = Engine(b, RiskGuard(RiskConfig()))
    res = e.step("d", {"SPY": Decision("SPY", BUY, 0.9)}, {"SPY": 1.0}, {})
    assert res.fills == [] and not b.positions


def test_drawdown_halt_liquidates_and_stays_halted():
    b = PaperBroker(cash=0, fee_rate=0, slippage_bps=0)
    b.positions["X"] = __import__("tradingbot.broker", fromlist=["Position"]).Position(1.0, 100.0)
    e = Engine(b, RiskGuard(RiskConfig(max_drawdown_pct=0.2)))
    e.step("d1", {}, {"X": 100}, {"X": 100})
    res = e.step("d2", {"X": Decision("X", BUY, 0.9)}, {"X": 75}, {"X": 75})
    assert e.risk.state.halted and not b.positions
    assert any("HALT" in n for n in res.notes)
    res = e.step("d3", {"X": Decision("X", BUY, 0.9)}, {"X": 80}, {"X": 80})
    assert res.fills == []


def test_daily_loss_blocks_new_buys_but_allows_sells():
    from tradingbot.broker import Position
    b = PaperBroker(cash=50, fee_rate=0, slippage_bps=0)
    b.positions["X"] = Position(1.0, 50.0)
    e = Engine(b, RiskGuard(RiskConfig(max_daily_loss_pct=0.05, max_drawdown_pct=0.9)))
    e.step("d1", {}, {"X": 50}, {"X": 50})
    res = e.step("d2", {"X": Decision("X", SELL, -0.5), "Y": Decision("Y", BUY, 0.9)},
                 {"X": 44, "Y": 1}, {"X": 44, "Y": 1})
    assert [f.side for f in res.fills] == ["SELL"]


def test_news_veto_and_blend():
    d = apply_news(Decision("X", BUY, 0.5), -0.6, weight=0.2, veto=-0.5)
    assert d.signal == HOLD and "vetoed" in d.note
    assert d.combined_score == pytest.approx(0.8 * 0.5 + 0.2 * -0.6)
    d2 = apply_news(Decision("X", BUY, 0.5), 0.4, weight=0.2, veto=-0.5)
    assert d2.signal == BUY


# --- backtest ----------------------------------------------------------------

def test_backtest_runs_and_accounts_consistently():
    prices = {"A": frame(random_walk(900, 1)), "B": frame(random_walk(900, 2))}
    r = run_backtest(SmaCross(), prices, AccountConfig(), RiskConfig(max_drawdown_pct=0.99), years=None)
    st = r.stats
    assert st["final_equity"] == pytest.approx(r.equity.iloc[-1])
    assert 0 <= st["max_drawdown"] < 1 and st["round_trips"] > 0
    assert r.benchmark.iloc[0] == pytest.approx(50)
    buys = sum(f.side == "BUY" for f in r.fills)
    assert buys - st["round_trips"] in (0, 1, 2)   # at most one open position per symbol


def test_backtest_fills_at_next_open_not_same_close():
    df = frame(random_walk(400, 3))
    r = run_backtest(SmaCross(), {"A": df}, AccountConfig(slippage_bps=0), RiskConfig(max_drawdown_pct=0.99),
                     years=None, max_position_pct=1.0)
    f = r.fills[0]
    d = pd.Timestamp(f.date)
    nxt = df.index[df.index.get_loc(d) + 1]
    assert f.price == pytest.approx(df.at[nxt, "Open"])


# --- news sentiment ----------------------------------------------------------

def test_sentiment_signs_and_recency_weighting():
    sc = SentimentScorer()
    now = datetime(2026, 11, 12, tzinfo=timezone.utc)
    good = Headline("Shares surge after earnings beat and analyst upgrade", "", now, "t", "")
    bad = Headline("Stock plunges on fraud probe and downgrade", "", now - timedelta(days=4), "t", "")
    old = Headline("Company hacked, shares crash", "", now - timedelta(days=30), "t", "")
    s = sc.summarise("X", [good, bad, old], now=now)
    assert good.sentiment > 0.3 and bad.sentiment < -0.3
    assert len(s.headlines) == 2          # 30-day-old item dropped
    assert s.score > 0                    # fresher good news outweighs older bad news


# --- paper trading -------------------------------------------------------------

def test_paper_step_is_idempotent_per_day_and_persists(tmp_path):
    cfg = Config(root=tmp_path, symbols=("BTC-USD",))
    closes = 100 * np.exp(np.linspace(0, 1.0, 400))
    today = datetime(2026, 11, 12, 15, tzinfo=timezone.utc)
    df = frame(closes, start=(today - timedelta(days=399)).date().isoformat())
    prices = {"BTC-USD": df}
    strat = FactorScore()
    acct = PaperAccount(cfg)
    view = live_decisions(cfg, strat, prices, None, today)
    assert view.fill_prices == {"BTC-USD": df["Close"].iloc[-1]}
    run = run_paper_step(cfg, acct, view, today)
    assert [f.side for f in run.fills] == ["BUY"]
    again = run_paper_step(cfg, PaperAccount(cfg), view, today)
    assert again.skipped and again.fills == []
    reloaded = PaperAccount(cfg)
    assert "BTC-USD" in reloaded.broker.positions
    rows = (tmp_path / "state" / "journal.csv").read_text().strip().splitlines()
    assert len(rows) == 2 and ",BUY," in rows[1]   # header + one fill


def test_stocks_not_tradable_when_market_closed(tmp_path):
    cfg = Config(root=tmp_path, symbols=("SPY",))
    sat = datetime(2026, 11, 14, 15, tzinfo=timezone.utc)   # Saturday
    df = frame(100 * np.exp(np.linspace(0, 1, 400)), freq="B", start="2025-05-27")
    view = live_decisions(cfg, FactorScore(), {"SPY": df}, None, sat)
    assert view.fill_prices == {} and "SPY" in view.decisions


def test_backtest_reports_risk_halt():
    closes = np.concatenate([np.linspace(100, 200, 300), np.full(50, 150.0)])   # sudden 25% crash
    r = run_backtest(SmaCross(), {"A": frame(closes)}, AccountConfig(), RiskConfig(max_drawdown_pct=0.1),
                     years=None, max_position_pct=1.0)
    assert r.stats["halted_on"] is not None and "drawdown" in r.stats["halt_reason"]


def test_telegram_summary_lists_trades_signals_and_warnings(tmp_path):
    from tradingbot.notify import Telegram, summary_text
    cfg = Config(root=tmp_path, symbols=("BTC-USD",))
    today = datetime(2026, 11, 12, 15, tzinfo=timezone.utc)
    df = frame(100 * np.exp(np.linspace(0, 1.0, 400)), start=(today - timedelta(days=399)).date().isoformat())
    acct = PaperAccount(cfg)
    view = live_decisions(cfg, FactorScore(), {"BTC-USD": df}, None, today)
    run = run_paper_step(cfg, acct, view, today)
    text = summary_text("2026-11-12", view, acct, run)
    assert "BUY BTC-USD" in text and "Top BUY: BTC-USD" in text and "Simulation only" in text
    assert len(text) < 4000
    assert Telegram.from_secrets(tmp_path) is None       # no secrets file -> Telegram off
    (tmp_path / "secrets.toml").write_text('[telegram]\ntoken = "x"\nchat_id = ""\n')
    assert Telegram.from_secrets(tmp_path) is None       # chat id missing -> still off


def test_watch_only_symbols_are_scored_but_never_traded(tmp_path):
    cfg = Config(root=tmp_path, symbols=("BTC-USD",), watch_only=("ETH-USD",))
    today = datetime(2026, 11, 12, 15, tzinfo=timezone.utc)
    start = (today - timedelta(days=399)).date().isoformat()
    up = frame(100 * np.exp(np.linspace(0, 1.0, 400)), start=start)
    view = live_decisions(cfg, FactorScore(), {"BTC-USD": up, "ETH-USD": up.copy()}, None, today)
    assert set(view.decisions) == {"BTC-USD", "ETH-USD"}
    assert set(view.fill_prices) == {"BTC-USD"}
    run = run_paper_step(cfg, PaperAccount(cfg), view, today)
    assert [f.symbol for f in run.fills] == ["BTC-USD"]


# --- Gate 2 tooling -----------------------------------------------------------

def _uptrend_account(tmp_path):
    cfg = Config(root=tmp_path, symbols=("BTC-USD",))
    today = datetime(2026, 11, 12, 15, tzinfo=timezone.utc)
    df = frame(100 * np.exp(np.linspace(0, 1.0, 400)), start=(today - timedelta(days=399)).date().isoformat())
    return cfg, today, {"BTC-USD": df}


def test_kill_switch_blocks_all_orders(tmp_path):
    cfg, today, prices = _uptrend_account(tmp_path)
    acct = PaperAccount(cfg)
    acct.stopped, acct.stop_reason = True, "/stop test"
    run = run_paper_step(cfg, acct, live_decisions(cfg, FactorScore(), prices, None, today), today)
    assert run.fills == [] and any("KILL SWITCH" in n for n in run.notes)
    assert PaperAccount(cfg).last_run == "2026-11-12"   # the run still counts as a run


def test_demotion_on_failures_and_floor(tmp_path):
    cfg = Config(root=tmp_path)
    acct = PaperAccount(cfg)
    acct.level = "autonomous"
    assert acct.record_failure() is None and acct.record_failure() is None
    assert "DEMOTED to approve-each" in acct.record_failure()
    assert PaperAccount(cfg).level == "approve-each"
    acct.level = "paper"
    assert "lowest level" in acct.demote("risk halt") and acct.level == "paper"


def test_telegram_commands_only_from_owner(tmp_path, monkeypatch):
    from tradingbot import notify
    cfg = Config(root=tmp_path)
    acct = PaperAccount(cfg)
    tg = notify.Telegram("tok", "42")
    sent = []
    updates = [
        {"update_id": 10, "message": {"chat": {"id": 99}, "text": "/stop"}},      # stranger: ignored
        {"update_id": 11, "message": {"chat": {"id": 42}, "text": "/stop"}},
    ]
    monkeypatch.setattr(notify, "get_updates", lambda t, offset, timeout=0: [u for u in updates if u["update_id"] >= offset])
    monkeypatch.setattr(tg, "send_message", lambda text: sent.append(text))
    notify.handle_commands(acct, tg)
    assert acct.stopped and len(sent) == 1 and "Kill switch ON" in sent[0]
    assert PaperAccount(cfg).tg_offset == 11
    updates.append({"update_id": 12, "message": {"chat": {"id": 42}, "text": "/start"}})
    notify.handle_commands(acct, tg)
    assert not acct.stopped and "resumed" in sent[-1]
    assert len(sent) == 2   # update 11 not re-processed


def test_gate2_fidelity_matches_replayed_backtest(tmp_path):
    from tradingbot.gates import gate2_report
    cfg = Config(root=tmp_path, symbols=("BTC-USD",))
    n_hist, n_period = 400, 60
    closes = np.concatenate([100 * np.exp(np.linspace(0, 1.0, n_hist)),
                             100 * np.exp(1.0) * np.exp(np.linspace(0, -0.35, n_period))])
    d0 = datetime(2026, 9, 1, 15, tzinfo=timezone.utc)
    full = frame(closes, start=(d0 - timedelta(days=n_hist)).date().isoformat())
    acct = PaperAccount(cfg)
    acct.created = (d0 - timedelta(days=1)).replace(hour=23).isoformat(timespec="seconds")
    acct.save()
    strat = FactorScore()
    for i in range(n_period):
        now = d0 + timedelta(days=i)
        sliced = {"BTC-USD": full.iloc[: n_hist + i + 1]}      # day i's bar is the forming bar
        run_paper_step(cfg, acct, live_decisions(cfg, strat, sliced, None, now), now)
    rep = gate2_report(PaperAccount(cfg), strat, {"BTC-USD": full}, now=d0 + timedelta(days=n_period - 1))
    assert rep.round_trips >= 1
    assert rep.trade_match == 1.0, (rep.paper_only, rep.backtest_only)
    assert rep.missed_runs == []
    assert abs(rep.equity_gap) < 0.05
    names = {c.name: c.passed for c in rep.checks}
    assert names["Fidelity: trades"] and names["Reliability"] and names["Paper period"]   # 60 days > 8 weeks
