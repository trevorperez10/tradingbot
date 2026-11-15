#!/usr/bin/env bash
# Turn off demo-exchange sending: remove the demo key and env file, restart the bot shadow-only.
#   deploy/disable_demo.sh root@HOST
set -euo pipefail
TARGET=${1:?usage: deploy/disable_demo.sh user@host}
ssh "$TARGET" "set -e; sudo rm -f /etc/tradingbot/demo.env /etc/tradingbot/kalshi-demo.pem; sudo systemctl restart lagtrader
  sleep 5; journalctl -u lagtrader --no-pager -n 4 -o cat | grep -E 'shadow|run ' || true"
echo "demo sending is off (shadow only)."
