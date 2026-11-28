"""Load config.toml into typed settings."""
from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class AccountConfig:
    starting_cash: float = 50.0
    fee_rate: float = 0.001
    slippage_bps: float = 10
    min_order: float = 1.0


@dataclass(frozen=True)
class RiskConfig:
    max_position_pct: float = 0.25
    max_daily_loss_pct: float = 0.05
    max_drawdown_pct: float = 0.30


@dataclass(frozen=True)
class StrategyConfig:
    name: str = "factor"
    buy_threshold: float = 0.2
    sell_threshold: float = -0.2


@dataclass(frozen=True)
class NewsConfig:
    enabled: bool = True
    weight: float = 0.2
    veto: float = -0.5


@dataclass(frozen=True)
class Config:
    account: AccountConfig = field(default_factory=AccountConfig)
    risk: RiskConfig = field(default_factory=RiskConfig)
    symbols: tuple[str, ...] = ("SPY", "QQQ", "GLD", "BTC-USD")   # traded
    watch_only: tuple[str, ...] = ()                              # analysed, never traded
    strategy: StrategyConfig = field(default_factory=StrategyConfig)
    news: NewsConfig = field(default_factory=NewsConfig)
    backtest_years: int = 3
    root: Path = ROOT

    @property
    def all_symbols(self) -> tuple[str, ...]:
        return self.symbols + tuple(s for s in self.watch_only if s not in self.symbols)

    @property
    def state_dir(self) -> Path:
        return self.root / "state"

    @property
    def reports_dir(self) -> Path:
        return self.root / "reports"


def load_config(path: Path | None = None) -> Config:
    path = path or ROOT / "config.toml"
    raw = tomllib.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    return Config(
        account=AccountConfig(**raw.get("account", {})),
        risk=RiskConfig(**raw.get("risk", {})),
        symbols=tuple(raw.get("watchlist", {}).get("symbols", Config.symbols)),
        watch_only=tuple(raw.get("watchlist", {}).get("watch_only", ())),
        strategy=StrategyConfig(**raw.get("strategy", {})),
        news=NewsConfig(**raw.get("news", {})),
        backtest_years=int(raw.get("backtest", {}).get("years", 3)),
        root=path.parent,
    )
