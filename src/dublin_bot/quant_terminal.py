"""Read-only quant research terminal. No broker, order, or runner imports.

CSV contract: time (UTC Unix seconds, bar OPEN), open, high, low, close,
volume (base units). One file per instrument, named SYMBOL.csv.
Only closed, contiguous bars are accepted; input files are never modified.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import time
from pathlib import Path

import pandas as pd

SCHEMA = "mayo.quant.report.v1"
DEFAULT_SYMBOLS = ("VETUSD", "HBARUSD", "ALGOUSD", "XLMUSD")


def indicators(frame: pd.DataFrame, minutes: int, as_of: int) -> pd.DataFrame:
    cols = ["time", "open", "high", "low", "close", "volume"]
    if minutes < 60 or not set(cols).issubset(frame.columns):
        raise ValueError("Require OHLCV/time columns and timeframe >= 60m")
    df = frame[cols].apply(pd.to_numeric, errors="raise").copy()
    if not df.map(math.isfinite).all().all():
        raise ValueError("Non-finite input")
    if (df.time % 1 != 0).any() or df.time.duplicated().any():
        raise ValueError("Invalid or duplicate timestamps")
    if (df[["open", "high", "low", "close"]] <= 0).any().any():
        raise ValueError("Nonpositive price")
    if ((df.high < df[["open", "close", "low"]].max(axis=1))
            | (df.low > df[["open", "close"]].min(axis=1))
            | (df.volume < 0)).any():
        raise ValueError("Invalid OHLCV")
    step = minutes * 60
    df = df.sort_values("time").loc[lambda x: x.time + step <= as_of].reset_index(drop=True)
    if len(df) < 201 or (df.time.diff().dropna() != step).any():
        raise ValueError("Need 201+ contiguous closed bars")
    if as_of - (df.time.iloc[-1] + step) >= step:
        raise ValueError("Stale closed-bar data")
    close = df.close
    previous = close.shift()
    tr = pd.concat([df.high - df.low, (df.high - previous).abs(),
                    (df.low - previous).abs()], axis=1).max(axis=1)
    # Explicit Wilder smoothing: seed with 14-period simple mean.
    def wilder(series: pd.Series) -> pd.Series:
        s = series.dropna()
        seed = s.iloc[:14].mean()
        tail = pd.concat([pd.Series([seed], index=[s.index[13]]), s.iloc[14:]])
        return tail.ewm(alpha=1 / 14, adjust=False).mean().reindex(df.index)

    df["atr"] = wilder(tr)
    df["atr_pct"] = 100 * df.atr / close
    delta = close.diff()
    up, down = wilder(delta.clip(lower=0)), wilder(-delta.clip(upper=0))
    df["rsi"] = (100 - 100 / (1 + up / down)).mask((up == 0) & (down == 0), 50)
    for n in (20, 50, 200):
        df[f"sma{n}"] = close.rolling(n).mean()
    df["ema21"] = close.ewm(span=21, adjust=False).mean()
    df["macd"] = (close.ewm(span=12, adjust=False).mean()
                  - close.ewm(span=26, adjust=False).mean())
    df["macd_signal"] = df.macd.ewm(span=9, adjust=False).mean()
    df["macd_hist"] = df.macd - df.macd_signal
    std = close.rolling(20).std(ddof=0)
    df["bb_upper"], df["bb_lower"] = df.sma20 + 2 * std, df.sma20 - 2 * std
    df["quote_volume_proxy"] = (close * df.volume).rolling(20).mean()
    df["relative_volume"] = df.volume / df.volume.shift().rolling(20).mean()
    df["return20_pct"] = 100 * (close / close.shift(20) - 1)
    return df


def candidate(df: pd.DataFrame, atr_min: float, atr_max: float,
              min_quote_volume: float) -> dict:
    row = df.iloc[-1]
    checks = {
        "atr": atr_min < row.atr_pct < atr_max,
        "volume_proxy": row.quote_volume_proxy >= min_quote_volume,
        "trend": row.sma20 > row.sma50,
        "rsi": 40 <= row.rsi <= 70,
    }
    return {"qualified": all(checks.values()), "checks": {k: bool(v) for k, v in checks.items()},
            "close": float(row.close), "atr_pct": float(row.atr_pct),
            "rsi": float(row.rsi), "return20_pct": float(row.return20_pct),
            "quote_volume_proxy": float(row.quote_volume_proxy)}


def risk_math(entry: float, stop: float, target: float, equity: float,
              risk_pct: float, cost_bps: float) -> dict:
    """Long spot only; costs are per side including fee and modeled slippage."""
    if not all(map(math.isfinite, (entry, stop, target, equity, risk_pct, cost_bps))):
        raise ValueError("Non-finite sizing input")
    if not (0 < stop < entry < target and equity > 0 and 0 < risk_pct <= 1
            and 0 <= cost_bps < 10000):
        raise ValueError("Invalid long spot sizing inputs")
    c = cost_bps / 10000
    unit_loss = entry * (1 + c) - stop * (1 - c)
    unit_gain = target * (1 - c) - entry * (1 + c)
    qty = min(equity * risk_pct / 100 / unit_loss, equity * .25 / (entry * (1 + c)))
    return {"quantity_unrounded": qty, "capital_with_cost": qty * entry * (1 + c),
            "stop_based_loss": qty * unit_loss, "target_net_pnl": qty * unit_gain,
            "reward_to_risk": unit_gain / unit_loss, "cost_bps_per_side": cost_bps,
            "note": "Hypothetical; gaps may exceed stop loss. Not order-ready."}


def setups(df: pd.DataFrame, symbol: str, source_id: str, equity: float,
           risk_pct: float, cost_bps: float) -> list[dict]:
    row = df.iloc[-1]
    atr = float(row.atr)
    if atr <= 0:
        return []
    prior_high = float(df.high.iloc[-21:-1].max())
    proposals = []
    # Breakout is an unvalidated hypothesis, not a registered strategy.
    if row.close > prior_high and row.relative_volume >= 1.5:
        proposals.append(("breakout", float(row.close),
                          "Close above prior 20-bar high; relative volume >= 1.5"))
    if row.low <= row.ema21 <= row.close and row.sma20 > row.sma50 and row.close > row.open:
        proposals.append(("ema_pullback", float(row.close),
                          "Bar touches EMA21 and closes green above it in rising regime"))
    out = []
    for family, entry, rule in proposals:
        stop, target = entry - 1.5 * atr, entry + 3 * atr
        if stop <= 0:
            continue
        sizing = risk_math(entry, stop, target, equity, risk_pct, cost_bps)
        if sizing["reward_to_risk"] <= 0:
            continue
        spec = {"symbol": symbol, "family": family, "entry_reference": entry,
                "stop": stop, "target": target, "signal_bar_open": int(row.time),
                "rule": rule, "source_id": source_id, "max_holding_bars": 10,
                "entry_condition": "Research reference only; future fill not assumed",
                "status": "UNVALIDATED", "direction": "long_spot"}
        spec["strategy_id"] = hashlib.sha256(
            json.dumps(spec, sort_keys=True).encode()).hexdigest()[:20]
        out.append({**spec, "sizing": sizing})
    return out


def report(args: argparse.Namespace) -> dict:
    if not (0 <= args.atr_min < args.atr_max and args.min_quote_volume > 0):
        raise ValueError("Invalid screening thresholds")
    if not (args.equity > 0 and 0 < args.risk_pct <= 1 and 0 <= args.cost_bps < 10000):
        raise ValueError("Invalid research sizing assumptions")
    if not all(map(math.isfinite, (args.atr_min, args.atr_max, args.min_quote_volume,
                                   args.equity, args.risk_pct, args.cost_bps))):
        raise ValueError("Non-finite assumptions")
    results, errors = [], []
    for symbol in dict.fromkeys(args.symbols):
        if not symbol.isascii() or not symbol.isalnum():
            errors.append({"symbol": symbol, "error": "Invalid symbol"})
            continue
        path = args.data / (symbol + ".csv")
        try:
            raw = path.read_bytes()
            import io
            df = indicators(pd.read_csv(io.BytesIO(raw)), args.minutes, args.as_of)
            source = hashlib.sha256(raw).hexdigest()
            screen = candidate(df, args.atr_min, args.atr_max, args.min_quote_volume)
            source_id = hashlib.sha256(
                f"{source}:{args.venue}:{symbol}:{args.minutes}:{args.as_of}".encode()
            ).hexdigest()
            chart = json.loads(df.tail(120).to_json(orient="records"))
            results.append({"symbol": symbol, "source_sha256": source,
                            "source_id": source_id, "last_bar_open": int(df.time.iloc[-1]),
                            "screen": screen, "chart": chart, "setups": []})
            if screen["qualified"]:
                results[-1]["setups"] = setups(df, symbol, source_id, args.equity,
                                              args.risk_pct, args.cost_bps)
        except (OSError, ValueError, TypeError) as exc:
            errors.append({"symbol": symbol, "error": str(exc)})
    qualified = sorted((r for r in results if r["screen"]["qualified"]),
                       key=lambda r: (-r["screen"]["return20_pct"], r["symbol"]))
    return {"schema": SCHEMA, "mode": "research_only", "venue_label": args.venue,
            "source_authentication": "caller-supplied CSV; venue not independently verified",
            "as_of": args.as_of, "timeframe_minutes": args.minutes,
            "filters": {"atr_min_exclusive": args.atr_min, "atr_max_exclusive": args.atr_max,
                        "min_quote_volume_proxy": args.min_quote_volume,
                        "sma20_above_sma50": True, "rsi_inclusive": [40, 70]},
            "assumptions": {"equity": args.equity, "risk_pct": args.risk_pct,
                            "cost_bps_per_side": args.cost_bps, "max_position_fraction": .25},
            "requested": list(dict.fromkeys(args.symbols)), "errors": errors,
            "status": "PARTIAL_DATA" if errors else ("QUALIFIED" if qualified else "NO_QUALIFIED_SETUP"),
            "ranked_symbols": [r["symbol"] for r in qualified[:5]], "assets": results,
            "limitations": ["No spread or order book data", "Volume is an OHLCV proxy",
                            "No backtest or live execution; existing research gate remains required"]}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--venue", required=True)
    parser.add_argument("--symbols", nargs="+", default=DEFAULT_SYMBOLS)
    parser.add_argument("--minutes", type=int, default=1440)
    parser.add_argument("--as-of", type=int, default=int(time.time()))
    for name in ("atr-min", "atr-max", "min-quote-volume", "equity", "risk-pct", "cost-bps"):
        parser.add_argument("--" + name, type=float, required=True)
    args = parser.parse_args()
    if args.minutes < 60 or args.as_of <= 0 or args.as_of > time.time():
        parser.error("Require timeframe >= 60m and a non-future UTC as-of timestamp")
    result = report(args)
    print(json.dumps(result, allow_nan=False, indent=2))
    return 2 if result["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
