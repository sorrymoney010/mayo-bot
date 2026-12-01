#!/usr/bin/env bash
# Set up phone alerts for the Binance bot via the free ntfy app.
#   bash scripts/setup_notify.sh          reuse your topic (or create one)
#   bash scripts/setup_notify.sh --new    replace it with a fresh private topic
# 1) generates a long random private topic and saves it to .env   2) sends a test alert
set -euo pipefail
cd "$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
[ -f .env ] || { echo "No .env here. Run scripts/setup_binance.sh first."; exit 1; }
TOPIC="$(grep -E '^NOTIFY_NTFY_TOPIC=.+' .env | head -1 | cut -d= -f2- || true)"
[ "${1:-}" = "--new" ] && TOPIC=""
if [ -z "$TOPIC" ]; then
  TOPIC="mayo$(python3 -c 'import secrets; print(secrets.token_hex(10))')"   # lowercase letters+digits only: easy to type
  cp .env ".env.backup.$(date +%Y%m%d%H%M%S)"
  grep -v '^NOTIFY_NTFY_TOPIC=' .env > .env.tmp || true
  printf 'NOTIFY_NTFY_TOPIC=%s\n' "$TOPIC" >> .env.tmp
  mv .env.tmp .env; chmod 600 .env
  echo "Created your private alert topic and saved it to .env."
fi
cat <<MSG

  1. Install the free "ntfy" app on your phone (App Store / Google Play).
  2. Open the app, tap  +  , and type this topic EXACTLY (all lowercase):

        $TOPIC

     (Leave the server as the default ntfy.sh. Anyone who knows this name can read the alerts.)
  3. Make sure the topic now shows in the app, THEN come back here and press Enter.
MSG
read -r -p "Press Enter after subscribing, and I will send a test alert... " _
curl -fsS -H "Title: Bot test" -H "Priority: 3" -d "Test alert from your Binance bot. If you see this, alerts work." "https://ntfy.sh/$TOPIC" >/dev/null \
  && echo "Test alert sent. Check your phone." || echo "Could not reach ntfy.sh (check your internet)."
echo "Alerts fire on: BUY, stop/take-profit placed, SELL, and any critical protection problem."
echo "Plus one \"Bot alive\" ping a day (after 9am Mac time; change with NOTIFY_HEARTBEAT_HOUR, -1 = off). No ping = the bot or Mac is down."
