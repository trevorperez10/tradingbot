#!/usr/bin/env bash
# Turn on REAL-MONEY order sending for the server's Polymarket US trader (pmus_trader.py).
#
#   deploy/enable_pmus.sh root@HOST ~/Downloads/pmus-secret.txt     # asks for the API Key ID
#   deploy/disable_pmus.sh root@HOST                               # back to shadow-only
#
# Uses YOUR Polymarket US API key (polymarket.us/developer, after identity verification). The secret key is shown once:
# save it to a text file, pass the file here, then delete it. Fund the account with only what you're willing to lose in
# this stage: the exchange balance is the final cap. On top of it, pmus_trader.PmusLimits caps every order, match, open
# total, daily loss and total loss (then it stops for good); see CLAUDE.md "Polymarket US trader".
# The secret goes to /etc/tradingbot/pmus-live.key (root:bot 0640), the id to /etc/tradingbot/pmus.env. A signed balance
# read (executor.py pmus-check) must pass first, or both are removed again. Nothing is printed or kept on this machine.
# Halt at once, without restarting: ssh root@HOST touch /var/lib/tradingbot/PMUS_STOP   (rm it to resume)
set -euo pipefail
TARGET=${1:?usage: deploy/enable_pmus.sh user@host /path/to/secret-key-file}
KEY=${2:?usage: deploy/enable_pmus.sh user@host /path/to/secret-key-file}
[ -f "$KEY" ] || { echo "no such file: $KEY" >&2; exit 1; }
LEN=$(tr -d ' \r\n' < "$KEY" | base64 -d 2>/dev/null | wc -c | tr -d ' ')
[ "$LEN" = 32 ] || [ "$LEN" = 64 ] || { echo "$KEY doesn't look like a Polymarket US secret key (base64 of 32 or 64 bytes)" >&2; exit 1; }
echo "This sends REAL-MONEY orders from your Polymarket US account, within the PmusLimits caps."
read -r -p "Type REAL MONEY to continue: " OK
[ "$OK" = "REAL MONEY" ] || { echo "not confirmed; nothing changed" >&2; exit 1; }
echo "Paste the API *Key ID* (shown next to the key on polymarket.us/developer; not the secret). Hidden."
read -r -s -p "Key ID: " KEY_ID; echo
if [[ "$KEY_ID" == */* || "$KEY_ID" == *+* || "$KEY_ID" == *=* || ${#KEY_ID} -gt 80 ]]; then
  echo "That looks like the secret key, not the Key ID. Nothing was sent. If it was shown anywhere, revoke that key on" >&2
  echo "polymarket.us/developer and create a new one." >&2; exit 1
fi
[[ "$KEY_ID" =~ ^[A-Za-z0-9_-]{8,80}$ ]] || { echo "that doesn't look like a Key ID (letters, digits, dashes)" >&2; exit 1; }

ssh "$TARGET" "sudo install -d -m 0750 -o root -g bot /etc/tradingbot"
scp -q "$KEY" "$TARGET:/tmp/pmus-live.key.$$"
ssh "$TARGET" "set -e
  sudo install -m 0640 -o root -g bot /tmp/pmus-live.key.$$ /etc/tradingbot/pmus-live.key
  rm -f /tmp/pmus-live.key.$$
  umask 027
  printf 'PMUS_LIVE_KEY_ID=%s\nPMUS_LIVE_SECRET_PATH=/etc/tradingbot/pmus-live.key\nPMUS_FLAG=--real-money\n' '$KEY_ID' \
    | sudo tee /etc/tradingbot/pmus.env >/dev/null
  sudo chown root:bot /etc/tradingbot/pmus.env; sudo chmod 0640 /etc/tradingbot/pmus.env
  cd /opt/tradingbot
  if ! sudo -u bot env \$(sudo cat /etc/tradingbot/pmus.env | grep -v PMUS_FLAG | xargs) .venv/bin/python executor.py pmus-check; then
    sudo rm -f /etc/tradingbot/pmus.env /etc/tradingbot/pmus-live.key
    echo 'Polymarket US check failed: removed the key again, the trader stays shadow-only' >&2; exit 1
  fi
  sudo systemctl restart pmus-logger
  sleep 10; journalctl -u pmus-logger --no-pager -n 10 -o cat | grep -E 'REAL MONEY|reconcile|linked' || true"
echo "Polymarket US REAL-MONEY sending is on. Watch: deploy/status.sh $TARGET   Halt: ssh $TARGET touch /var/lib/tradingbot/PMUS_STOP"
echo "Now delete the local secret file: rm '$KEY'"
