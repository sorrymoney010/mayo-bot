#!/usr/bin/env bash
# Switch the Mac from the regime_trend bot to the TREND-6 live executor (BTC+ETH daily trend). Run from the repo root:
#   bash scripts/trend6_go_live.sh
# 1) stops the regime loop (one bot places orders)  2) shows a DRY RUN of what Trend6 would trade now  3) asks you to type a confirmation
# 4) sets TREND6_LIVE=true and runs ONE live cycle.   Undo any time: bash scripts/binance_stop_live.sh
set -euo pipefail
cd "$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export MAYO_LEDGER_OWNER=1
[ -f .env ] && grep -q '^BROKER=binance' .env || { echo "No Binance .env here. Run scripts/setup_binance.sh first."; exit 1; }
# shellcheck disable=SC1091
source .venv/bin/activate

echo "=== 1/4 preflight ==="
set +e; python -m dublin_bot.cli golive-check; CODE=$?; set -e
[ "$CODE" -eq 0 ] || { echo "NOT going live: fix the FAIL lines above first."; exit 1; }

echo; echo "=== 2/4 stop the regime_trend loop (only one bot may place orders) ==="
if pgrep -f run_binance_loop.sh >/dev/null; then
  pkill -f run_binance_loop.sh && echo "regime loop stopped."
else echo "regime loop was not running."; fi

echo; echo "=== 3/4 DRY RUN: what TREND-6 would do right now (places no orders) ==="
env PAPER_TRADING=true DRY_RUN=true ALLOW_LIVE_TRADING=false LIVE_RISK_ACKNOWLEDGEMENT= python -m dublin_bot.cli trend6-live || true
BUDGET="$(python -c 'from dublin_bot.config import Settings; print(f"{Settings().strategy_equity_usd:g}")')"
echo
echo "Rules: BTC and ETH each get 50% x (signals yes / 6) of the book. Steps of 1/12 only when a coin's target changes."
echo "No price stop by design; exits happen when signals turn off. Kill switch: no new buys after a 45% drop from peak."
echo "Backtest: ~57% a year 2019-2026, -42% worst drawdown, trails buy-and-hold in strong bull years. Unproven live. You can lose the \$$BUDGET."
PHRASE="GO LIVE TREND6 \$$BUDGET"
read -r -p "Type exactly  $PHRASE  to continue (anything else cancels): " ANSWER
[ "$ANSWER" = "$PHRASE" ] || { echo "Cancelled. (The regime loop is stopped; restart it with: nohup bash scripts/run_binance_loop.sh >/dev/null 2>&1 &)"; exit 0; }

echo; echo "=== 4/4 enabling TREND-6 live ==="
cp .env ".env.backup.$(date +%Y%m%d%H%M%S)"
python3 - <<'PY'
import re
vals = {"PAPER_TRADING": "false", "DRY_RUN": "false", "ALLOW_LIVE_TRADING": "true",
        "LIVE_RISK_ACKNOWLEDGEMENT": "I_ACCEPT_LIVE_TRADING_RISK", "TREND6_LIVE": "true"}
out, seen = [], set()
for line in open(".env"):
    m = re.match(r"^([A-Z0-9_]+)=", line)
    if m and m.group(1) in vals:
        line = f"{m.group(1)}={vals[m.group(1)]}\n"; seen.add(m.group(1))
    out.append(line)
for k, v in vals.items():
    if k not in seen: out.append(f"{k}={v}\n")
open(".env", "w").writelines(out)
PY
chmod 600 .env
python -m dublin_bot.cli trend6-live
echo
echo "Check Binance.US for the position(s). Keep it running with:  nohup caffeinate -is bash scripts/run_trend6_loop.sh >/dev/null 2>&1 &"
echo "Status any time:  bash scripts/run_binance.sh status      Stop:  bash scripts/binance_stop_live.sh"
