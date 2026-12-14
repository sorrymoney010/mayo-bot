"""TREND-6 LIVE executor: Binance.US spot, BTC + ETH, daily trend ensemble (the frozen rules from ``trend6.py``).

Rules (unchanged from the verified paper runner): after each 00:00 UTC daily close, per coin six yes/no signals on closes
(close > SMA50/100/200, 7/14/28-day return > 0); target weight = 50% x yes/6 of BOOK equity; a coin trades only when its target
CHANGES (drift is never traded); sells first, then buys; spot long-only; no price stop (the rule's exit is the signal itself).
Differences from paper, all deliberate: real market orders, real fills, bot-owned units only (never touches other holdings),
daily bars from Binance.US USDT pairs (same history, no 2023-25 USD-pair gap), and a K-DD kill: if book equity falls 45% from
its peak, no new buys (exits still run).

Safety: orders are only sent when the gateway's four live locks are open AND TREND6_LIVE=true; otherwise it is a dry run that
logs what it WOULD do. It refuses to run beside the regime_trend bot (one bot places orders).
"""
from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import pandas as pd
import requests

from .errors import BrokerError
from .notify import notify
from .trend6 import MIN_NOTIONAL, NEED, signals_at

COINS = ("BTC", "ETH")
HOST = "https://api.binance.us"
KILL_DD = 0.45
FEE = 0.0010                       # conservative planning fee (Binance.US taker) for sizing buys only
D1 = pd.Timedelta(days=1)


def _get(path: str, **p) -> Any:
    for i in range(4):
        try:
            r = requests.get(HOST + path, params=p, timeout=20); r.raise_for_status(); return r.json()
        except Exception:  # noqa: BLE001
            time.sleep(2 * (i + 1))
    raise BrokerError(f"Binance.US GET {path} failed")


def fetch_closes(coin: str, now: pd.Timestamp, get: Callable = _get) -> pd.Series:
    """Daily closes indexed by bar-OPEN date (UTC midnight), fully closed bars only."""
    k = get("/api/v3/klines", symbol=f"{coin}USDT", interval="1d", limit=500)
    rows = {pd.Timestamp(x[0], unit="ms").normalize(): float(x[4]) for x in k if int(x[6]) / 1000 < now.timestamp()}
    return pd.Series(rows).sort_index()


def _read(p: Path, default):
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return default


def _write(p: Path, obj) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp"); tmp.write_text(json.dumps(obj, indent=1, default=str)); tmp.replace(p)


