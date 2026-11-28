# Glossary

**Strategy**: A fixed, rule-based set of conditions that decides when to enter a position, when to exit, and how large the position is. Contains no discretionary judgement and no learned (ML) prediction.

**Market**: The asset class and venue traded, e.g. crypto spot on one exchange. One per bot version.

**Broker**: The company holding the account and executing orders (an exchange counts as a broker here).

**Backtest**: Running a Strategy over historical price data, with fees and slippage, to estimate how it would have performed.

**Paper trading**: Running a Strategy against live market data with simulated money; no real orders.

**Live trading**: Running a Strategy with real money and real orders.

**Automation level**: How much the bot does without the human:
- *Signals*: the bot alerts; the human places the trade.
- *Approve-each*: the bot proposes an order; the human confirms.
- *Autonomous*: the bot places orders on its own within Risk limits.

**Promotion gate**: The written, measurable criteria a Strategy must meet to move from Backtest → Paper trading → Live trading, or up an Automation level.

**Risk limits**: Hard caps the bot cannot exceed: max position size at entry, max loss since the last run (blocks new buys), max total drawdown (triggers a Risk halt).

**Starting capital**: The real money first committed to Live trading — US$50.

**Watchlist**: The set of symbols the bot analyses every day. It has two parts: *traded* symbols, which the Strategy may hold, and *watch-only* symbols, which are scored and explained but never traded.

**Technical score**: A Strategy's price-based number from −1 to +1 for one symbol on one bar. Crossing the buy or sell threshold produces the BUY or SELL signal.

**News sentiment**: A recency-weighted average tone of a symbol's recent headlines, from −1 to +1. It nudges live decisions and can veto a buy. It is never part of a Backtest.

**Final score**: The Technical score blended with News sentiment. It sets which BUY signals are filled first.

**Market brief**: The daily report: Watchlist scores and signals, the reasons behind them, headlines, the Paper trading account, and the Backtest track record.

**Risk halt**: The state entered when a Risk limit on total drawdown is breached. The bot sells everything and places no orders until a human clears it.

**Trade journal**: The append-only record of every fill (date, symbol, side, quantity, price, fee, realised P&L), kept for evaluation and tax.

**Benchmark**: What a Strategy is judged against: equal-weight buy-and-hold of the same traded symbols, bought on the first day and never rebalanced.

**In-sample / Out-of-sample**: The history used to *choose* a Strategy or its settings, and the later history held back to *check* that choice. Only out-of-sample results count as evidence.

**Demotion**: Automatically dropping the bot one Automation level (Autonomous → Approve-each → Paper trading) after a Risk halt or repeated failed runs. Climbing back needs the Promotion gate passed again.

**Kill switch**: A human command that stops all trading immediately, at any Automation level, until the human resumes it.

**Fidelity**: How closely Paper or Live trading matches a Backtest replayed over the same period: same trades on the same days, and similar equity.
