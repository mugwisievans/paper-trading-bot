"""Risk limits: hard caps the bot cannot exceed."""
from __future__ import annotations

from dataclasses import asdict, dataclass

from .config import RiskConfig


@dataclass
class RiskState:
    peak_equity: float = 0.0
    last_equity: float = 0.0
    halted: bool = False
    halt_reason: str = ""


class RiskGuard:
    def __init__(self, limits: RiskConfig, state: RiskState | None = None):
        self.limits = limits
        self.state = state or RiskState()
        self.buys_blocked = False
        self.block_reason = ""

    def check(self, equity: float) -> None:
        """Call once per step with marked-to-market equity, before any orders."""
        s, lim = self.state, self.limits
        s.peak_equity = max(s.peak_equity, equity)
        drawdown = 1 - equity / s.peak_equity if s.peak_equity else 0.0
        if not s.halted and drawdown >= lim.max_drawdown_pct:
            s.halted = True
            s.halt_reason = f"drawdown {drawdown:.1%} >= {lim.max_drawdown_pct:.0%} limit"
        daily = 1 - equity / s.last_equity if s.last_equity else 0.0
        self.buys_blocked = daily >= lim.max_daily_loss_pct
        self.block_reason = f"down {daily:.1%} since last run" if self.buys_blocked else ""
        s.last_equity = equity

    def max_position_value(self, equity: float) -> float:
        return equity * self.limits.max_position_pct

    def reset_halt(self, equity: float) -> None:
        self.state = RiskState(peak_equity=equity, last_equity=equity)

    def to_dict(self) -> dict:
        return asdict(self.state)
