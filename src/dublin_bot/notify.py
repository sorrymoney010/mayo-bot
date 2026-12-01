"""Best-effort push alerts. NEVER raises and never blocks trading.

* ntfy.sh  : set NOTIFY_NTFY_TOPIC to a long random topic and subscribe to it in the ntfy phone app.
             The topic name acts as the password, so keep it private.
* macOS    : a local notification banner (NOTIFY_LOCAL=true, default; no-op on other systems).
Messages are deliberately minimal: what happened, which pair, rough size. No keys, no balances.
"""
from __future__ import annotations

import platform
import subprocess
from typing import Any

import requests

NTFY_HOST = "https://ntfy.sh"


def notify(settings: Any, title: str, message: str, *, urgent: bool = False) -> bool:
    """Send an alert on every configured channel. Returns True if at least one channel accepted it."""
    ok = False
    topic = (getattr(settings, "notify_ntfy_topic", "") or "").strip()
    if topic:
        try:
            r = requests.post(f"{NTFY_HOST}/{topic}", data=message.encode("utf-8"), timeout=5,
                              headers={"Title": title, "Priority": "5" if urgent else "3",
                                       "Tags": "rotating_light" if urgent else "chart_with_upwards_trend"})
            ok = ok or r.ok
        except Exception:  # noqa: BLE001 - alerts must never break a trading cycle
            pass
    if getattr(settings, "notify_local", True) and platform.system() == "Darwin":
        try:
            esc = lambda t: t.replace("\\", "\\\\").replace('"', '\\"')  # noqa: E731
            subprocess.run(["osascript", "-e", f'display notification "{esc(message)}" with title "{esc(title)}"'],
                           timeout=5, capture_output=True)
            ok = True
        except Exception:  # noqa: BLE001
            pass
    return ok