class Trend6Live:
    def __init__(self, settings: Any, gateway: Any, *, state_path: Path = Path("logs/trend6_live.json"),
                 now: Callable[[], pd.Timestamp] | None = None, fetch: Callable | None = None, live: bool | None = None) -> None:
        self.s, self.gw, self.sp = settings, gateway, Path(state_path)
        self.now = now or (lambda: pd.Timestamp.now(tz="UTC").tz_localize(None))
        self.fetch = fetch or fetch_closes
        self.live = bool(getattr(gateway, "order_submission_enabled", False)) and bool(getattr(settings, "trend6_live", False)) \
            if live is None else live

    # ── state ──
    def _state(self, equity_seed: float) -> dict:
        st = _read(self.sp, None)
        if st is None:
            st = {"created": str(self.now()), "budget": equity_seed, "cash": equity_seed, "units": {c: 0.0 for c in COINS},
                  "last_target": {c: 0.0 for c in COINS}, "last_decision_day": None, "peak": equity_seed,
                  "killed": None, "fills": 0}
        return st

    def _prices(self) -> dict:
        return {c: float(self.gw.get_ticker_for(f"{c}/USD")["last"]) for c in COINS}

    def _free(self, bal: dict, asset: str) -> float:
        return float(bal.get(asset, 0.0))

    def run_cycle(self) -> dict:
        now = self.now()
        day = now.normalize() - D1                                   # last fully closed UTC day
        quote = getattr(self.gw, "_quote", "USDT")
        bal = self.gw.balances() if self.live or getattr(self.gw, "_key", "") else {}
        seed = min(float(self.s.strategy_equity_usd), self._free(bal, quote)) if self.live and bal else float(self.s.strategy_equity_usd)
        st = self._state(seed)
        if st["last_decision_day"] == str(day.date()):
            return {"ok": True, "status": "already_decided", "day": str(day.date()), "live": self.live}
        closes = {c: self.fetch(c, now) for c in COINS}
        sig = {}
        for c in COINS:
            s = signals_at(closes[c], day)
            if s is None:
                return {"ok": False, "status": "not_enough_history", "coin": c, "need": NEED, "have": int(len(closes[c]))}
            sig[c] = s
        px = self._prices()
        equity = st["cash"] + sum(st["units"][c] * px[c] for c in COINS)
        st["peak"] = max(st["peak"], equity)
        if st["killed"] is None and equity / st["peak"] - 1 <= -KILL_DD:
            st["killed"] = {"rule": "K-DD", "at": str(now), "equity": round(equity, 4), "peak": round(st["peak"], 4)}
            notify(self.s, "Trend6 KILLED", f"Drawdown {KILL_DD:.0%} from peak: no new buys. Exits still run.", urgent=True)
        targets = {c: sig[c]["weight"] for c in COINS}
        plan, errors = [], []
        for c in sorted(COINS, key=lambda c: targets[c] - st["last_target"][c]):           # sells first
            if abs(targets[c] - st["last_target"][c]) < 1e-12:
                continue                                                                      # band: drift is never traded
            want, cur = targets[c] * equity, st["units"][c] * px[c]
            notional = -cur if targets[c] == 0.0 and st["units"][c] > 0 else want - cur
            if notional > 0:
                if st["killed"] is not None:
                    plan.append({"coin": c, "action": "skip_killed", "notional": round(notional, 4)}); continue
                notional = min(notional, max(st["cash"], 0.0) / (1 + FEE))
            if abs(notional) < max(MIN_NOTIONAL, 1.0):
                plan.append({"coin": c, "action": "skip_min_notional", "notional": round(notional, 4)}); continue
            order = {"coin": c, "action": "BUY" if notional > 0 else "SELL", "notional": round(abs(notional), 4),
                     "target": targets[c], "price": px[c]}
            plan.append(order)
            if not self.live:
                continue
            try:
                self.gw.settings.symbol = f"{c}/USD"
                if notional > 0:
                    self.gw.buy_notional(round(notional, 2))
                    f = self.gw.last_binance_fill
                    st["cash"] -= f["quote"] + f["fee_quote"]; st["units"][c] += f["qty"] - f["fee_base"]
                else:
                    qty = min(st["units"][c], self._free(self.gw.balances(), c))
                    self.gw.close_position(quantity=qty)
                    f = self.gw.last_binance_fill
                    st["cash"] += f["quote"] - f["fee_quote"]; st["units"][c] = max(0.0, st["units"][c] - f["qty"])
                    if targets[c] == 0.0 and st["units"][c] * px[c] < 1.0:
                        st["units"][c] = 0.0
                st["fills"] += 1; order["fill"] = f
                notify(self.s, f"Trend6 {order['action']}", f"{c}: {order['action'].lower()} ~${f['quote']:.2f} "
                       f"(target weight {targets[c]:.2f}, {sig[c]['yes']}/6 signals).")
            except BrokerError as e:
                errors.append(f"{c}: {e}")
                if st.get("fail_notice_day") != str(now.date()):                       # one urgent alert per day, not one per cycle
                    notify(self.s, "Trend6 ORDER FAILED", f"{c}: {str(e)[:120]}", urgent=True)
                    st["fail_notice_day"] = str(now.date())
                break
            st["last_target"][c] = targets[c]; _write(self.sp, st)                         # persist after every real fill
        if self.live and not errors:
            for c in COINS:
                if abs(targets[c] - st["last_target"][c]) < 1e-12 or any(p["coin"] == c and p["action"].startswith("skip") for p in plan):
                    st["last_target"][c] = targets[c]                                          # skipped coins still adopt the target (band)
            st["last_decision_day"] = str(day.date())
        out = {"ok": not errors, "day": str(day.date()), "live": self.live, "targets": targets,
               "signals": {c: sig[c]["yes"] for c in COINS}, "equity": round(equity, 4), "plan": plan,
               "killed": st["killed"], "errors": errors}
        if self.live:
            _write(self.sp, st)
        _write(self.sp.with_name("trend6_live_status.json"), {**out, "at": str(now), "cash": st["cash"], "units": st["units"]})
        with self.sp.with_name("trend6_live_decisions.jsonl").open("a") as h:
            h.write(json.dumps({**out, "at": str(now)}, default=str) + "\n")
        return out


def heartbeat(settings: Any, res: dict, state: dict | None, *, now_local: datetime | None = None,
              path: Path = Path("logs/trend6_heartbeat.json")) -> bool:
    """One 'Trend6 alive' ping per local day after NOTIFY_HEARTBEAT_HOUR. Silence means the loop or Mac is down."""
    hour = int(getattr(settings, "notify_heartbeat_hour", 9))
    now_local = now_local or datetime.now()
    if hour < 0 or now_local.hour < hour:
        return False
    today = now_local.strftime("%Y-%m-%d")
    if _read(path, {}).get("last") == today:
        return False
    eq = res.get("equity"); t = res.get("targets") or {}
    msg = (f"Trend6 alive ({'LIVE' if res.get('live') else 'dry run'}). Equity ~${eq}. Targets: "
           + ", ".join(f"{c} {w:.2f}" for c, w in t.items()) + f". Fills so far: {(state or {}).get('fills', 0)}.")
    if notify(settings, "Trend6 alive", msg):
        _write(path, {"last": today}); return True
    return False


def run(settings: Any) -> int:
    """CLI entry: one cycle. Dry run unless every live lock is open AND TREND6_LIVE=true."""
    from .binance_gateway import BinanceGateway
    from .instance import ledger_owner_ok
    if not ledger_owner_ok():
        print("REFUSE: MAYO_LEDGER_OWNER!=1 (run via scripts/run_binance.sh)"); return 3
    live_flags = (not settings.paper_trading) and (not settings.dry_run) and settings.allow_live_trading
    if live_flags and not getattr(settings, "trend6_live", False):
        print("REFUSE: live flags are open but TREND6_LIVE is not true. Stop the regime bot and set TREND6_LIVE=true first."); return 3
    s2 = settings.model_copy(update={"binance_exchange_stop": False})        # Trend6 has no price stop by design
    gw = BinanceGateway(s2, allow_order_submission=live_flags)
    res = Trend6Live(s2, gw).run_cycle()
    print(json.dumps(res, indent=2, default=str))
    try:
        if res.get("ok"):
            heartbeat(s2, res if res.get("targets") else _read(Path("logs/trend6_live_status.json"), {}),
                      _read(Path("logs/trend6_live.json"), None))
    except Exception:  # noqa: BLE001 - alerts never affect trading
        pass
    return 0 if res.get("ok") else 1
