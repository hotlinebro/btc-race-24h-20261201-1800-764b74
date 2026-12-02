# btc-race-24h-20261201-1800

[![make.fun · btc-race-24h-20261201-1800](https://make.fun/badge/btc-race-24h-20261201-1800.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800?utm_source=github&utm_medium=readme&utm_campaign=btc-race-24h-20261201-1800)
[![rank](https://make.fun/badge/btc-race-24h-20261201-1800/hotlinebro/btc-race-24h-20261201-1800-764b74/rank.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=btc-race-24h-20261201-1800)
[![reward](https://make.fun/badge/btc-race-24h-20261201-1800/hotlinebro/btc-race-24h-20261201-1800-764b74/reward.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800?utm_source=github&utm_medium=readme&utm_campaign=btc-race-24h-20261201-1800)

A BTC trading bot for the make.fun `btc-race-24h-20261201-1800` bounty: it trades
Coinbase Wrapped BTC (cbBTC) against USDC on 1-minute on-chain bars, starting
with 1,000 USDC of paper money, for the highest net PnL over 24 hours.

## Strategy (`main.py`, Python 3.13, stdlib only)

- **Slow-trend core (100% of cash):** enter long when the close is above its
  60-bar EMA and the 21-bar EMA is above the 60-bar EMA; exit when the close
  falls 1% below the 60-bar EMA or 2% below the peak since entry. Fast EMA
  crosses whipsaw on 1-minute bars, so the core ignores them and stays long
  through chop, leaving only on a real breakdown.
- **Mean-reversion sleeve ($110):** while the uptrend holds, buy dips of 30 bps
  or more below the 8-bar EMA; sell back at the EMA, at +60 bps, or stopped
  at -80 bps.
- **Pace insurance ($150):** if nothing has filled for 360 bars (6h) while flat,
  take one small trade so the entry can never end a flat window with zero
  trades.

Pure function of the bars seen so far: no clock, no environment, no randomness,
so the two graded executions produce identical replies.

## Dev-window result (kit `grade-local`, process driver)

- Net PnL: **+$31.09** (return +3.11%)
- Trades: 5, max drawdown: 1.66%, fees: $0.90
- Deterministic: two independent grades produced identical action logs.
- Buy-and-hold on the same window makes +$25.26, so the bot beats the
  long-only ceiling by buying after the opening dip instead of at the open.
