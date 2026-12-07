#!/usr/bin/env python
"""Download daily ECB reference rates (Frankfurter, free) and build the 6 major USD pairs.

    python scripts/fetch_fx_history.py --since 2004-01-01          -> data/fx_ecb/majors_daily.csv
Daily fixings (~14:15 CET), not tradable closes and no high/low: fine for a daily trend test, NOT for execution.
"""
from __future__ import annotations

import argparse
import time
from pathlib import Path

import pandas as pd
import requests

HOST = "https://api.frankfurter.dev/v1"
SYMS = ["USD", "GBP", "JPY", "AUD", "CAD", "CHF"]


def fetch(since: str, until: str) -> pd.DataFrame:
    rows = {}
    for y in range(pd.Timestamp(since).year, pd.Timestamp(until).year + 1):
        a, b = max(pd.Timestamp(since), pd.Timestamp(f"{y}-01-01")), min(pd.Timestamp(until), pd.Timestamp(f"{y}-12-31"))
        for attempt in range(4):
            try:
                r = requests.get(f"{HOST}/{a:%Y-%m-%d}..{b:%Y-%m-%d}", params={"base": "EUR", "symbols": ",".join(SYMS)}, timeout=30)
                r.raise_for_status(); rows.update(r.json()["rates"]); break
            except Exception:  # noqa: BLE001
                time.sleep(3)
    d = pd.DataFrame(rows).T.astype(float)
    d.index = pd.to_datetime(d.index); d = d.sort_index()
    out = pd.DataFrame({"EURUSD": d["USD"], "GBPUSD": d["USD"] / d["GBP"], "USDJPY": d["JPY"] / d["USD"],
                        "AUDUSD": d["USD"] / d["AUD"], "USDCAD": d["CAD"] / d["USD"], "USDCHF": d["CHF"] / d["USD"]})
    return out.dropna()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", default="2004-01-01"); ap.add_argument("--until", default=pd.Timestamp.today().strftime("%Y-%m-%d"))
    ap.add_argument("--out", default="data/fx_ecb/majors_daily.csv")
    a = ap.parse_args()
    df = fetch(a.since, a.until)
    Path(a.out).parent.mkdir(parents=True, exist_ok=True); df.to_csv(a.out)
    print(f"{len(df)} days {df.index[0]:%Y-%m-%d} -> {df.index[-1]:%Y-%m-%d}; pairs {list(df.columns)}; saved {a.out}")
