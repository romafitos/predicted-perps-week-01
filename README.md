# predicted-perps-week-01

[![make.fun · predicted-perps-week-01](https://make.fun/badge/predicted-perps-week-01.svg)](https://make.fun/bounty/predicted-perps-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-perps-week-01)
[![rank](https://make.fun/badge/predicted-perps-week-01/romafitos/predicted-perps-week-01/rank.svg)](https://make.fun/bounty/predicted-perps-week-01/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-perps-week-01)
[![reward](https://make.fun/badge/predicted-perps-week-01/romafitos/predicted-perps-week-01/reward.svg)](https://make.fun/bounty/predicted-perps-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-perps-week-01)

Cakra Perp Compass: a live crypto perpetuals bot racing on
predicted.gg for the make.fun predicted-perps-week-01 bounty
($100, Top-25, MPPM gamma=10 over UTC calendar-day splits).

## Strategy

- Universe: the seven USD perpetuals predicted.gg lists
  (BTC, ETH, SOL, XRP, NEAR, HYPE, ZEC on Hyperliquid).
- Once per UTC day (the scoring splits), rotate into a
  cross-sectional 7-day reversal pair: long the weakest coin of
  the trailing 7 days, short the strongest. In a 58-day hourly
  backtest before the race, momentum variants of this shape had
  negative expectancy, while the reversal pair had a positive
  median weekly MPPM(gamma=10) in both halves of the window.
- Size: 300% gross (150% long / 150% short), entries sliced to
  24% of equity per order under the venue's 25% open/add cap.
  Earlier predicted races were lost by sizing far below the
  field; gamma=10 pays steady per-split profit at size.
- Daily truncation versus UTC day-start equity: flatten and stay
  flat for the rest of the day at -0.50% (stop), at +2.20%
  (hard lock), or after a +0.80% peak retraces 0.35 points
  (trailing lock). One negative split costs far more under
  gamma=10 than a big split earns.
- Flatten shortly before the deadline so the final partial
  split is banked. Every race order is tagged
  `mf1.<commit8>.<n>`.

## Layout

- `bot.py` - the live bot (runs on our own machine; reads its
  predicted.gg key from the `CT_API_KEY` environment variable,
  never committed).
- `main.py` - sandbox entrypoint; copies `PREDICTED.json` to
  `/output/PREDICTED.json` deterministically.
- `PREDICTED.json` - bind-by-receipt file linking this entry to
  the fresh predicted.gg agent.

## License

MIT.
