#!/usr/bin/env bash
# Turn on REAL-MONEY order sending (the tiny live stage) for the server's lag bot.
#
#   deploy/enable_live.sh root@HOST ~/Downloads/kalshi-live-key.txt     # asks for the production API Key ID
#   deploy/disable_live.sh root@HOST                                   # back to shadow-only
#
# Uses a PRODUCTION key from kalshi.com (Account -> API keys). Fund the account with only what you're willing to
# lose in this stage (~$150): the exchange balance is the final cap. On top of it, executor.LiveLimits caps every
# order ($5.25), match ($20), open total ($100), daily loss ($20) and total loss ($50, then it stops for good).
# The key goes to /etc/tradingbot/kalshi-live.pem (root:bot 0640), the id to /etc/tradingbot/live.env. Demo sending
# is switched off (the two are exclusive). Nothing is printed or kept on this machine.
# Halt at once, without restarting: ssh root@HOST touch /var/lib/tradingbot/LIVE_STOP   (rm it to resume)
set -euo pipefail
TARGET=${1:?usage: deploy/enable_live.sh user@host /path/to/live-private-key}
PEM=${2:?usage: deploy/enable_live.sh user@host /path/to/live-private-key}
[ -f "$PEM" ] || { echo "no such file: $PEM" >&2; exit 1; }
grep -q "PRIVATE KEY" "$PEM" || { echo "$PEM doesn't look like a PEM private key" >&2; exit 1; }
echo "This sends REAL-MONEY orders from your Kalshi account, within the limits above."
read -r -p "Type REAL MONEY to continue: " OK
[ "$OK" = "REAL MONEY" ] || { echo "not confirmed; nothing changed" >&2; exit 1; }
echo "Paste the production API *Key ID* (the short id next to the key on kalshi.com; not the key file). Hidden."
read -r -s -p "Key ID: " KEY_ID; echo
if [[ "$KEY_ID" == *PRIVATE* || "$KEY_ID" == MC* || "$KEY_ID" == MI* || "$KEY_ID" == */* || "$KEY_ID" == *+* ]]; then
  echo "That looks like the private key itself, not the Key ID. Nothing was sent. If it was shown anywhere, delete" >&2
  echo "that key on kalshi.com and create a new one." >&2; exit 1
fi
[[ "$KEY_ID" =~ ^[A-Za-z0-9-]{8,64}$ ]] || { echo "that doesn't look like a Kalshi Key ID (letters, digits, dashes)" >&2; exit 1; }

ssh "$TARGET" "sudo install -d -m 0750 -o root -g bot /etc/tradingbot"
scp -q "$PEM" "$TARGET:/tmp/kalshi-live.pem.$$"
ssh "$TARGET" "set -e
  sudo install -m 0640 -o root -g bot /tmp/kalshi-live.pem.$$ /etc/tradingbot/kalshi-live.pem
  rm -f /tmp/kalshi-live.pem.$$
  umask 027
  printf 'KALSHI_LIVE_API_KEY=%s\nKALSHI_LIVE_PRIVATE_KEY_PATH=/etc/tradingbot/kalshi-live.pem\nLIVE_FLAG=--real-money\n' '$KEY_ID' \
    | sudo tee /etc/tradingbot/live.env >/dev/null
  sudo chown root:bot /etc/tradingbot/live.env; sudo chmod 0640 /etc/tradingbot/live.env
  cd /opt/tradingbot
  if ! sudo -u bot env \$(sudo cat /etc/tradingbot/live.env | grep -v LIVE_FLAG | xargs) .venv/bin/python executor.py check --real-money; then
    sudo rm -f /etc/tradingbot/live.env /etc/tradingbot/kalshi-live.pem
    echo 'production check failed: removed the key again, the bot stays as it was' >&2; exit 1
  fi
  sudo rm -f /etc/tradingbot/demo.env /etc/tradingbot/kalshi-demo.pem
  sudo systemctl restart lagtrader
  sleep 10; journalctl -u lagtrader --no-pager -n 8 -o cat | grep -E 'REAL MONEY|shadow|run ' || true"
echo "REAL-MONEY sending is on. Watch: deploy/status.sh $TARGET   Halt: ssh $TARGET touch /var/lib/tradingbot/LIVE_STOP"
