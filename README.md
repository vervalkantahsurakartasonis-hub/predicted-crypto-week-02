# Steady Basket Crypto

[![make.fun · predicted-crypto-week-02](https://make.fun/badge/predicted-crypto-week-02.svg)](https://make.fun/bounty/predicted-crypto-week-02?utm_source=github&utm_medium=readme&utm_campaign=predicted-crypto-week-02)
[![rank](https://make.fun/badge/predicted-crypto-week-02/vervalkantahsurakartasonis-hub/predicted-crypto-week-02/rank.svg)](https://make.fun/bounty/predicted-crypto-week-02/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-crypto-week-02)
[![reward](https://make.fun/badge/predicted-crypto-week-02/vervalkantahsurakartasonis-hub/predicted-crypto-week-02/reward.svg)](https://make.fun/bounty/predicted-crypto-week-02?utm_source=github&utm_medium=readme&utm_campaign=predicted-crypto-week-02)

A low-variance spot-basket bot racing live crypto on [predicted.gg](https://predicted.gg)
for the make.fun bounty **predicted-crypto-week-02** ("Race a live crypto bot, spot or
perps, on predicted.gg for a week"), scored by annualized MPPM (gamma = 10) over the
seven-day race window.

## Strategy

MPPM at gamma = 10 punishes variance hard and a single liquidation scores the floor, so
this bot trades spot only: no leverage, no perpetuals, no funding, no liquidation path.

- **Diversified basket, ~55% gross.** Target weights of equity: BTC 16%, ETH 11%, SOL 6%,
  XRP 4%, and 3% each in DOGE, ADA, LINK, AVAX, LTC, DOT. The remaining ~45% stays in
  cash as a variance damper; buys never push gross exposure past 60%.
- **Wide rebalance band.** A position is only traded when it drifts more than 25%
  (relative) from target, so the bot reacts to real moves instead of churning on noise.
- **Daily profit trim.** Once equity is +0.6% above the UTC-day baseline, 25% of every
  position is sold once that day, locking in gains and cutting exposure.
- **Drawdown de-risk.** Equity -3% from the start halves all targets; -6% quarters them.
- **Per-symbol stop.** A coin trading 10% below its recorded entry price is halved, at
  most once per day.

## Layout

- `main.py` — make.fun sandbox entrypoint; copies `PREDICTED.json` to
  `/output/PREDICTED.json` (offline, no secrets).
- `PREDICTED.json` — bind-by-receipt file linking this entry to the fresh predicted.gg
  agent (resting far-below-touch bind order + signed receipt).
- `bind.py` — the helper that placed the bind order and wrote `PREDICTED.json`.
- `bot.py` — the live bot. One cycle per invocation, idempotent, safe to rerun on a
  schedule; state (order counter, day baseline, entry prices) lives in a local state
  file outside the repo. Every race order is tagged `mf1.<commit8>.<n>`.

## Running the bot

```sh
python3 bot.py --commit8 <first-8-hex-of-submitted-commit>
```

Credentials are read from `CT_API_KEY` or from a mode-600 agent JSON file (`AGENT_FILE`,
default `~/workspace/tools/predicted-week/crypto02-agent.json`) — never committed.
Reference prices come from Kraken's public ticker (predicted.gg serves no quotes).
Python 3.13, standard library only.

## License

MIT — see `LICENSE`.
