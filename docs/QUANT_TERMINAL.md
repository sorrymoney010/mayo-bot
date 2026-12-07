# MAYO Quant Terminal — V1 research foundation

This module extends Dublin Trading OS without importing execution, changing
the safety locks, or starting any runner. It is not an order generator.

## Run

From the repository root in the existing Python environment:

```bash
python -m pip install -e '.[dev]'
pytest -q tests/test_quant_terminal.py
python -m dublin_bot.quant_terminal --help
```

Provide one CSV per symbol in a dedicated, venue-specific directory:
VETUSD.csv, HBARUSD.csv, ALGOUSD.csv, XLMUSD.csv. Each must contain
`time,open,high,low,close,volume`. Time is UTC Unix seconds at bar open;
volume is base units. At least 201 contiguous closed bars are required.
The importer does not authenticate the venue; do not mix Kraken and Binance.US
data. For historical replay explicitly supply a UTC Unix second --as-of.

Example research invocation (illustrative assumptions only, not calibrated
market thresholds or actual balances):

```bash
mkdir -p reports
python -m dublin_bot.quant_terminal \
  --data data/quant/binanceus --venue binanceus --minutes 1440 \
  --symbols VETUSD HBARUSD ALGOUSD XLMUSD \
  --atr-min 4 --atr-max 5 --min-quote-volume 100000 \
  --equity 100 --risk-pct 1 --cost-bps 30 \
  > reports/quant-terminal.json
```

Exit 2 means at least one input was unavailable or rejected. No-qualification
is an ordinary result; the scanner never relaxes thresholds. A partial-data
report must not be treated as a complete market ranking. There are no live
data calls in this version.

## Report contract for Hermes / Second Brain

Schema: mayo.quant.report.v1. Each report contains explicit filters, sizing
assumptions, UTC as-of, source file hashes, errors, ranked symbols, per-asset
indicator series and unvalidated research setups. Render the chart from
assets[].chart; draw entry_reference, stop and target straight from
assets[].setups[] selected by strategy_id. Do not regenerate or round the
underlying levels. Display source_id, last_bar_open, status and limitations.
Potential losses are conditional on modeled stop fills, not maximum loss.

## Next integration gates (not implemented here)

1. Verify public Binance.US historical bar adapter, instrument availability,
   actual fee schedule and bid/ask data. Do not use credentials for public bars.
2. Wire report ingestion into the existing Second Brain UI and conversational
   Hermes tools. Use read-only tool permissions; no shell commands from model
   text. Retain reports without overwriting previous research.
3. Translate candidates into explicit backtest specs with next-bar execution,
   costs, train/test separation and existing research/promotion gates. Breakout
   is only an unvalidated hypothesis; existing research refuses that family,
   so it is not eligible for shadow registration in this implementation.
4. Calibrate market/timeframe filters on training data only. Add independently
   tested RSI divergence, sentiment and comparative benchmark research.
5. Build separate tastyfx data and forex sizing adapters (pip value, quote
   currency conversion, spread, financing, sessions); do not apply spot sizing
   to forex or futures. No execution integration or runner restarts.

Existing research entry point: scripts/strategy_research.py. Keep its original
safety locks and promotion criteria unchanged. No subscriptions required for
this module; no profitability claims.
