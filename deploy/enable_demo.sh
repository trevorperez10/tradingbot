#!/usr/bin/env bash
# Turn on Kalshi DEMO-exchange order sending (fake money) for the server's lag bot.
#
#   deploy/enable_demo.sh root@HOST ~/Downloads/kalshi-demo-key.pem      # asks for the demo API key id
#   deploy/disable_demo.sh root@HOST                                    # back to shadow-only
#
# Use a DEMO key from https://demo.kalshi.co (Account -> API keys); production keys don't work there, and executor.py
# refuses any host but the demo exchange. The key file goes to /etc/tradingbot/kalshi-demo.pem (root:bot, 0640),
# the id to /etc/tradingbot/demo.env, which lagtrader.service reads. Nothing is printed or kept on this machine.
# To halt sending at once without restarting: ssh root@HOST touch /var/lib/tradingbot/DEMO_STOP (rm it to resume).
set -euo pipefail
TARGET=${1:?usage: deploy/enable_demo.sh user@host /path/to/demo-private-key.pem}
PEM=${2:?usage: deploy/enable_demo.sh user@host /path/to/demo-private-key.pem}
[ -f "$PEM" ] || { echo "no such file: $PEM" >&2; exit 1; }
grep -q "PRIVATE KEY" "$PEM" || { echo "$PEM doesn't look like a PEM private key" >&2; exit 1; }
echo "Paste the demo API *Key ID*: the short id listed next to the key on demo.kalshi.co (letters, digits and"
echo "dashes). Not the contents of the key file. Input is hidden."
read -r -s -p "Key ID: " KEY_ID; echo
if [[ "$KEY_ID" == *PRIVATE* || "$KEY_ID" == MC* || "$KEY_ID" == MI* || "$KEY_ID" == */* || "$KEY_ID" == *+* ]]; then
  echo "That looks like the private key itself, not the Key ID. Nothing was sent. If it was shown anywhere, delete" >&2
  echo "that key on demo.kalshi.co and create a new one." >&2; exit 1
fi
[[ "$KEY_ID" =~ ^[A-Za-z0-9-]{8,64}$ ]] || { echo "that doesn't look like a Kalshi Key ID (letters, digits, dashes)" >&2; exit 1; }

ssh "$TARGET" "sudo install -d -m 0750 -o root -g bot /etc/tradingbot"
scp -q "$PEM" "$TARGET:/tmp/kalshi-demo.pem.$$"
ssh "$TARGET" "set -e
  sudo install -m 0640 -o root -g bot /tmp/kalshi-demo.pem.$$ /etc/tradingbot/kalshi-demo.pem
  rm -f /tmp/kalshi-demo.pem.$$
  umask 027
  printf 'KALSHI_DEMO_API_KEY=%s\nKALSHI_DEMO_PRIVATE_KEY_PATH=/etc/tradingbot/kalshi-demo.pem\nDEMO_FLAG=--demo\n' '$KEY_ID' \
    | sudo tee /etc/tradingbot/demo.env >/dev/null
  sudo chown root:bot /etc/tradingbot/demo.env; sudo chmod 0640 /etc/tradingbot/demo.env
  cd /opt/tradingbot
  if ! sudo -u bot env \$(sudo cat /etc/tradingbot/demo.env | grep -v DEMO_FLAG | xargs) .venv/bin/python executor.py check; then
    sudo rm -f /etc/tradingbot/demo.env /etc/tradingbot/kalshi-demo.pem
    echo 'demo check failed: removed the key again, the bot stays shadow-only' >&2; exit 1
  fi
  sudo systemctl restart lagtrader
  sleep 8; journalctl -u lagtrader --no-pager -n 6 -o cat | grep -E 'DEMO|shadow|run ' || true"
echo "demo sending is on. Watch it with deploy/status.sh $TARGET; halt with: ssh $TARGET touch /var/lib/tradingbot/DEMO_STOP"
