import argparse
import json

import numpy as np
import pandas as pd
import pytest

from dublin_bot.quant_terminal import candidate, indicators, report, risk_math, setups

STEP = 3600
END = 2_000_000_000


def bars():
    close = np.linspace(100, 130, 220)
    return pd.DataFrame({"time": END - np.arange(220, 0, -1) * STEP,
                         "open": close - .1, "high": close + 1,
                         "low": close - 1, "close": close,
                         "volume": np.full(220, 2000.)})


def test_strict_atr_filter():
    df = indicators(bars(), 60, END)
    df.loc[df.index[-1], "rsi"] = 55
    for atr in (3.98, 4.0, 5.0, 5.01):
        df.loc[df.index[-1], "atr_pct"] = atr
        assert not candidate(df, 4, 5, 1000)["qualified"]
    df.loc[df.index[-1], "atr_pct"] = 4.5
    assert candidate(df, 4, 5, 1000)["qualified"]


def test_closed_bars_and_stale_data():
    raw = bars()
    unfinished = raw.iloc[-1:].copy()
    unfinished["time"] = END
    unfinished["close"] = unfinished["high"]
    df = indicators(pd.concat([raw, unfinished]), 60, END)
    assert df.iloc[-1].time == END - STEP
    with pytest.raises(ValueError, match="Stale"):
        indicators(raw, 60, END + STEP)
    with pytest.raises(ValueError, match="contiguous"):
        indicators(raw.drop(index=100), 60, END)


def test_risk_calculations_and_costs():
    free = risk_math(20.21, 19.01, 22.62, 100000, 1, 0)
    assert free["reward_to_risk"] == pytest.approx(2.41 / 1.2)
    assert free["stop_based_loss"] <= 1000
    cost = risk_math(20.21, 19.01, 22.62, 100000, 1, 30)
    assert cost["reward_to_risk"] < free["reward_to_risk"]
    assert cost["capital_with_cost"] <= 25000
    with pytest.raises(ValueError):
        risk_math(20, 19, 22, 100, 2, 0)


def test_strategy_record_is_reproducible():
    df = indicators(bars(), 60, END)
    i = df.index[-1]
    df.loc[i, "relative_volume"] = 2
    df.loc[i, "close"] = df.high.iloc[-21:-1].max() + 1
    result = setups(df, "VETUSD", "fixture", 1000, 1, 30)
    assert result and result == setups(df, "VETUSD", "fixture", 1000, 1, 30)
    s = result[0]
    assert s["status"] == "UNVALIDATED"
    assert s["sizing"] == risk_math(s["entry_reference"], s["stop"], s["target"],
                                   1000, 1, 30)


def test_report_refuses_missing_data_and_preserves_filters(tmp_path):
    bars().to_csv(tmp_path / "VETUSD.csv", index=False)
    args = argparse.Namespace(data=tmp_path, symbols=["VETUSD", "XLMUSD"],
                              venue="binanceus", minutes=60, as_of=END,
                              atr_min=4., atr_max=5., min_quote_volume=1000.,
                              equity=100., risk_pct=1., cost_bps=30.)
    result = report(args)
    assert result["status"] == "PARTIAL_DATA"
    assert result["ranked_symbols"] == []
    assert result["errors"][0]["symbol"] == "XLMUSD"
    assert result["filters"]["atr_min_exclusive"] == 4
    assert result["assets"][0]["setups"] == []
    json.dumps(result, allow_nan=False)
