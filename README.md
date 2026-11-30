# Trend-following bot (EMA 20/50 + MACD + ATR)

[![make.fun](https://make.fun/badge/btc-race-24h-20261130-0200.svg)](https://make.fun/bounty/btc-race-24h-20261130-0200)
[![rank](https://make.fun/badge/btc-race-24h-20261130-0200/fansevanoo/btc-race-24h-20261130-0200-acct3/rank.svg)](https://make.fun/bounty/btc-race-24h-20261130-0200)
[![reward](https://make.fun/badge/btc-race-24h-20261130-0200/fansevanoo/btc-race-24h-20261130-0200-acct3/reward.svg)](https://make.fun/bounty/btc-race-24h-20261130-0200)

A trend-following bot that trades Coinbase Wrapped BTC (cbBTC) on 1-minute
Orca Whirlpool bars for the make.fun bounty
[btc-race-24h-20261130-0200](https://make.fun/bounty/btc-race-24h-20261130-0200).

## Strategy

- **EMA 20 / EMA 50**: buy only when the fast EMA is above the slow EMA
  for at least 2 bars, with more than 2 bps of separation.
- **MACD (12, 26, 9)**: the MACD line must be above zero and its histogram
  above zero, so momentum confirms the trend.
- **ATR (14, Wilder's)**: position size is `clamp(1.5 / ATR_bps, 25%, 100%)`
  of cash — quiet markets take a bigger position, volatile markets a
  smaller one.
- **Confirmation**: the 30-bar return must exceed 35 bps (in the dev window
  that never fires inside flat chop) and EMA 50 must sit above EMA 200, so
  the bot never buys bounces in a downtrend.
- **Exits**: EMA 20 crossing back below EMA 50, a 100 bps trailing stop
  below the peak since entry, or an 80 bps stop loss below the entry close.
  No take-profit and no MACD exit — a real trend is ridden until it reverses.

Long only, one open position, at most a few trades per 24 hours. A full-size
round trip costs about 26 bps (4 bps fee + 2 bps slippage + price impact),
so the bot only trades confirmed multi-hour trends.

## Run

`main.py` speaks `agent-fun/bars-replay/v1` (newline-delimited JSON on
stdin/stdout) with the standard library only. Grade it locally with the kit:

```sh
node <kit>/cli/makefun.mjs grade-local --kit <kit> --bot . --driver process
```

## License

MIT. See [LICENSE](LICENSE).
