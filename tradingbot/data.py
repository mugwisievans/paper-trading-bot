"""Price data seam. YahooPrices uses free public data via yfinance (personal use, no account)."""
from __future__ import annotations

from datetime import datetime
from typing import Protocol
from zoneinfo import ZoneInfo

import pandas as pd

COLS = ["Open", "High", "Low", "Close", "Volume"]


def is_crypto(symbol: str) -> bool:
    return symbol.upper().endswith(("-USD", "-USDT"))


def market_today(symbol: str, now: datetime | None = None):
    """Calendar date of the symbol's own market: UTC for crypto, New York for stocks/ETFs."""
    tz = ZoneInfo("UTC") if is_crypto(symbol) else ZoneInfo("America/New_York")
    return (now or datetime.now(tz)).astimezone(tz).date()


class PriceSource(Protocol):
    def history(self, symbols: list[str], days: int) -> dict[str, pd.DataFrame]: ...


class YahooPrices:
    def history(self, symbols: list[str], days: int) -> dict[str, pd.DataFrame]:
        import yfinance as yf

        raw = yf.download(list(symbols), period=f"{days}d", interval="1d", auto_adjust=True,
                          progress=False, group_by="ticker", threads=True)
        out: dict[str, pd.DataFrame] = {}
        for sym in symbols:
            try:
                df = raw[sym] if isinstance(raw.columns, pd.MultiIndex) else raw
            except KeyError:
                continue
            df = df[COLS].dropna(subset=["Close"])
            if df.empty:
                continue
            df.index = pd.to_datetime(df.index).tz_localize(None).normalize()
            out[sym] = df[~df.index.duplicated(keep="last")]
        return out
