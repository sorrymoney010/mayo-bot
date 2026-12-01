"""Once-a-day 'bot is alive' ping. If the daily message stops arriving, the bot (or the Mac) is down."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .binance_status import read_decisions
from .notify import notify


def _parse(ts: str) -> datetime | None:
    try:
        d = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def compose(records: list[dict], current: dict | None, now_utc: datetime) -> str:
    cutoff = now_utc - timedelta(hours=24)
    recent = [r for r in records if (_parse(r.get("timestamp", "")) or cutoff) >= cutoff]
    orders = sum(1 for r in recent if r.get("order_id"))
    cur = ((current or {}).get("decision") or {})
    sig = cur.get("signal") or {}
    last = f"{cur.get('symbol', '?')} {sig.get('action', '?')}: {str(sig.get('reason', ''))[:70]}" if cur else "no decision yet"
    return f"Alive. Last 24h: {len(recent)} cycles, {orders} order(s). Now: {last}"


def maybe_heartbeat(settings: Any, current: dict | None = None, *, now_local: datetime | None = None,
                    state_path: Path = Path("logs/heartbeat.json")) -> bool:
    """Send at most one ping per local day, once the local hour reaches NOTIFY_HEARTBEAT_HOUR (-1 = off)."""
    hour = int(getattr(settings, "notify_heartbeat_hour", 9))
    if hour < 0:
        return False
    now_local = now_local or datetime.now()
    if now_local.hour < hour:
        return False
    today = now_local.strftime("%Y-%m-%d")
    try:
        if json.loads(state_path.read_text()).get("last") == today:
            return False
    except (OSError, ValueError):
        pass
    msg = compose(read_decisions(Path(settings.journal_path)), current, datetime.now(timezone.utc))
    sent = notify(settings, "Bot alive", msg)
    if sent:                                           # only mark the day done if something went out
        try:
            state_path.parent.mkdir(parents=True, exist_ok=True)
            state_path.write_text(json.dumps({"last": today}))
        except OSError:
            pass
    return sent
