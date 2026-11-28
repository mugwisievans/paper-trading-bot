# Promotion gates and Risk limits

## Question

What measurable criteria move the Strategy from Backtest → Paper trading → Live trading, and up each Automation level (Signals → Approve-each → Autonomous)? E.g. minimum backtest period and trade count, out-of-sample result vs benchmark after fees, max drawdown, minimum paper-trading duration and agreement with backtest. And what are the hard Risk limits on the US$50 account (max loss per day, max total drawdown before halt, max position size), given the Broker's minimum order size and fees?

## Answer

Decided on 2026-11-12, before any paper results existed, so the rules can't be bent to fit them. The backtest shows about 17 round trips a year, so short paper periods can't measure profit. The gates test reliability, fidelity and understanding; the profit evidence is the out-of-sample backtest.

**Gate 1: Backtest → Paper trading. PASSED 2026-11-12.** Out-of-sample (2023-11 → 2026-11), the strategy needs a worst drop below the Benchmark's and a Sharpe at least the Benchmark's. Result: 13% vs 18% worst drop, Sharpe 1.23 vs 1.11. See [experiments/compare_strategies.out.txt](../experiments/compare_strategies.out.txt).

**Gate 2: Paper → Live, Approve-each, US$50.** All of the following are required:
1. At least 8 weeks of paper trading **and** at least 3 completed round trips. If the bot sits in cash, the period extends.
2. Reliability: at most 2 missed scheduled runs in the period, and no unexplained crashes.
3. Fidelity: a backtest replayed over the same period makes the same trades on at least 90% of days, with final equity within 5% of the paper equity. This needs a `check` command.
4. No Risk halt during the period.
5. The operator can explain every paper trade from the Market brief.
6. Practical steps done: Broker chosen, account opened and funded.

Profit is deliberately **not** a Gate 2 criterion.

**Gate 3: Approve-each → Autonomous.** All required:
- at least 3 months live with Approve-each;
- at least 6 executed trades;
- real fills within 0.5% of the bot's quote;
- the operator approved at least 90% of proposals unchanged;
- no Risk halt and no operational incidents.

**Demotion**: a Risk halt, or 3 consecutive failed runs, drops the bot one Automation level automatically: Autonomous → Approve-each → Paper. Climbing back needs the gate passed again.

**Live Risk limits (US$50)**:
- At most 25% (US$12.50) per holding at entry; skip the trade if it's below the Broker's minimum order.
- Down 5% or more since the last run: no new buys.
- 30% below peak (about US$15): sell everything, Risk halt, demote to Paper.
- No top-ups for the first 3 months live, and never to recover losses.
- Broker API key can trade but has no withdrawal permission.

**Kill switch**: Telegram `/stop` halts the bot immediately at any level and `/start` resumes it. It must be built before Gate 2.
