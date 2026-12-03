# One bot places orders (avoids double trades)

Decision (owner, 2026-12-03): run **Trend6** and **Capit24** as **paper only** first; funds stay with the live bot for now.

| Strategy | Coins | Mode now | Places orders? |
|---|---|---|---|
| `regime_trend` 4h | BTC, ETH | **LIVE** (the $25 Binance.US bot) | yes, the only one |
| TREND-6 | BTC, ETH | paper (`scripts/paper_strategies.sh`) | **no** |
| CAPIT-24 | VET, HBAR, ALGO, XLM | paper (`scripts/paper_strategies.sh`) | **no** |

Rules:
1. **Only one live strategy may trade a given coin.** TREND-6 and `regime_trend` both trade BTC/ETH, so when TREND-6
   goes live the `regime_trend` live bot must be shut down first (`bash scripts/binance_stop_live.sh`), not run beside it.
2. **The paper runners cannot trade.** They import no exchange gateway, call no order function, read no keys or `.env`,
   and the launcher runs them with a scrubbed environment (`env -i`). `tests/test_paper_runners_cannot_trade.py`
   fails if that ever changes.
3. **Going live with either needs its own gate** (docs/MAIN_PLAN.md section 4): forward paper results, your explicit OK,
   and live execution code that does not exist yet (TREND-6: small daily rebalances; CAPIT-24: limit-maker entries,
   48h time exit, no stop). Capit24's coins are very thin on Binance.US, so real fills are the open question.

Commands (on the Mac, from the repo): `bash scripts/paper_strategies.sh start | status | stop`.
