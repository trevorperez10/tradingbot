#!/usr/bin/env bash
# Turn off real-money sending: remove the production key and env file, restart the bot shadow-only.
# Open positions stay on Kalshi and settle there; lagtrader-settle keeps settling them in live_orders.
#   deploy/disable_live.sh root@HOST
set -euo pipefail
TARGET=${1:?usage: deploy/disable_live.sh user@host}
ssh "$TARGET" "set -e; sudo rm -f /etc/tradingbot/live.env /etc/tradingbot/kalshi-live.pem; sudo systemctl restart lagtrader
  sleep 5; journalctl -u lagtrader --no-pager -n 4 -o cat | grep -E 'shadow|run ' || true"
echo "real-money sending is off (shadow only). Re-enable demo with deploy/enable_demo.sh if you want it."
