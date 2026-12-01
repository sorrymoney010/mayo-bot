import json

from dublin_bot.binance_status import read_decisions, run, summarize
from dublin_bot.config import Settings


def _rec(t, act, order=None, why="chop"):
    return {"timestamp": f"2026-12-01T04:{t:02d}:00+00:00", "symbol": "BTC/USD",
            "signal": {"action": act, "reason": why}, "order_id": order}


def test_summarize_counts_actions_orders_and_recent(tmp_path):
    p = tmp_path / "j.jsonl"
    p.write_text("\n".join([json.dumps(_rec(1, "WAIT")), "not json", json.dumps(_rec(2, "BUY", "123", "breakout")),
                            json.dumps(_rec(3, "WAIT"))]) + "\n")
    s = summarize(read_decisions(p))
    assert s["cycles"] == 3 and s["actions"] == {"WAIT": 2, "BUY": 1} and s["orders"] == 1
    assert s["last_order"]["order_id"] == "123" and s["recent"][-1]["action"] == "WAIT"
    assert read_decisions(tmp_path / "missing.jsonl") == []


class GW:
    _quote = "USDT"
    def balances(self): return {"USDT": 26.75, "BTC": 0.0000061}
    def positions(self): return []
    def orders(self): return []
    def _signed(self, path, params=None, **kw): return []


def test_run_prints_a_clean_status_and_never_needs_keys(tmp_path, capsys):
    s = Settings(_env_file=None, broker="binance", journal_path=tmp_path / "j.jsonl", paper_trading=True)
    assert run(s, gateway=GW()) == 0
    out = capsys.readouterr().out
    assert "LOCKED" in out and "free USDT: 26.75" in out and "open positions: none" in out
