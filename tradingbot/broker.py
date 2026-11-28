"""Broker seam. PaperBroker simulates fills; a live Broker would implement the same methods."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Protocol


@dataclass
class Position:
    qty: float
    cost: float  # total US$ paid including fees

    @property
    def avg_price(self) -> float:
        return self.cost / self.qty if self.qty else 0.0


@dataclass
class Fill:
    date: str
    symbol: str
    side: str  # BUY / SELL
    qty: float
    price: float  # executed price after slippage
    notional: float
    fee: float
    cash_after: float
    pnl: float = 0.0  # realised, SELL only
    reason: str = ""


class Broker(Protocol):
    cash: float
    positions: dict[str, Position]

    def buy(self, symbol: str, notional: float, price: float, date: str, reason: str = "") -> Fill | None: ...

    def sell(self, symbol: str, price: float, date: str, reason: str = "") -> Fill | None: ...

    def equity(self, prices: dict[str, float]) -> float: ...


@dataclass
class PaperBroker:
    cash: float
    fee_rate: float = 0.001
    slippage_bps: float = 10
    min_order: float = 1.0
    positions: dict[str, Position] = field(default_factory=dict)

    def buy(self, symbol: str, notional: float, price: float, date: str, reason: str = "") -> Fill | None:
        notional = min(notional, self.cash / (1 + self.fee_rate))
        if notional < self.min_order or price <= 0:
            return None
        px = price * (1 + self.slippage_bps / 10_000)
        fee = notional * self.fee_rate
        qty = notional / px
        self.cash -= notional + fee
        pos = self.positions.get(symbol)
        if pos:
            pos.qty += qty
            pos.cost += notional + fee
        else:
            self.positions[symbol] = Position(qty, notional + fee)
        return Fill(date, symbol, "BUY", qty, px, notional, fee, self.cash, reason=reason)

    def sell(self, symbol: str, price: float, date: str, reason: str = "") -> Fill | None:
        pos = self.positions.pop(symbol, None)
        if not pos or price <= 0:
            return None
        px = price * (1 - self.slippage_bps / 10_000)
        gross = pos.qty * px
        fee = gross * self.fee_rate
        self.cash += gross - fee
        return Fill(date, symbol, "SELL", pos.qty, px, gross, fee, self.cash,
                    pnl=gross - fee - pos.cost, reason=reason)

    def equity(self, prices: dict[str, float]) -> float:
        return self.cash + sum(p.qty * prices.get(s, p.avg_price) for s, p in self.positions.items())

    def to_dict(self) -> dict:
        return {"cash": self.cash, "positions": {s: asdict(p) for s, p in self.positions.items()}}

    def load(self, d: dict) -> None:
        self.cash = d["cash"]
        self.positions = {s: Position(**p) for s, p in d.get("positions", {}).items()}
