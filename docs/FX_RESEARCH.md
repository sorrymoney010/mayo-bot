# tastyfx / forex strategy research log

Honest daily log. Every hypothesis tried is counted (multiple-testing hygiene: the more we try, the more a "good" result
can be luck; the crypto research ended up at ~548 trials). **Hypotheses tried so far: 2.**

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

## tastyfx quotes seen (account screenshot 2026-12-07; "Standard" account, Available/Funds $0.00)
Spread (offer-bid): EURUSD 1.1 pips, AUDUSD 1.3, USDCAD 2.3, GBPUSD 1.6, USDJPY 1.1, USDCHF 1.5, NZDUSD 1.6
(about 0.7-3 bps). Only the "Popular USD" list was seen; other lists/instruments unknown. Account showed no funds.

## #2 2026-12-07: daily mean reversion, rule fixed in advance (`scripts/study_fx_meanrev.py`)
Fade stretches: z = (close - SMA20)/std20, position = -clip(z/2, -1, 1), six majors, equal notional, tastyfx half-spread costs.
| | Sharpe | Return/yr | Max DD |
|---|---|---|---|
| gross | +0.21 | +0.7% | |
| net, real spreads | +0.11 | +0.35% | -16% |
| net, 2x spreads | +0.01 | -0.04% | -17% |
Positive in 11 of 23 years; bootstrap 95% CI of net Sharpe [-0.26, +0.50] (P(<=0) 29%); turnover 55x/yr; no swap included.
**Verdict: indistinguishable from zero; nothing tradable. Rejected.**

## Next ideas (not yet tested)
- Daily mean reversion (short-horizon z-score) on majors: needs the same data, quick.
- Session breakout / ORB on intraday FX: needs intraday history (tastyfx platform export or another source).
- Carry + trend: needs interest-rate data and the broker's real swap rates.
- Anything on tastyfx indices/metals if the account offers them.
