"""Rule-based Strategies.

A Strategy turns an OHLCV frame into one row per bar with a `score`, a `signal`
and the factor values behind it. All columns are backward-looking, so the row
at bar t is identical whether or not later bars exist (tested). The engine
uses the same rows for backtests and paper trading.

Signals: BUY = want to hold, SELL = want to be flat, HOLD = keep current state.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

import numpy as np
import pandas as pd

from . import indicators as ind

BUY, SELL, HOLD = "BUY", "SELL", "HOLD"


class Strategy(Protocol):
    name: str

    def evaluate(self, df: pd.DataFrame) -> pd.DataFrame: ...

    def explain(self, row: pd.Series) -> list[str]: ...


def _signals(score: pd.Series, buy_th: float, sell_th: float) -> pd.Series:
    sig = pd.Series(HOLD, index=score.index, dtype=object)
    sig[score >= buy_th] = BUY
    sig[score <= sell_th] = SELL
    sig[score.isna()] = HOLD
    return sig


@dataclass
class SmaCross:
    """Placeholder: hold while the fast SMA is above the slow SMA."""

    fast: int = 20
    slow: int = 50
    name: str = "sma"

    def evaluate(self, df: pd.DataFrame) -> pd.DataFrame:
        close = df["Close"]
        f, s = ind.sma(close, self.fast), ind.sma(close, self.slow)
        gap = f / s - 1
        out = pd.DataFrame({"close": close, "sma_fast": f, "sma_slow": s})
        out["score"] = np.tanh(gap / 0.05)
        out["signal"] = _signals(out["score"], 1e-12, 0.0)
        return out

    def explain(self, row: pd.Series) -> list[str]:
        if pd.isna(row.get("score")):
            return ["Not enough history yet"]
        rel = "above" if row["sma_fast"] > row["sma_slow"] else "below"
        return [f"{self.fast}-day average is {rel} the {self.slow}-day average "
                f"({row['sma_fast'] / row['sma_slow'] - 1:+.1%})"]


@dataclass
class FactorScore:
    """Transparent weighted score of four technical factors, each in [-1, 1].

    - trend:      price vs 50-day vs 200-day averages
    - momentum:   3-month return, squashed with tanh
    - rsi:        penalty when overbought (>70), bonus when oversold (<30)
    - volatility: penalty when 20-day volatility is above its 1-year median
    """

    buy_threshold: float = 0.2
    sell_threshold: float = -0.2
    weights: dict[str, float] = field(
        default_factory=lambda: {"trend": 0.4, "momentum": 0.3, "rsi": 0.1, "volatility": 0.2}
    )
    name: str = "factor"

    def evaluate(self, df: pd.DataFrame) -> pd.DataFrame:
        close = df["Close"]
        sma50, sma200 = ind.sma(close, 50), ind.sma(close, 200)
        up, down = close > sma50, close < sma50
        trend = np.select(
            [up & (sma50 > sma200), up, down & (sma50 < sma200), down], [1.0, 0.5, -1.0, -0.5], 0.0
        )
        trend = pd.Series(trend, index=close.index).where(sma200.notna())

        ret_3m = close.pct_change(63)
        momentum = np.tanh(ret_3m / 0.15)

        rsi = ind.rsi(close, 14)
        rsi_f = pd.Series(
            np.where(rsi > 70, -(rsi - 70) / 30, np.where(rsi < 30, (30 - rsi) / 30, 0.0)),
            index=close.index,
        ).where(rsi.notna())

        vol = ind.volatility(close, 20)
        vol_ratio = vol / vol.rolling(250, min_periods=120).median()
        vol_f = -(vol_ratio - 1).clip(lower=0, upper=1)

        out = pd.DataFrame({
            "close": close, "sma50": sma50, "sma200": sma200, "ret_3m": ret_3m,
            "rsi": rsi, "vol": vol, "vol_ratio": vol_ratio,
            "trend": trend, "momentum": momentum, "rsi_f": rsi_f, "vol_f": vol_f,
        })
        w = self.weights
        out["score"] = (w["trend"] * out["trend"] + w["momentum"] * out["momentum"]
                        + w["rsi"] * out["rsi_f"] + w["volatility"] * out["vol_f"])
        out["signal"] = _signals(out["score"], self.buy_threshold, self.sell_threshold)
        return out

    def explain(self, row: pd.Series) -> list[str]:
        if pd.isna(row.get("score")):
            return ["Not enough history yet (needs ~250 daily bars)"]
        t = row["trend"]
        trend_txt = {1.0: "Strong uptrend: price > 50-day > 200-day average",
                     0.5: "Mild uptrend: price above 50-day average",
                     -0.5: "Mild downtrend: price below 50-day average",
                     -1.0: "Strong downtrend: price < 50-day < 200-day average"}.get(t, "Flat trend")
        out = [trend_txt, f"3-month momentum {row['ret_3m']:+.1%}"]
        r = row["rsi"]
        if r > 70:
            out.append(f"RSI {r:.0f}: overbought, pullback risk")
        elif r < 30:
            out.append(f"RSI {r:.0f}: oversold, bounce potential")
        else:
            out.append(f"RSI {r:.0f}: neutral")
        vr = row["vol_ratio"]
        out.append(f"Volatility {vr:.1f}x its 1-year norm" + (": risk penalty" if vr > 1 else ""))
        return out


def make_strategy(name: str, buy_threshold: float = 0.2, sell_threshold: float = -0.2) -> Strategy:
    if name == "sma":
        return SmaCross()
    if name == "factor":
        return FactorScore(buy_threshold=buy_threshold, sell_threshold=sell_threshold)
    raise ValueError(f"Unknown strategy {name!r} (use 'factor' or 'sma')")
