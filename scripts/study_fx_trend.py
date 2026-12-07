#!/usr/bin/env python
"""FX daily trend test: the TREND-6 rules UNCHANGED (6 yes/no signals: close > SMA50/100/200, 7/14/28-day return > 0)
applied long/short to six USD majors, equal notional per pair, signal at close t -> return t+1 (no look-ahead).

    python scripts/study_fx_trend.py [--cost-bps 1.0]
Limits: ECB daily fixings, no carry/swap financing (retail swap usually COSTS money), no intraday path.
"""
from __future__ import annotations

import argparse

import numpy as np
import pandas as pd


def signals(px: pd.DataFrame) -> pd.DataFrame:
    yes = sum([(px > px.rolling(n).mean()).astype(float) for n in (50, 100, 200)] +
              [(px.pct_change(n) > 0).astype(float) for n in (7, 14, 28)])
    warm = px.rolling(200).mean().notna()
    return ((2 * yes / 6 - 1).where(warm))            # +1 all bullish ... -1 all bearish


def run(px: pd.DataFrame, cost_bps: float) -> pd.DataFrame:
    w = signals(px).dropna()
    r = px.pct_change().reindex(w.index)
    wlag = w.shift(1).iloc[1:]; r = r.iloc[1:]
    gross = (wlag * r).mean(axis=1)                    # 1/6 notional per pair
    turn = (w.diff().abs().iloc[1:].reindex(wlag.index)).mean(axis=1).fillna(0)
    net = gross - turn * cost_bps / 1e4
    return pd.DataFrame({"gross": gross, "net": net, "turn": turn})


def stats(x: pd.Series) -> dict:
    ann = 252
    eq = (1 + x).cumprod()
    return dict(ret=(eq.iloc[-1] ** (ann / len(x)) - 1) * 100, vol=x.std() * np.sqrt(ann) * 100,
                sharpe=x.mean() / x.std() * np.sqrt(ann) if x.std() > 0 else 0.0,
                maxdd=((eq / eq.cummax()) - 1).min() * 100)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", default="data/fx_ecb/majors_daily.csv"); ap.add_argument("--cost-bps", type=float, default=1.0)
    a = ap.parse_args()
    px = pd.read_csv(a.csv, index_col=0, parse_dates=True)
    out = run(px, a.cost_bps)
    print(f"{len(out)} trading days {out.index[0]:%Y-%m-%d} -> {out.index[-1]:%Y-%m-%d}; cost {a.cost_bps} bp per unit traded\n")
    for label in ("gross", "net"):
        s = stats(out[label]); print(f"{label:>5}: return {s['ret']:5.2f}%/yr  vol {s['vol']:4.1f}%  Sharpe {s['sharpe']:5.2f}  maxDD {s['maxdd']:6.1f}%")
    print(f"turnover {out.turn.sum() / (len(out) / 252):.1f}x notional/yr (per-pair avg)")
    print("\nper year (net Sharpe | return %):")
    by = out.net.groupby(out.index.year)
    row = [(y, g.mean() / g.std() * np.sqrt(252), ((1 + g).prod() - 1) * 100) for y, g in by]
    for i in range(0, len(row), 6):
        print("   " + "   ".join(f"{y}: {s:+5.2f}|{r:+5.1f}" for y, s, r in row[i:i + 6]))
    pos = sum(1 for _, s, _ in row if s > 0)
    print(f"positive years: {pos}/{len(row)}")
    for lo, hi in (("2004", "2013"), ("2014", "2026")):
        seg = out.net[lo:hi]; s = stats(seg); print(f"{lo}-{hi}: Sharpe {s['sharpe']:+.2f}  return {s['ret']:+.2f}%/yr  maxDD {s['maxdd']:.1f}%")
    rng = np.random.default_rng(0); x = out.net.values; n = len(x); b = 20
    shp = []
    for _ in range(4000):
        idx = np.concatenate([np.arange(s, s + b) % n for s in rng.integers(0, n, n // b + 1)])[:n]
        y = x[idx]; shp.append(y.mean() / y.std() * np.sqrt(252))
    lo, hi = np.percentile(shp, [2.5, 97.5])
    print(f"\nbootstrap (20-day blocks) 95% CI of net Sharpe: [{lo:+.2f}, {hi:+.2f}]   P(Sharpe<=0) = {np.mean(np.array(shp) <= 0):.0%}")


if __name__ == "__main__":
    main()
