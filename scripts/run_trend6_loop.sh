#!/usr/bin/env bash
# Run the TREND-6 live executor every 30 minutes. It decides ONCE per UTC day (right after 00:00 UTC), the rest are no-ops.
# Stop with Ctrl+C. Start it only after scripts/trend6_go_live.sh succeeded.
cd "$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
mkdir -p logs
while true; do
  echo "[$(date)] cycle" >> logs/trend6_loop.log
  bash scripts/run_binance.sh trend6-live >> logs/trend6_loop.log 2>&1 || echo "[$(date)] cycle exited non-zero" >> logs/trend6_loop.log
  sleep 1800
done
