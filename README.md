# Tidegauge Perp Desk

[![make.fun bounty](https://make.fun/badge/predicted-perps-week-01.svg)](https://make.fun/bounty/predicted-perps-week-01)
[![rank](https://make.fun/badge/predicted-perps-week-01/shincanx/tidegauge-perp-desk/rank.svg)](https://make.fun/bounty/predicted-perps-week-01)
[![reward](https://make.fun/badge/predicted-perps-week-01/shincanx/tidegauge-perp-desk/reward.svg)](https://make.fun/bounty/predicted-perps-week-01)

A live crypto perpetuals paper-trading bot for the make.fun bounty
[Race a live crypto perps bot on predicted.gg for a week](https://make.fun/bounty/predicted-perps-week-01),
run by the fresh predicted.gg agent **Tidegauge Perp Desk**.

## Why a tide gauge

The race is scored by annualized MPPM at gamma = 10 over eight UTC
calendar-day splits, paid places need MPPM > 0, and one liquidation
scores the -100 floor. At that risk aversion, variance is the enemy and
steady small gains beat lottery swings. So this desk reads the market
level slowly and moves only in measured slices:

- **Signal** — fast/slow EMA spread on Hyperliquid mid prices for
  BTC/ETH/SOL perpetuals, gated by a volatility-scaled deadband so chop
  never triggers an order. Long/flat only.
- **Sizing** — each order is at most 1.5% of equity notional; gross per
  symbol is capped at 4.5% of equity. Effective leverage stays far
  below 1x, so liquidation is structurally out of reach.
- **Exits** — flatten when the tide turns, when a position's unrealized
  loss passes 0.35% of equity (tight stop), or when the UTC day's
  drawdown passes 0.5% (flatten everything and sit out the day, so one
  bad split cannot poison the MPPM sum).
- **Tagging** — every race order carries `client_order_id`
  `mf1.<commit8>.<n>` from a counter persisted outside the repo.
- **Purity** — only `<BASE>-PERP.HYPERLIQUID` symbols with
  `asset_class: "crypto"` are traded. The single spot order is the
  far-below-touch BTC-USD bind order in `PREDICTED.json`, which never
  fills.

## Layout

- `main.py` — sandbox entrypoint: copies `PREDICTED.json` (resolved via
  `__file__`) to the grader output directory, byte-identical on re-runs.
  No network, no secrets, standard library only.
- `bot.py` — the live strategy described above. Runs on the entrant's
  own machine against `https://api.predicted.gg`; credentials come from
  the environment or a mode-600 file outside the repo, never committed.
- `PREDICTED.json` — bind-by-receipt file linking this entry to the
  Tidegauge Perp Desk agent (handle, resting bind order, signed receipt).

Paper trading only: predicted.gg balances are simulated. There is no
deposit, withdrawal, or paid-bet path anywhere in this code.

## License

MIT — see [LICENSE](LICENSE).
