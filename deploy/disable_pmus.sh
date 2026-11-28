#!/usr/bin/env bash
# Turn off Polymarket US real-money sending: remove the key and env file, restart the trader shadow-only.
# Open positions stay on Polymarket US and settle there; the trader keeps settling them in pmus_orders (mode live).
#   deploy/disable_pmus.sh root@HOST
set -euo pipefail
TARGET=${1:?usage: deploy/disable_pmus.sh user@host}
ssh "$TARGET" "set -e; sudo rm -f /etc/tradingbot/pmus.env /etc/tradingbot/pmus-live.key; sudo systemctl restart pmus-logger
  sleep 5; journalctl -u pmus-logger --no-pager -n 4 -o cat | grep -E 'linked|REAL' || true"
echo "Polymarket US real-money sending is off (shadow only)."
