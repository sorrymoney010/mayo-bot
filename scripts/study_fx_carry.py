#!/usr/bin/env python
"""FX carry, rule fixed in advance (NOT tuned). Hypothesis #4.
At each month-end rank 9 currencies (EUR GBP JPY AUD CAD CHF NZD NOK SEK) by the 3-month interbank rate minus the USD rate,
using the PREVIOUS month's observation (no look-ahead). Long the 3 highest, short the 3 lowest, equal weight 1/3, hold one month.
Return = spot move + interest-differential accrual (long earns r_c - r_usd, short pays it) - spread costs - broker swap markup.
Rates: OECD 3-month interbank (FRED, monthly). Spot: ECB fixings (Frankfurter). Costs per side: 1 bp G10, 3 bp NOK/SEK.
Broker swap markup (extra annual cost on every open leg's notional) is unknown, so 0% / 1% / 2% are shown.
"""
from __future__ import annotations

import io

import numpy as np
import pandas as pd
import requests

from study_fx_trend import stats
from study_fx_xsmom import CUR, COST, fetch

SER = {"USD": "IR3TIB01USM156N", "EUR": "IR3TIB01EZM156N", "GBP": "IR3TIB01GBM156N", "JPY": "IR3TIB01JPM156N",
       "AUD": "IR3TIB01AUM156N", "CAD": "IR3TIB01CAM156N", "CHF": "IR3TIB01CHM156N", "NZD": "IR3TIB01NZM156N",
       "NOK": "IR3TIB01NOM156N", "SEK": "IR3TIB01SEM156N"}


def rates() -> pd.DataFrame:
    d = {}
    for k, sid in SER.items():
        t = requests.get("https://fred.stlouisfed.org/graph/fredgraph.csv", params={"id": sid}, timeout=30).text
        s = pd.read_csv(io.StringIO(t), index_col=0, parse_dates=True).iloc[:, 0]
        d[k] = pd.to_numeric(s, errors="coerce")
    return pd.DataFrame(d).sort_index()


def main() -> None:
    v = fetch(); ret = v.pct_change()
    rt = rates().reindex(pd.date_range("2000-01-01", v.index[-1], freq="D")).ffill()   # monthly values carried forward
    diff = (rt[CUR].sub(rt["USD"], axis=0)) / 100.0                                      # annual rate differential vs USD
    ends = v.groupby([v.index.year, v.index.month]).tail(1).index
    w = pd.DataFrame(np.nan, index=v.index, columns=CUR); cost = pd.Series(0.0, index=v.index); prev = pd.Series(0.0, index=CUR)
    for t in ends:
        m_prev = (t.replace(day=1) - pd.Timedelta(days=1))                               # last day of previous month = lagged info
        row = diff.loc[:m_prev].iloc[-1].dropna()
        if len(row) < len(CUR):
            continue
        rk = row.rank(); tgt = pd.Series(0.0, index=CUR); tgt[rk[rk >= len(CUR) - 2].index] = 1 / 3; tgt[rk[rk <= 3].index] = -1 / 3
        cost.loc[t] = float(sum(abs(tgt[c] - prev[c]) * COST[c] for c in CUR)) / 1e4
        w.loc[t] = tgt; prev = tgt
    w = w.ffill().dropna(how="all").fillna(0.0)
    r = ret.reindex(w.index); wl = w.shift(1)
    spot = (wl * r).sum(axis=1).iloc[1:]
    carry = (wl * diff.reindex(w.index)[CUR].ffill()).sum(axis=1).iloc[1:] / 360.0        # long earns the differential, short pays
    gross_notional = wl.abs().sum(axis=1).iloc[1:]
    cst = cost.reindex(spot.index).fillna(0)
    print(f"{spot.index[0]:%Y-%m-%d} -> {spot.index[-1]:%Y-%m-%d} ({len(spot)} days), long top 3 / short bottom 3 carry, 9 currencies vs USD\n")
    print(f"{'case':<34}{'Sharpe':>8}{'ret %/yr':>10}{'vol%':>6}{'maxDD%':>8}   2004-13 / 2014-26 Sharpe")
    cases = [("spot only (what charts show)", spot - cst), ("spot + carry, no markup", spot + carry - cst)]
    for mk in (0.01, 0.02):
        cases.append((f"spot + carry, {int(mk*100)}% swap markup", spot + carry - cst - gross_notional * mk / 360.0))
    cases.append(("spot + carry, 2x spreads + 1% markup", spot + carry - 2 * cst - gross_notional * 0.01 / 360.0))
    res = {}
    for name, x in cases:
        s = stats(x); a = stats(x["2005":"2013"]); b = stats(x["2014":])
        res[name] = x
        print(f"{name:<34}{s['sharpe']:>+8.2f}{s['ret']:>+10.2f}{s['vol']:>6.1f}{s['maxdd']:>8.1f}   {a['sharpe']:+.2f} / {b['sharpe']:+.2f}")
    x = res["spot + carry, 1% swap markup"] if "spot + carry, 1% swap markup" in res else cases[2][1]
    by = x.groupby(x.index.year); pos = sum(1 for _, g in by if g.sum() > 0)
    print(f"\npositive years (1% markup case): {pos}/{by.ngroups}")
    rng = np.random.default_rng(0); y0 = x.values; n_ = len(y0); b = 20; shp = []
    for _ in range(4000):
        idx = np.concatenate([np.arange(s, s + b) % n_ for s in rng.integers(0, n_, n_ // b + 1)])[:n_]
        q = y0[idx]; shp.append(q.mean() / q.std() * np.sqrt(252))
    lo, hi = np.percentile(shp, [2.5, 97.5])
    print(f"bootstrap 95% CI of Sharpe (1% markup case): [{lo:+.2f}, {hi:+.2f}]   P(<=0) {np.mean(np.array(shp) <= 0):.0%}")
    yr = x.groupby(x.index.year).apply(lambda g: (1 + g).prod() - 1) * 100
    print("worst 3 years:", ", ".join(f"{i}: {v_:+.1f}%" for i, v_ in yr.nsmallest(3).items()))


if __name__ == "__main__":
    main()
