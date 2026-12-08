#!/usr/bin/env python
"""Resumable Dukascopy downloader -> 5-minute mid OHLC for session hours, cached per hour, merged to data/fx_intraday/<PAIR>_5m.csv.gz

    python scripts/fetch_dukascopy.py --pair EURUSD --days 130 --hours 7-16 --max-minutes 20
The host rate-limits hard (HTTP 429 on ~2/3 of requests; successful files take 4-8 s), so this is sequential, retries 429 with a pause,
caches every hour on disk (data/fx_intraday/cache/, gitignored) and STOPS GRACEFULLY at --max-minutes. Re-run to continue.
The merged .csv.gz IS meant to be committed so later runs (fresh containers) keep the progress.
Hours = UTC [start, end). Weekdays only. Prints coverage: never trust a study if 'missing' is large.
bi5 = LZMA 20-byte records: >I ms, >I ask, >I bid, >f ask-vol, >f bid-vol; price scale 1e3 for JPY pairs else 1e5; months are 0-based in the URL.
"""
from __future__ import annotations

import argparse
import lzma
import struct
import time
from pathlib import Path

import pandas as pd
import requests

URL = "https://datafeed.dukascopy.com/datafeed/{p}/{y}/{m:02d}/{d:02d}/{h:02d}h_ticks.bi5"


def fetch_hour(pair: str, ts: pd.Timestamp, deadline: float):
    """("ok", 5-min bars) | ("empty", None) market closed | ("fail", None) retries/deadline exhausted."""
    url = URL.format(p=pair, y=ts.year, m=ts.month - 1, d=ts.day, h=ts.hour)
    for attempt in range(60):
        if time.time() > deadline:
            return "fail", None
        try:
            r = requests.get(url, timeout=30)
            if r.status_code == 404:
                return "empty", None
            if r.status_code == 200:
                if not r.content:
                    return "empty", None
                raw = lzma.decompress(r.content)
                scale = 1e3 if pair.endswith("JPY") else 1e5
                rows = [struct.unpack_from(">IIIff", raw, i * 20) for i in range(len(raw) // 20)]
                d = pd.DataFrame(rows, columns=["ms", "ask", "bid", "av", "bv"])
                d["time"] = ts + pd.to_timedelta(d["ms"], unit="ms")
                d["mid"] = (d.ask + d.bid) / 2 / scale
                d["spr"] = (d.ask - d.bid) / scale / d.mid * 1e4
                g = d.set_index("time").resample("5min")
                out = pd.DataFrame({"open": g.mid.first(), "high": g.mid.max(), "low": g.mid.min(), "close": g.mid.last(),
                                    "spread_bps": g.spr.mean(), "ticks": g.mid.count()}).dropna(subset=["close"])
                return "ok", out
        except (requests.RequestException, lzma.LZMAError):
            pass
        time.sleep(3 + min(attempt, 8))                      # 429 / reset: wait, then try again
    return "fail", None


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pair", default="EURUSD"); ap.add_argument("--days", type=int, default=130)
    ap.add_argument("--hours", default="7-16"); ap.add_argument("--max-minutes", type=float, default=20)
    ap.add_argument("--end", default=None, help="last date (default yesterday UTC)"); ap.add_argument("--out", default="data/fx_intraday")
    a = ap.parse_args()
    h0, h1 = (int(x) for x in a.hours.split("-"))
    end = pd.Timestamp(a.end, tz="UTC") if a.end else (pd.Timestamp.now(tz="UTC").normalize() - pd.Timedelta(days=1))
    days = [d for d in pd.date_range(end - pd.Timedelta(days=a.days * 7 // 5 + 7), end, freq="D") if d.dayofweek < 5][-a.days:]
    want = [d + pd.Timedelta(hours=h) for d in reversed(days) for h in range(h0, h1)]       # newest first
    cache = Path(a.out) / "cache" / a.pair; cache.mkdir(parents=True, exist_ok=True)
    deadline = time.time() + a.max_minutes * 60
    got = skipped = failed = empty = 0
    for ts in want:
        f = cache / f"{ts:%Y%m%d_%H}.csv"
        if f.exists():
            skipped += 1; continue
        if time.time() > deadline:
            break
        st, d = fetch_hour(a.pair, ts, deadline)
        if st == "ok":
            d.to_csv(f); got += 1
        elif st == "empty":
            f.write_text("time,open,high,low,close,spread_bps,ticks\n"); empty += 1
        else:
            failed += 1
    files = sorted(cache.glob("*.csv"))
    parts = [pd.read_csv(f, index_col=0, parse_dates=True) for f in files if f.stat().st_size > 80]
    if parts:
        m = pd.concat(parts).sort_index(); m = m[~m.index.duplicated(keep="last")]
        m.to_csv(Path(a.out) / f"{a.pair}_5m.csv.gz")
        nd = len({i.date() for i in m.index})
    else:
        m, nd = pd.DataFrame(), 0
    have = sum(1 for ts in want if (cache / f"{ts:%Y%m%d_%H}.csv").exists())
    print(f"{a.pair}: this run downloaded {got}, reused {skipped}, market-closed {empty}, failed/not reached {failed + max(0, len(want) - have - failed)}")
    print(f"coverage: {have}/{len(want)} requested hours cached ({have / max(1, len(want)):.0%}); merged {len(m)} five-minute bars over {nd} days -> {a.out}/{a.pair}_5m.csv.gz")


if __name__ == "__main__":
    main()
