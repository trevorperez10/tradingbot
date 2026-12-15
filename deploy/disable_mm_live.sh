#!/usr/bin/env bash
# Turn off maker-pilot real money: remove mm-live.env and restart mm-live in shadow (the stop cancels our resting orders
# by id first). Filled positions stay on Polymarket US and settle there; mm_live keeps settling them (mode live).
#   deploy/disable_mm_live.sh root@HOST
set -euo pipefail
TARGET=${1:?usage: deploy/disable_mm_live.sh user@host}
ssh "$TARGET" "set -e; sudo rm -f /etc/tradingbot/mm-live.env; sudo systemctl restart mm-live
  sleep 5; journalctl -u mm-live --no-pager -n 6 -o cat | grep -E 'cancelled|REAL|feed' || true"
echo "Maker pilot real-money orders are off (shadow only)."
