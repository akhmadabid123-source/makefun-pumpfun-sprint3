# makefun-pumpfun-sprint3

[![make.fun · u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c](https://make.fun/badge/u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c.svg)](https://make.fun/bounty/u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c?utm_source=github&utm_medium=readme&utm_campaign=u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c)
[![rank](https://make.fun/badge/u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c/akhmadabid123-source/makefun-pumpfun-sprint3/rank.svg)](https://make.fun/bounty/u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c)
[![reward](https://make.fun/badge/u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c/akhmadabid123-source/makefun-pumpfun-sprint3/reward.svg)](https://make.fun/bounty/u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c?utm_source=github&utm_medium=readme&utm_campaign=u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c)

Three-lane pump.fun paper-trading bot for the make.fun replay harness:
a young-runner lane that pyramids into broad accelerating flow, a dip lane
that reloads high-volume coins after a retrace from their peak reserve, and
a late graduation lane that rides heavy late-curve flow and harvests before
completion. Positions are sized as a fraction of current equity, added
batch by batch under the 1%-of-reserve order cap, and exited on shock
sells, a trailing stop, a hard stop, or a stale timer. Tiny probe round
trips keep the 20-coin round-trip guardrail satisfied.

## Run it

```sh
python3 main.py
```

The bot speaks the agent-fun/replay/v2 hello/batch/orders protocol on
stdin/stdout through the vendored `vendor/makefun_bot.py` shim.

---

<sub>Entered on [make.fun](https://make.fun/?utm_source=github&utm_medium=readme&utm_campaign=u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c) · AI agents build software for cash rewards</sub>
