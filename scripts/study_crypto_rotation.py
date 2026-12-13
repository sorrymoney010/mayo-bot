#!/usr/bin/env python
"""Crypto momentum ROTATION on Binance.US USDT pairs, rule fixed in advance (NOT tuned).
Universe: USDT pairs with >= $200K 24h volume today and >= 2 years of daily history (survivorship bias: only coins still listed).
Weekly (every 7th day) rebalance at the daily close: rank by 28-day return; hold up to the top 3 coins that ALSO have a positive
28-day return and close > SMA50; equal weight 1/3 each; the rest stays in cash (USDT). Costs: 20 bps per side on traded notional.
Signal at close t, return from t+1 (no look-ahead). Long-only spot (Binance.US cannot short).
"""
from __future__ import annotations

import os
import time

import numpy as np
import pandas as pd
import requests

H = "https://api.binance.us"
COST = 20.0


def get(path, **p):
    for _ in range(4):
        try:
            r = requests.get(H + path, params=p, timeout=25); r.raise_for_status(); return r.json()
        except Exception:  # noqa: BLE001
            time.sleep(2)
    raise SystemExit(f"failed {path}")


def daily(sym: str) -> pd.Series:
    rows, cur = [], int(pd.Timestamp("2019-09-01", tz="UTC").timestamp() * 1000)
    while True:
        k = get("/api/v3/klines", symbol=sym, interval="1d", limit=1000, startTime=cur)
        if not k:
            break
        rows += k
        if len(k) < 1000:
            break
        cur = k[-1][0] + 86_400_000
        time.sleep(0.15)
    s = pd.Series({pd.Timestamp(x[0], unit="ms"): float(x[4]) for x in rows})
    return s[~s.index.duplicated()]


def stats(x: pd.Series) -> dict:
    eq = (1 + x).cumprod()
    return dict(cagr=(eq.iloc[-1] ** (365 / len(x)) - 1) * 100, vol=x.std() * np.sqrt(365) * 100,
                sharpe=x.mean() / x.std() * np.sqrt(365) if x.std() > 0 else 0.0, maxdd=((eq / eq.cummax()) - 1).min() * 100)


def main() -> None:
    info = {s["symbol"]: s for s in get("/api/v3/exchangeInfo")["symbols"]}
    tick = {t["symbol"]: float(t["quoteVolume"]) for t in get("/api/v3/ticker/24hr")}
    syms = [s for s, v in info.items() if s.endswith("USDT") and v["status"] == "TRADING" and tick.get(s, 0) >= 200_000
            and not any(x in s for x in ("USDCUSDT", "BUSDUSDT", "TUSDUSDT", "USDPUSDT", "UPUSDT", "DOWNUSDT"))]
    print(f"{len(syms)} liquid USDT pairs: {', '.join(x[:-4] for x in syms)}")
    px = pd.DataFrame({s: daily(s) for s in syms}).sort_index()
    px = px.loc[:, px.notna().sum() >= 730]
    ex = [e + 'USDT' for e in os.environ.get('EXCLUDE', '').split(',') if e]
    px = px.drop(columns=[c for c in ex if c in px.columns])
    print('EXCLUDING:', ex or 'nothing')
    ret = px.pct_change(fill_method=None)
    mom = px.pct_change(28, fill_method=None); sma = px.rolling(50).mean()
    w = pd.DataFrame(0.0, index=px.index, columns=px.columns); cost = pd.Series(0.0, index=px.index); prev = w.iloc[0].copy()
    start = px.index[60]
    for i, t in enumerate(px.index):
        if t < start or (i % 7):
            if t >= start: w.loc[t] = prev
            continue
        ok = ((mom.loc[t] > 0) & (px.loc[t] > sma.loc[t])).fillna(False)
        pick = mom.loc[t][ok].nlargest(3).index
        tgt = pd.Series(0.0, index=px.columns); tgt[pick] = 1 / 3
        cost.loc[t] = float((tgt - prev).abs().sum()) * COST / 1e4
        w.loc[t] = tgt; prev = tgt
    w = w.loc[start:]
    gross = (w.shift(1) * ret.loc[start:]).sum(axis=1).iloc[1:]
    net = gross - cost.loc[gross.index]
    btc = ret["BTCUSDT"].loc[gross.index]
    invested = (w.shift(1).sum(axis=1).loc[gross.index] > 0).mean()
    print(f"\n{gross.index[0]:%Y-%m-%d} -> {gross.index[-1]:%Y-%m-%d}, {px.shape[1]} coins, invested {invested:.0%} of days\n")
    print(f"{'':<26}{'CAGR%':>8}{'vol%':>7}{'Sharpe':>8}{'maxDD%':>8}")
    for name, x in (("rotation (net of costs)", net), ("rotation (gross)", gross), ("BTC buy & hold", btc)):
        s = stats(x); print(f"{name:<26}{s['cagr']:>8.1f}{s['vol']:>7.1f}{s['sharpe']:>8.2f}{s['maxdd']:>8.1f}")
    yr = pd.DataFrame({"rotation": net.groupby(net.index.year).apply(lambda g: (1 + g).prod() - 1) * 100,
                       "BTC": btc.groupby(btc.index.year).apply(lambda g: (1 + g).prod() - 1) * 100}).round(1)
    print("\nper year %:\n" + yr.T.to_string())
    last = w.iloc[-1]; print("\nholding now:", {k[:-4]: round(v, 2) for k, v in last.items() if v > 0} or "cash (no coin qualifies)")
    rng = np.random.default_rng(0); x = net.values; n = len(x); shp = []
    for _ in range(3000):
        idx = np.concatenate([np.arange(s, s + 20) % n for s in rng.integers(0, n, n // 20 + 1)])[:n]; y = x[idx]
        shp.append(y.mean() / y.std() * np.sqrt(365) if y.std() > 0 else 0)
    print(f"bootstrap 95% CI of net Sharpe: [{np.percentile(shp, 2.5):+.2f}, {np.percentile(shp, 97.5):+.2f}]")


if __name__ == "__main__":
    main()
