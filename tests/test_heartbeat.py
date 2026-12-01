import json
from datetime import datetime, timezone
from types import SimpleNamespace

import dublin_bot.heartbeat as hb


def S(tmp, **kw):
    return SimpleNamespace(**{"notify_heartbeat_hour": 9, "journal_path": tmp / "j.jsonl", **kw})


def _journal(tmp, n=3, order=False):
    now = datetime.now(timezone.utc).isoformat()
    rows = [{"timestamp": now, "symbol": "BTC/USD", "signal": {"action": "WAIT", "reason": "chop"},
             "order_id": ("9" if order and i == 0 else None)} for i in range(n)]
    (tmp / "j.jsonl").write_text("\n".join(json.dumps(r) for r in rows))


def test_sends_once_per_day_after_the_hour(tmp_path, monkeypatch):
    sent = []
    monkeypatch.setattr(hb, "notify", lambda s, t, m, urgent=False: sent.append(m) or True)
    _journal(tmp_path, 3, order=True)
    st = tmp_path / "hb.json"
    cur = {"decision": {"symbol": "BTC/USD", "signal": {"action": "WAIT", "reason": "chop (adx=18.8)"}}}
    assert not hb.maybe_heartbeat(S(tmp_path), cur, now_local=datetime(2026, 12, 1, 8, 59), state_path=st)   # too early
    assert hb.maybe_heartbeat(S(tmp_path), cur, now_local=datetime(2026, 12, 1, 9, 5), state_path=st)
    assert not hb.maybe_heartbeat(S(tmp_path), cur, now_local=datetime(2026, 12, 1, 15, 0), state_path=st)   # same day
    assert hb.maybe_heartbeat(S(tmp_path), cur, now_local=datetime(2026, 12, 2, 9, 1), state_path=st)        # next day
    assert len(sent) == 2 and "3 cycles, 1 order(s)" in sent[0] and "chop (adx=18.8)" in sent[0]


def test_off_switch_and_failed_send_does_not_mark_the_day(tmp_path, monkeypatch):
    st = tmp_path / "hb.json"
    monkeypatch.setattr(hb, "notify", lambda *a, **k: False)                  # nothing went out
    assert not hb.maybe_heartbeat(S(tmp_path), None, now_local=datetime(2026, 12, 1, 10), state_path=st)
    assert not st.exists()                                                      # will retry next cycle
    assert not hb.maybe_heartbeat(S(tmp_path, notify_heartbeat_hour=-1), None,
                                  now_local=datetime(2026, 12, 1, 10), state_path=st)


def test_compose_ignores_old_cycles_and_missing_journal(tmp_path):
    old = {"timestamp": "2020-01-01T00:00:00+00:00", "signal": {"action": "WAIT"}, "order_id": "1"}
    assert "0 cycles, 0 order(s)" in hb.compose([old], None, datetime.now(timezone.utc))
    assert hb.compose([], None, datetime.now(timezone.utc)).endswith("no decision yet")
