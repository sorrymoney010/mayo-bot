#!/usr/bin/env python
"""FX daily mean-reversion test, rule fixed in advance (NOT tuned): z = (close - SMA20)/std20; position = -clip(z/2, -1, 1)
per pair (fade stretches), equal notional across 6 USD majors, signal at close t -> return t+1.
Costs: half of tastyfx's quoted spread per unit traded (screenshot 2026-12-07).  Daily ECB fixings, NO swap financing.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from study_fx_trend import stats

# full spreads in bps from the tastyfx screenshot (bid/offer): EURUSD 1.1p, GBPUSD 1.6p, USDJPY 1.1p, AUDUSD 1.3p, USDCAD 2.3p, USDCHF 1.5p
SPREAD_BPS = {"EURUSD": 1.02, "GBPUSD": 1.23, "USDJPY": 0.68, "AUDUSD": 1.98, "USDCAD": 1.62, "USDCHF": 1.76}


def run(px: pd.DataFrame, spread_mult: float = 1.0) -> pd.DataFrame:
    z = (px - px.rolling(20).mean()) / px.rolling(20).std()
    w = (-(z / 2).clip(-1, 1)).dropna()
    r = px.pct_change().reindex(w.index)
    wl = w.shift(1).iloc[1:]; r = r.iloc[1:]
    gross = (wl * r).mean(axis=1)
    cost = pd.Series(0.0, index=wl.index)
    for c in px.columns:
        cost += w[c].diff().abs().iloc[1:].reindex(wl.index).fillna(0) * (SPREAD_BPS[c] * spread_mult / 2) / 1e4 / len(px.columns)
    turn = w.diff().abs().iloc[1:].reindex(wl.index).mean(axis=1).fillna(0)
    return pd.DataFrame({"gross": gross, "net": gross - cost, "turn": turn})


def main() -> None:
    px = pd.read_csv("data/fx_ecb/majors_daily.csv", index_col=0, parse_dates=True)
    for mult, label in ((1.0, "real tastyfx spreads"), (2.0, "2x spreads (slippage/fast markets)")):
        o = run(px, mult)
        g, n = stats(o.gross), stats(o.net)
        print(f"[{label}] {o.index[0]:%Y-%m-%d} -> {o.index[-1]:%Y-%m-%d}")
        print(f"   gross: Sharpe {g['sharpe']:+.2f}  return {g['ret']:+.2f}%/yr   net: Sharpe {n['sharpe']:+.2f}  return {n['ret']:+.2f}%/yr  vol {n['vol']:.1f}%  maxDD {n['maxdd']:.1f}%")
        by = o.net.groupby(o.index.year); pos = sum(1 for _, g_ in by if g_.sum() > 0)
        print(f"   positive years {pos}/{by.ngroups};  turnover {o.turn.sum() / (len(o) / 252):.0f}x/yr;  "
              f"2004-2013 Sharpe {stats(o.net['2004':'2013'])['sharpe']:+.2f}, 2014-2026 {stats(o.net['2014':])['sharpe']:+.2f}")
    rng = np.random.default_rng(0); x = run(px).net.values; n_ = len(x); b = 20; shp = []
    for _ in range(4000):
        idx = np.concatenate([np.arange(s, s + b) % n_ for s in rng.integers(0, n_, n_ // b + 1)])[:n_]
        y = x[idx]; shp.append(y.mean() / y.std() * np.sqrt(252))
    lo, hi = np.percentile(shp, [2.5, 97.5])
    print(f"bootstrap 95% CI of net Sharpe (real spreads): [{lo:+.2f}, {hi:+.2f}]  P(<=0) {np.mean(np.array(shp) <= 0):.0%}")


if __name__ == "__main__":
    main()
