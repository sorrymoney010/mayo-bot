import numpy as np
import pandas as pd
import pytest

import dublin_bot.trend6_live as t6
from dublin_bot.errors import BrokerError

NOW = pd.Timestamp("2026-12-14 12:00")          # last closed day = 2026-12-13
DAY = pd.Timestamp("2026-12-13")


def series(kind: str) -> pd.Series:
    idx = pd.date_range(end=DAY, periods=260, freq="D")
    if kind == "up":                              # all 6 signals yes
        v = 100 * np.exp(np.linspace(0, 1.2, 260))
    elif kind == "down":                          # all 6 signals no
        v = 100 * np.exp(np.linspace(1.2, 0, 260))
    elif kind == "half":                          # long rise, then a 2% fade: 3 SMA signals yes, 3 momentum signals no -> weight 0.25
        a = 100 * np.exp(np.linspace(0, np.log(6.0), 230)); v = np.r_[a, np.linspace(a[-1], a[-1] * 0.98, 30)]
    return pd.Series(v, index=idx)


class GW:
    order_submission_enabled = True
    _quote = "USDT"
    _key = "k"

    def __init__(self, prices=None, usdt=100.0, fail=None):
        self.px = prices or {"BTC": 50_000.0, "ETH": 2_000.0}
        self.usdt, self.fail, self.calls = usdt, fail, []
        self.settings = type("S", (), {"symbol": "BTC/USD"})()
        self.last_binance_fill = None
        self.held = {"BTC": 0.0, "ETH": 0.0}

    def balances(self): return {"USDT": self.usdt, **{k: v for k, v in self.held.items()}}
    def get_ticker_for(self, sym): return {"last": self.px[sym.split("/")[0]]}

    def buy_notional(self, n, **kw):
        c = self.settings.symbol.split("/")[0]
        if self.fail == c: raise BrokerError("boom")
        q = n / self.px[c]; self.held[c] += q * 0.999; self.usdt -= n
        self.calls.append(("BUY", c, n)); self.last_binance_fill = {"qty": q, "quote": n, "fee_base": q * 0.001, "fee_quote": 0.0}

    def close_position(self, quantity=None, **kw):
        c = self.settings.symbol.split("/")[0]
        if self.fail == c: raise BrokerError("boom")
        q = quantity; self.held[c] -= q; v = q * self.px[c]; self.usdt += v * 0.999
        self.calls.append(("SELL", c, v)); self.last_binance_fill = {"qty": q, "quote": v, "fee_base": 0.0, "fee_quote": v * 0.001}


S = type("S", (), {"strategy_equity_usd": 25.0, "trend6_live": True, "notify_ntfy_topic": "", "notify_local": False})()


def mk(tmp, kinds, gw=None, now=NOW, live=True):
    gw = gw or GW()
    return t6.Trend6Live(S, gw, state_path=tmp / "t6.json", now=lambda: now,
                         fetch=lambda c, n: series(kinds[c]), live=live), gw


def test_bullish_entry_buys_both_coins_to_half_weight_each(tmp_path):
    cy, gw = mk(tmp_path, {"BTC": "up", "ETH": "up"})
    r = cy.run_cycle()
    assert r["ok"] and r["targets"] == {"BTC": 0.5, "ETH": 0.5}
    buys = [c for c in gw.calls if c[0] == "BUY"]
    assert len(buys) == 2 and all(abs(n - 12.5) < 0.05 for *_, n in buys)       # 50% of $25 each
    again = cy.run_cycle()
    assert again["status"] == "already_decided" and len(gw.calls) == 2           # once per day


def test_partial_step_sells_only_the_coin_whose_target_changed(tmp_path):
    cy, gw = mk(tmp_path, {"BTC": "up", "ETH": "up"}); cy.run_cycle(); gw.calls.clear()
    cy2, _ = mk(tmp_path, {"BTC": "half", "ETH": "up"}, gw=gw, now=NOW + pd.Timedelta(days=1))
    # fetch returns same-shaped series ending at the previous day; shift the index by one day
    cy2.fetch = lambda c, n: series({"BTC": "half", "ETH": "up"}[c]).shift(1, freq="D")
    r = cy2.run_cycle()
    assert [c[:2] for c in gw.calls] == [("SELL", "BTC")] and r["targets"]["BTC"] == 0.25 and r["targets"]["ETH"] == 0.5


def test_full_exit_sells_everything_owned_and_cash_returns(tmp_path):
    cy, gw = mk(tmp_path, {"BTC": "up", "ETH": "up"}); cy.run_cycle(); gw.calls.clear()
    cy2, _ = mk(tmp_path, {"BTC": "down", "ETH": "down"}, gw=gw, now=NOW + pd.Timedelta(days=1))
    cy2.fetch = lambda c, n: series("down").shift(1, freq="D")
    cy2.run_cycle()
    assert sorted(c[1] for c in gw.calls) == ["BTC", "ETH"] and all(c[0] == "SELL" for c in gw.calls)
    st = t6._read(tmp_path / "t6.json", None)
    assert st["units"] == {"BTC": 0.0, "ETH": 0.0} and 23 < st["cash"] < 26


