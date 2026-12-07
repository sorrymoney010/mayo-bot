# tastyfx / forex strategy research log

Honest daily log. Every hypothesis tried is counted (multiple-testing hygiene: the more we try, the more a "good" result
can be luck; the crypto research ended up at ~548 trials). **Hypotheses tried so far: 3.**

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

## tastyfx Markets menu (screenshot 2026-12-07): FX ONLY
Lists: All FX pairs, Popular USD, Popular non-USD, Other non-USD, Scandinavian, Emerging USD, Emerging non-USD.
No indices / metals / crypto lists seen. Account still showed $0.00 funds.

## #3 2026-12-07: cross-sectional momentum, 9 currencies vs USD (`scripts/study_fx_xsmom.py`)
Rule fixed in advance: month-end, rank by 63-day return, long top 3 / short bottom 3, hold a month; costs 1 bp (G10) / 3 bp (NOK, SEK) per side.
Emerging currencies deliberately excluded: their huge interest differentials (swap) are not in price data, so a price-only
EM test would look great and mean nothing.
| | Sharpe | Return/yr | Max DD |
|---|---|---|---|
| gross | -0.05 | -1.0% | |
| net | -0.08 | -1.3% | -58% |
Positive in 10 of 23 years; worked 2004-2013 (Sharpe +0.28) but not since 2014 (-0.48); bootstrap 95% CI [-0.44, +0.31].
**Verdict: no edge. Rejected.**

## tastyfx EUR/USD contract details (screenshots 2026-12-07)
Margin 2% (50:1) in tier 1 (0-115), 3% (115-249.55), 15% above; lot EUR 100,000; MIN SIZE 0.01 lot (EUR 1,000, about $22 margin,
$0.10 per pip); min stop distance 2 pips; swap rates not seen yet. tastyfx runs on IG Group's platform ("IG Group clients incl. tastyfx");
client sentiment (EURUSD 70% long / 30% short, 501+ clients) is shown in-app but no history is available to test.
**Small-account reality:** a 30-pip stop on the minimum lot risks about $3. On ~$26 that is ~11% of the account per trade;
forex sizing cannot be scaled down to a $25 account.

## Daily research protocol (follow it exactly; no data dredging)
1. At most ONE new hypothesis per day. Write the exact rule and its single parameter set BEFORE looking at results.
2. No parameter sweeps, no cherry-picking pairs, periods or costs. Costs = real tastyfx spreads (screenshots) and 2x stress.
3. Increment the "Hypotheses tried" counter for every test, passes and fails alike.
4. A hypothesis is only "promising" if ALL hold: net Sharpe > 0.3, bootstrap 95% CI lower bound > 0, positive in both halves
   (2004-2013 and 2014-2026), survives 2x costs, and has an economic rationale. After 5+ trials the bar rises: also require
   the CI to exclude 0 at the Bonferroni-adjusted level. Everything else is REJECTED and logged.
5. Never fund, trade or change any live setting; research only. Swap/financing is missing from price-only tests: say so.
6. Ideas needing data we do not have (intraday history, interest-rate/swap data) wait until the owner supplies it
   (look for CSVs in data/fx_intraday/ before skipping them).

## Next ideas (not yet tested)
- Daily mean reversion (short-horizon z-score) on majors: needs the same data, quick.
- Session breakout / ORB on intraday FX: needs intraday history (tastyfx platform export or another source).
- Carry + trend: needs interest-rate data and the broker's real swap rates.
- Anything on tastyfx indices/metals if the account offers them.
