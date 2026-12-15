#!/usr/bin/env bash
# Turn on REAL-MONEY resting orders for the maker pilot (mm_live.py) on the server.
#
#   deploy/enable_mm_live.sh root@HOST      # needs the Polymarket US key already installed (deploy/enable_pmus.sh)
#   deploy/disable_mm_live.sh root@HOST     # back to shadow
#
# The pilot uses the same Polymarket US account and key as the taker trader. Its caps are mm_live.MmLimits (contracts a
# quote and a team, sides at once, open dollars, daily and total loss, request budget); the exchange balance is the final
# cap. Every resting order is post-only and expires 10 minutes after it was placed or moved. Before switching on, the
# script runs the read-only probe (private order stream + open-order read) and stops if it fails.
# Halt at once, without restarting: ssh root@HOST touch /var/lib/tradingbot/MM_STOP   (rm it, then restart, to resume)
set -euo pipefail
TARGET=${1:?usage: deploy/enable_mm_live.sh user@host}
echo "This places REAL-MONEY resting orders on your Polymarket US account, within mm_live.MmLimits."
read -r -p "Type REAL MONEY to continue: " OK
[ "$OK" = "REAL MONEY" ] || { echo "not confirmed; nothing changed" >&2; exit 1; }
ssh "$TARGET" "set -e
  [ -f /etc/tradingbot/pmus.env ] || { echo 'no Polymarket US key on the server (deploy/enable_pmus.sh first)' >&2; exit 1; }
  cd /opt/tradingbot
  sudo -u bot env \$(sudo cat /etc/tradingbot/pmus.env | grep -v PMUS_FLAG | xargs) .venv/bin/python mm_live.py --probe --seconds 20 \
    --pmus-db /var/lib/tradingbot/pmus.db
  umask 027
  printf 'MM_FLAG=--real-money\n' | sudo tee /etc/tradingbot/mm-live.env >/dev/null
  sudo chown root:bot /etc/tradingbot/mm-live.env; sudo chmod 0640 /etc/tradingbot/mm-live.env
  sudo rm -f /var/lib/tradingbot/MM_STOP
  sudo systemctl enable mm-live >/dev/null; sudo systemctl restart mm-live
  sleep 10; journalctl -u mm-live --no-pager -n 10 -o cat | grep -E 'REAL MONEY|leftover|feed' || true"
echo "Maker pilot REAL-MONEY orders are on. Watch: ssh $TARGET 'cd /opt/tradingbot && sudo -u bot .venv/bin/python mm_live.py --db /var/lib/tradingbot/mm_live.db --report'"
echo "Halt: ssh $TARGET touch /var/lib/tradingbot/MM_STOP"
