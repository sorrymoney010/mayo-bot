"""Read-only status snapshot for the Binance bot: loop alive?, recent decisions, balance, orders.

Run:  bash scripts/run_binance.sh status      (places no orders, prints no keys)
"""
from __future__ import annotations

import json
import subprocess
from collections import Counter
from pathlib import Path
from typing import Any

from .config import Settings
from .errors import BrokerError


def read_decisions(path: Path, limit: int = 200) -> list[dict]:
    """Last ``limit`` journal records (bad lines are skipped, a missing file is just empty)."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()[-limit:]
    except OSError:
        return []
    out = []
    for ln in lines:
        try:
            out.append(json.loads(ln))
        except ValueError:
            continue
    return out


def summarize(records: list[dict], show: int = 5) -> dict:
    acts = Counter()
    orders = []
    for r in records:
        sig = r.get("signal") or {}
        acts[str(sig.get("action", "?"))] += 1
        if r.get("order_id"):
            orders.append(r)
    recent = []
    for r in records[-show:]:
        sig = r.get("signal") or {}
        recent.append({"time": str(r.get("timestamp", ""))[:19].replace("T", " "), "symbol": r.get("symbol"),
                       "action": sig.get("action"), "why": str(sig.get("reason", ""))[:90],
                       "order_id": r.get("order_id")})
    return {"cycles": len(records), "actions": dict(acts), "orders": len(orders), "recent": recent,
            "last_order": ({"time": str(orders[-1].get("timestamp", ""))[:19], "symbol": orders[-1].get("symbol"),
                            "order_id": orders[-1].get("order_id")} if orders else None)}


def loop_running() -> bool | None:
    try:
        r = subprocess.run(["pgrep", "-f", "run_binance_loop.sh"], capture_output=True, text=True, timeout=5)
        return r.returncode == 0 and bool(r.stdout.strip())
    except (OSError, subprocess.SubprocessError):
        return None


def run(settings: Settings, gateway: Any | None = None) -> int:
    from .engine import build_gateway
    print("BINANCE BOT STATUS (read-only)\n" + "-" * 60)
    live = (not settings.paper_trading) and (not settings.dry_run) and settings.allow_live_trading
    print(f"mode ........ {'LIVE (orders are sent)' if live else 'LOCKED (paper/dry-run)'}")
    lr = loop_running()
    print(f"loop ........ {'RUNNING' if lr else ('NOT running' if lr is False else 'unknown')}")
    print(f"strategy .... {settings.strategy} {settings.timeframe_minutes}m, coins {settings.universe_allowlist}, "
          f"budget ${settings.strategy_equity_usd:g}")

    s = summarize(read_decisions(Path(settings.journal_path)))
    print(f"\ncycles logged (last 200): {s['cycles']}   actions: {s['actions']}   orders placed: {s['orders']}")
    if s["last_order"]:
        print(f"last order: {s['last_order']}")
    print("recent decisions:")
    for r in s["recent"] or [{"time": "-", "symbol": "-", "action": "no cycles logged yet", "why": "", "order_id": None}]:
        print(f"  {r['time']}  {str(r['symbol']):<8} {str(r['action']):<5} {r['why']}"
              + (f"  [order {r['order_id']}]" if r["order_id"] else ""))

    t6 = Path("logs/trend6_live_status.json")
    if t6.exists():
        try:
            d = json.loads(t6.read_text())
            print(f"\nTREND-6 live book: {'LIVE' if d.get('live') else 'dry run'}, decided day {d.get('day')}, equity ~${d.get('equity')}, "
                  f"targets {d.get('targets')}, signals {d.get('signals')}, units {d.get('units')}, killed {d.get('killed')}")
        except (OSError, ValueError):
            pass
    print("\nexchange:")
    try:
        gw = gateway or build_gateway(settings)
        bal = gw.balances()
        quote = getattr(gw, "_quote", "USDT")
        print(f"  free {quote}: {bal.get(quote, 0):.2f}   other assets: "
              f"{ {k: round(v, 8) for k, v in bal.items() if k not in ('USDT', 'USD', 'USDC')} }")
        pos = gw.positions()
        print(f"  open positions: {[(p['symbol'], p['quantity'], p['average_entry']) for p in pos] or 'none'}")
        oo = gw.orders()
        print(f"  open orders: {len(oo)}")
        try:
            lists = gw._signed("/api/v3/openOrderList")
            oco = [x for x in (lists if isinstance(lists, list) else []) if str(x.get("listClientOrderId", "")).startswith("dublin-oco-")]
            print(f"  protective OCO stops resting: {len(oco)}" + ("" if oco or not pos else "   <-- POSITION WITHOUT A RESTING STOP"))
        except BrokerError:
            print("  protective OCO stops: could not read")
    except BrokerError as e:
        print(f"  could not read exchange: {e}")
        return 1
    return 0
