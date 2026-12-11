# Pump.fun 6h Paper Sprint — Quiet-Open Bot

[![make.fun](https://make.fun/badge/u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c.svg)](https://make.fun/bounty/u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c)
[![rank](https://make.fun/badge/u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c/Kroco365/pump-fun-6h-paper-sprint-six/rank.svg)](https://make.fun/bounty/u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c)
[![reward](https://make.fun/badge/u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c/Kroco365/pump-fun-6h-paper-sprint-six/reward.svg)](https://make.fun/bounty/u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c)

A deterministic paper-trading bot for the [Pump.fun Paper Sprint: Free Entry, Six Hours, Top 10 Paid](https://make.fun/bounty/u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c) bounty on make.fun. It trades pump.fun bonding-curve tokens on a replay of real Solana chain data, starting from 10 SOL of paper money, and is ranked on net PnL over six hours.

## Strategy

Most fresh pump.fun coins spike on their creation slot and then fade, so buying the spike loses money after fees. This bot only buys a coin once, on the very batch it first appears, and only when its price is still close to its creation price:

- **Tier 1** — price at most 1.10x the creation price: buy up to 0.05 SOL.
- **Tier 2** — price at most 1.30x the creation price: buy up to 0.012 SOL.
- Buys are capped at 1% of the curve's real SOL reserves per reply (the harness cap) and never smaller than 0.01 SOL, so every round trip counts toward the 20-coin guardrail.
- At most 5 open positions.

It sells the whole position at **+15%** over the average price it paid, cuts at **-30%**, or gives up after **10,000 slots**. Orders allow 1,000 bps of slippage. The bot is fully deterministic: no clock, no randomness, no network, no files outside this repo — two runs on the same data emit the same orders.

## Files

- `main.py` — the entrypoint: strategy plus the replay loop.
- `vendor/makefun_bot.py` — the kit's Python shim for the `agent-fun/replay/v2` protocol (copied verbatim from the competition kit).

## Local grading

Dev-tuned with a faithful offline replay of the kit's dev dataset, then graded with the kit itself:

```sh
node cli/makefun.mjs grade-local --kit . --bot <repository> --driver process
```

## Dev result (kit grade-local, process driver, worktree)

- Net PnL **-0.109 SOL** (return -1.09%; 90% interval -0.164…-0.049 SOL).
- **343 fills over 173 coins, 173 round trips** of at least 0.01 SOL, win rate 28.9%, max drawdown **1.35%** — guardrails met with margin.
- Fees: 0.050 SOL curve + 0.037 SOL tx. Top 3 coins made 23% of the gains; without them net PnL is -0.14 SOL.
- Determinism: the L1 regrade reproduced the action log **byte for byte**.
- Per 6-hour slice of the dev window (offline replay): 38–48 round trips and -0.015 to -0.052 SOL, so the 20-coin guardrail holds with margin on a final-sized window.

## License

MIT — see `LICENSE`.
