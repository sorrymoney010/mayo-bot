#!/usr/bin/env bash
# Run your two researched strategies as PAPER ONLY (no orders, no keys, no .env) on this Mac.
#   bash scripts/paper_strategies.sh start     start TREND-6 (BTC+ETH daily) and CAPIT-24 (VET/HBAR/ALGO/XLM hourly)
#   bash scripts/paper_strategies.sh status    running? + latest numbers
#   bash scripts/paper_strategies.sh stop
# They read PUBLIC Binance.US prices only and keep a simulated $100 book each. They cannot trade:
# no exchange gateway, no API keys, and they run with a scrubbed environment (env -i).
set -uo pipefail
cd "$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ROOT="$PWD"
PY="${PAPER_PY:-$ROOT/.venv/bin/python}"
[ -x "$PY" ] || PY="$(command -v python3)"
CERT="${SSL_CERT_FILE:-$("$PY" -c 'import certifi; print(certifi.where())' 2>/dev/null || true)}"   # urllib needs a CA bundle on macOS
PROXY_ENV=()                                    # keep proxy settings if you have them (harmless when unset)
for v in HTTPS_PROXY HTTP_PROXY NO_PROXY https_proxy http_proxy no_proxy; do
  [ -n "${!v:-}" ] && PROXY_ENV+=("$v=${!v}")
done
CAFF=""; command -v caffeinate >/dev/null 2>&1 && CAFF="caffeinate -is"             # keep the Mac awake on power

# name | script | output dir
RUNNERS=("TREND-6|scripts/trend6_paper.py|paper/trend6_binanceus" "CAPIT-24|scripts/capit_paper.py|paper/capit_binanceus")

running_pid() { pgrep -f "$1 --loop" | head -1; }

start_one() {
  local name="$1" script="$2" out="$3" p
  p="$(running_pid "$script")"
  if [ -n "$p" ]; then echo "$name already running (pid $p)"; return; fi
  mkdir -p "$out"
  # scrubbed env: no .env, no keys, none of the live flags can reach these processes
  nohup env -i PATH=/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin HOME="$HOME" TZ=America/Chicago \
        SSL_CERT_FILE="$CERT" ${PROXY_ENV[@]+"${PROXY_ENV[@]}"} $CAFF "$PY" "$ROOT/$script" --loop >> "$out/run.log" 2>&1 < /dev/null &
  sleep 4
  p="$(running_pid "$script")"
  if [ -n "$p" ]; then echo "$name started (pid $p), paper only. Log: $out/run.log"
  else echo "$name did NOT start. Last log lines:"; tail -5 "$out/run.log" 2>/dev/null; fi
}

stop_one() {
  local name="$1" script="$2" out="$3" p
  p="$(running_pid "$script")"
  if [ -n "$p" ]; then pkill -f "$script --loop" && echo "$name stopped (was pid $p)"; else echo "$name not running"; fi
  rm -f "$out/runner.pid"
}

status_one() {
  local name="$1" script="$2" out="$3" p
  p="$(running_pid "$script")"
  echo "$name: $([ -n "$p" ] && echo "RUNNING pid $p" || echo "NOT running")"
  if [ -f "$out/status.json" ]; then
    "$PY" - "$out/status.json" <<'PYEOF'
import json, sys
s = json.load(open(sys.argv[1]))
keys = ["cursor_decision_day", "targets", "last_closed_bar", "open_positions", "equity_primary",
        "equity_binanceus", "cash_pct_primary", "killed", "error"]
print("   " + "  ".join(f"{k}={s[k]}" for k in keys if k in s and s[k] not in (None, [], {})))
PYEOF
  else
    echo "   no results yet (first cycle runs on start)"
  fi
}

cmd="${1:-status}"
for r in "${RUNNERS[@]}"; do
  IFS='|' read -r name script out <<< "$r"
  case "$cmd" in
    start)  start_one "$name" "$script" "$out" ;;
    stop)   stop_one "$name" "$script" "$out" ;;
    status) status_one "$name" "$script" "$out" ;;
    *) echo "usage: bash scripts/paper_strategies.sh start|stop|status"; exit 1 ;;
  esac
done
