# tastyfx / forex strategy research log

Honest daily log. Every hypothesis tried is counted (multiple-testing hygiene: the more we try, the more a "good" result
can be luck; the crypto research ended up at ~548 trials). **Hypotheses tried so far: 1.**

Data: ECB daily reference rates (Frankfurter) for EURUSD, GBPUSD, USDJPY, AUDUSD, USDCAD, USDCHF, 2004-2026
(`python scripts/fetch_fx_history.py`). Daily fixings only: no intraday, no high/low, NO carry/swap, not tradable prices.

## #1 2026-12-07: TREND-6 rules unchanged, long/short, equal notional (`scripts/study_fx_trend.py`)
| | Sharpe | Return/yr | Max DD |
|---|---|---|---|
| gross (no costs) | -0.09 | -0.6% | -27% |
| net @ 1 bp/side | -0.18 | -1.0% | -33% |
| net @ 3 bp/side | -0.36 | -1.8% | -42% |

Positive in 7 of 23 years; 2014-2026 worse than 2004-2013; bootstrap 95% CI of Sharpe [-0.60, +0.22].
**Verdict: no edge. Trend6 does not transfer to FX majors. Rejected.** (Swap/financing, ignored here, normally costs retail
traders money, so reality would be worse.)

## Next ideas (not yet tested)
- Daily mean reversion (short-horizon z-score) on majors: needs the same data, quick.
- Session breakout / ORB on intraday FX: needs intraday history (tastyfx platform export or another source).
- Carry + trend: needs interest-rate data and the broker's real swap rates.
- Anything on tastyfx indices/metals if the account offers them.