def test_dry_run_places_no_orders_and_writes_no_book(tmp_path):
    cy, gw = mk(tmp_path, {"BTC": "up", "ETH": "up"}, live=False)
    r = cy.run_cycle()
    assert gw.calls == [] and any(p["action"] == "BUY" for p in r["plan"]) and not (tmp_path / "t6.json").exists()


def test_tiny_book_skips_below_min_notional_but_adopts_target(tmp_path):
    s = type("S", (), {"strategy_equity_usd": 1.5, "trend6_live": True, "notify_ntfy_topic": "", "notify_local": False})()
    gw = GW(usdt=1.5); cy = t6.Trend6Live(s, gw, state_path=tmp_path / "t6.json", now=lambda: NOW,
                                           fetch=lambda c, n: series("up"), live=True)
    r = cy.run_cycle()
    assert gw.calls == [] and all(p["action"] == "skip_min_notional" for p in r["plan"])


def test_kill_switch_blocks_buys_after_45pct_drawdown(tmp_path):
    cy, gw = mk(tmp_path, {"BTC": "up", "ETH": "up"})
    st = {"created": "x", "budget": 25, "cash": 10.0, "units": {"BTC": 0.0, "ETH": 0.0}, "last_target": {"BTC": 0.0, "ETH": 0.0},
          "last_decision_day": None, "peak": 25.0, "killed": None, "fills": 0}
    t6._write(tmp_path / "t6.json", st)
    r = cy.run_cycle()
    assert r["killed"]["rule"] == "K-DD" and gw.calls == [] and all(p["action"] == "skip_killed" for p in r["plan"])


def test_order_failure_is_reported_and_day_is_not_marked_done(tmp_path):
    cy, gw = mk(tmp_path, {"BTC": "up", "ETH": "up"}, gw=GW(fail="BTC"))
    r = cy.run_cycle()
    assert not r["ok"] and r["errors"] and (t6._read(tmp_path / "t6.json", {}).get("last_decision_day") is None)


def test_never_sells_more_than_the_bot_owns(tmp_path):
    gw = GW(); gw.held["BTC"] = 5.0                     # the user's own BTC in the account must be left alone
    cy, _ = mk(tmp_path, {"BTC": "up", "ETH": "up"}, gw=gw); cy.run_cycle(); gw.calls.clear()
    cy2, _ = mk(tmp_path, {"BTC": "down", "ETH": "down"}, gw=gw, now=NOW + pd.Timedelta(days=1))
    cy2.fetch = lambda c, n: series("down").shift(1, freq="D"); cy2.run_cycle()
    assert gw.held["BTC"] >= 4.99                       # sold only what it bought (~0.00025), not the user's 5 BTC


def test_regime_loop_refuses_to_run_when_trend6_live(monkeypatch, capsys):
    import sys

    import dublin_bot.cli as cli
    monkeypatch.setenv("TREND6_LIVE", "true"); monkeypatch.setenv("MAYO_LEDGER_OWNER", "1")
    monkeypatch.setattr(sys, "argv", ["dublin-bot", "run-once"])
    assert cli.main() == 3 and "one bot places orders" in capsys.readouterr().out


def test_heartbeat_once_per_local_day(tmp_path, monkeypatch):
    from datetime import datetime
    sent = []
    monkeypatch.setattr(t6, "notify", lambda s, t, m, urgent=False: sent.append(m) or True)
    P = tmp_path / "hb.json"; st = {"fills": 2}
    res = {"equity": 25.3, "live": True, "targets": {"BTC": 0.0833, "ETH": 0.0}}
    assert not t6.heartbeat(S, res, st, now_local=datetime(2026, 12, 14, 8), path=P)       # before 9am
    assert t6.heartbeat(S, res, st, now_local=datetime(2026, 12, 14, 9, 30), path=P)
    assert not t6.heartbeat(S, res, st, now_local=datetime(2026, 12, 14, 20), path=P)      # same day
    assert t6.heartbeat(S, res, st, now_local=datetime(2026, 12, 15, 9, 5), path=P)
    assert len(sent) == 2 and "LIVE" in sent[0] and "Fills so far: 2" in sent[0]


def test_run_refuses_when_live_flags_open_but_trend6_not_enabled(monkeypatch, capsys):
    from dublin_bot.config import Settings
    s = Settings(_env_file=None, broker="binance", paper_trading=False, dry_run=False, allow_live_trading=True,
                 live_risk_acknowledgement="I_ACCEPT_LIVE_TRADING_RISK", trend6_live=False)
    monkeypatch.setenv("MAYO_LEDGER_OWNER", "1")
    assert t6.run(s) == 3 and "TREND6_LIVE is not true" in capsys.readouterr().out


def test_failure_alert_is_sent_once_per_day(tmp_path, monkeypatch):
    sent = []
    monkeypatch.setattr(t6, "notify", lambda s, ti, m, urgent=False: sent.append(ti))
    cy, gw = mk(tmp_path, {"BTC": "up", "ETH": "up"}, gw=GW(fail="BTC"))
    cy.run_cycle(); cy.run_cycle(); cy.run_cycle()
    assert sent.count("Trend6 ORDER FAILED") == 1
