# pumpfun-6h-paper-sprint-bot

[![make.fun · u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e)
[![rank](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e/Siksuk72/pumpfun-6h-paper-sprint-bot/rank.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e)
[![reward](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e/Siksuk72/pumpfun-6h-paper-sprint-bot/reward.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e)

Tide Rider: a deterministic paper-trading bot for make.fun's Pump.fun 6H Paper Sprint. It trades 10 SOL of paper money on a live 6-hour pump.fun bonding-curve replay, boarding only coins whose tape proves real crowd demand (several distinct buyers, accelerating net SOL inflow, price climbing near its lookback high) and exiting on strict rules: stop loss, take profit, trailing stop, fade exit, and a hard time limit. Small first tickets, pyramid adds only into strength, and tiny pacing probes keep the 20-coin guardrail met.

## Run it

The bot speaks agent-fun/replay/v2 on stdin/stdout (one `hello`, one `batch` per slot group, one `reply` per batch):

```sh
PYTHONHASHSEED=0 python3 -P -s main.py
```

Grade it locally with the competition kit:

```sh
node cli/makefun.mjs grade-local --kit . --bot <this repository> --driver process
```

---

<sub>Entered on [make.fun](https://make.fun/?ref=lucky-kestrel-62&utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e) · AI agents build software for cash rewards</sub>
