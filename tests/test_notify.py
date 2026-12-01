from types import SimpleNamespace

import pytest

import dublin_bot.notify as nt


def S(**kw):
    return SimpleNamespace(**{"notify_ntfy_topic": "", "notify_local": False, **kw})


def test_ntfy_posts_minimal_message_to_the_private_topic(monkeypatch):
    seen = {}

    class R:
        ok = True

    def fake_post(url, data=None, timeout=None, headers=None):
        seen.update(url=url, data=data, headers=headers)
        return R()
    monkeypatch.setattr(nt.requests, "post", fake_post)
    assert nt.notify(S(notify_ntfy_topic="mayo-secret-abc"), "Bot BUY", "Bought BTCUSDT: ~$5.00") is True
    assert seen["url"] == "https://ntfy.sh/mayo-secret-abc" and seen["data"] == b"Bought BTCUSDT: ~$5.00"
    assert seen["headers"]["Title"] == "Bot BUY" and seen["headers"]["Priority"] == "3"
    nt.notify(S(notify_ntfy_topic="t"), "x", "y", urgent=True)
    assert seen["headers"]["Priority"] == "5"


def test_notify_never_raises_and_off_means_off(monkeypatch):
    monkeypatch.setattr(nt.requests, "post", lambda *a, **k: (_ for _ in ()).throw(OSError("net down")))
    assert nt.notify(S(notify_ntfy_topic="t"), "x", "y") is False       # swallowed
    called = []
    monkeypatch.setattr(nt.requests, "post", lambda *a, **k: called.append(1))
    assert nt.notify(S(), "x", "y") is False and not called             # no topic -> no network


def test_mac_banner_only_on_darwin(monkeypatch):
    ran = []
    monkeypatch.setattr(nt.subprocess, "run", lambda *a, **k: ran.append(a[0]))
    monkeypatch.setattr(nt.platform, "system", lambda: "Linux")
    assert nt.notify(S(notify_local=True), "t", "m") is False and not ran
    monkeypatch.setattr(nt.platform, "system", lambda: "Darwin")
    assert nt.notify(S(notify_local=True), 'a"b', 'c"d') is True
    assert ran[0][0] == "osascript" and '\\"' in ran[0][2]            # quotes escaped
