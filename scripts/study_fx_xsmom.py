#!/usr/bin/env python
"""FX cross-sectional momentum, rule fixed in advance (NOT tuned): each month-end rank 9 currencies (EUR GBP JPY AUD CAD CHF NZD NOK SEK)
by trailing 63-trading-day return vs USD; long the top 3, short the bottom 3 (equal weight); hold one month.
Costs per side (half-spread): G10 1 bp, NOK/SEK 3 bp.  ECB daily fixings; NO swap/financing (the real cost of carrying the short side).
"""
from __future__ import annotations

import time

import numpy as np
import pandas as pd
import requests

from study_fx_trend import stats

CUR = ["EUR", "GBP", "JPY", "AUD", "CAD", "CHF", "NZD", "NOK", "SEK"]
COST = {c: 1.0 for c in CUR} | {"NOK": 3.0, "SEK": 3.0}


def fetch(since="2004-01-01") -> pd.DataFrame:
    rows = {}
    for y in range(pd.Timestamp(since).year, pd.Timestamp.today().year + 1):
        for _ in range(4):
            try:
                r = requests.get(f"https://api.frankfurter.dev/v1/{y}-01-01..{y}-12-31",
                                 params={"base": "USD", "symbols": ",".join(c for c in CUR if c != "EUR") + ",EUR"}, timeout=30)
                r.raise_for_status(); rows.update(r.json()["rates"]); break
            except Exception:  # noqa: BLE001
                time.sleep(3)
    d = pd.DataFrame(rows).T.astype(float); d.index = pd.to_datetime(d.index)
    return (1.0 / d.sort_index()[CUR])                  # USD value of one unit of each currency (up = currency stronger)


def main() -> None:
    v = fetch()
    ret = v.pct_change().iloc[1:]
    mom = v.pct_change(63)
    ends = v.groupby([v.index.year, v.index.month]).tail(1).index
    w = pd.DataFrame(0.0, index=v.index, columns=CUR)
    cost = pd.Series(0.0, index=v.index)
    prev = pd.Series(0.0, index=CUR)
    for t in ends:
        m = mom.loc[t].dropna()
        if len(m) < len(CUR):
            continue
        rk = m.rank()
        tgt = pd.Series(0.0, index=CUR); tgt[rk[rk >= len(CUR) - 2].index] = 1 / 3; tgt[rk[rk <= 3].index] = -1 / 3
        cost.loc[t] = float(sum(abs(tgt[c] - prev[c]) * COST[c] for c in CUR)) / 1e4
        w.loc[t] = tgt; prev = tgt
    first = w.index[w.abs().sum(axis=1) > 0][0]
    w = w.loc[first:].replace(0.0, np.nan).where(w.loc[first:].abs().sum(axis=1) > 0).ffill().fillna(0.0)
    r = ret.reindex(w.index)
    gross = (w.shift(1) * r).sum(axis=1).iloc[1:]
    net = gross - cost.reindex(gross.index).fillna(0)
    out = pd.DataFrame({"gross": gross, "net": net})
    g, n = stats(out.gross), stats(out.net)
    print(f"{out.index[0]:%Y-%m-%d} -> {out.index[-1]:%Y-%m-%d} ({len(out)} days), long/short {len(CUR)} currencies vs USD")
    print(f"gross: Sharpe {g['sharpe']:+.2f} return {g['ret']:+.2f}%/yr | net: Sharpe {n['sharpe']:+.2f} return {n['ret']:+.2f}%/yr vol {n['vol']:.1f}% maxDD {n['maxdd']:.1f}%")
    by = out.net.groupby(out.index.year); pos = sum(1 for _, g_ in by if g_.sum() > 0)
    print(f"positive years {pos}/{by.ngroups}; 2004-2013 Sharpe {stats(out.net['2004':'2013'])['sharpe']:+.2f}, 2014-2026 {stats(out.net['2014':])['sharpe']:+.2f}")
    rng = np.random.default_rng(0); x = out.net.values; n_ = len(x); b = 20; shp = []
    for _ in range(4000):
        idx = np.concatenate([np.arange(s, s + b) % n_ for s in rng.integers(0, n_, n_ // b + 1)])[:n_]
        y = x[idx]; shp.append(y.mean() / y.std() * np.sqrt(252))
    lo, hi = np.percentile(shp, [2.5, 97.5])
    print(f"bootstrap 95% CI of net Sharpe: [{lo:+.2f}, {hi:+.2f}]  P(<=0) {np.mean(np.array(shp) <= 0):.0%}")


if __name__ == "__main__":
    main()
