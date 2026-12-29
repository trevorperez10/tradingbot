#!/usr/bin/env bash
# Deploy the lag paper test to an always-on Ubuntu server and (re)start it as a systemd service.
#
#   deploy/deploy.sh root@203.0.113.7        # first install, and every code update after it
#
# Code goes to /opt/tradingbot, data to /var/lib/tradingbot/lag_trades.db, and the bot runs as an unprivileged
# `bot` user. No credentials are needed or copied: Kalshi and Polymarket market data are public.
set -euo pipefail
TARGET=${1:?usage: deploy/deploy.sh user@host}
APP=/opt/tradingbot
cd "$(dirname "$0")/.."

echo "== packages, service user, directories"
ssh "$TARGET" "set -e
  sudo apt-get update -qq
  sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq python3-venv python3-pip sqlite3 rsync >/dev/null
  id bot >/dev/null 2>&1 || sudo useradd --system --create-home --shell /usr/sbin/nologin bot
  sudo mkdir -p $APP /var/lib/tradingbot
  sudo chown \$(id -un) $APP
  sudo chown bot:bot /var/lib/tradingbot"

echo "== code"
rsync -az --delete --exclude '.venv/' --exclude '.git/' --exclude '__pycache__/' --exclude '.pytest_cache/' \
  --exclude '*.db' --exclude '*.db-*' --exclude 'research/' --exclude 'tax/' --exclude '.claude/' \
  --exclude 'archive/' --exclude 'data_snap/' --exclude '*.db.gz' --exclude 'web/node_modules/' ./ "$TARGET:$APP/"

echo "== python environment"
ssh "$TARGET" "set -e; cd $APP
  [ -d .venv ] || python3 -m venv .venv
  .venv/bin/pip install -q -U pip
  .venv/bin/pip install -q -r requirements.txt"

echo "== database migrations (one-time back-fills hold the write lock; the running bot retries its writes)"
ssh "$TARGET" "set -e; cd $APP
  for db in /var/lib/tradingbot/lag_trades.db /var/lib/tradingbot/lag_tennis.db; do
    [ -f \$db ] && sudo -u bot .venv/bin/python -c \"import sys; from database import TradeDB; TradeDB(sys.argv[1]).close()\" \$db
  done; true"

echo "== service"
ssh "$TARGET" "set -e
  sudo cp $APP/deploy/lagtrader.service $APP/deploy/lagtrader-settle.service $APP/deploy/lagtrader-settle.timer \
    $APP/deploy/lagtrader-dashboard.service $APP/deploy/tradingbot-web.service $APP/deploy/pmus-logger.service \
    $APP/deploy/tax-ledger.service $APP/deploy/tax-ledger.timer \
    $APP/deploy/pmus-tax-ledger.service $APP/deploy/pmus-tax-ledger.timer $APP/deploy/arb-logger.service \
    $APP/deploy/mm-logger.service $APP/deploy/mm-sim.service $APP/deploy/mm-sim.timer \
    $APP/deploy/mmk-logger.service $APP/deploy/mmk-sim.service $APP/deploy/mmk-sim.timer $APP/deploy/mm-live.service $APP/deploy/mm-hedged.service $APP/deploy/depth-logger.service /etc/systemd/system/   # mm-live: installed, never enabled here; mm-hedged (shadow only) is restarted below if it is already running
  sudo systemctl daemon-reload
  # Kalshi lag bot (lagtrader + its hourly settle) retired Dec 6 2026, user's decision: data archived, keep both off.
  sudo systemctl disable --now lagtrader lagtrader-settle.timer >/dev/null 2>&1 || true
  sudo systemctl enable --now tax-ledger.timer >/dev/null
  sudo systemctl enable --now pmus-tax-ledger.timer >/dev/null
  sudo systemctl disable --now lagtrader-tennis >/dev/null 2>&1 || true   # retired Nov 25 2026 (its data stays)
  sudo systemctl enable pmus-logger >/dev/null
  sudo systemctl restart pmus-logger
  sudo systemctl disable --now arb-logger >/dev/null 2>&1 || true   # arbitrage depth log retired Dec 6 2026 (question answered)
  if [ -f /etc/tradingbot/pmus.env ]; then sudo systemctl enable mm-logger >/dev/null; sudo systemctl restart mm-logger; sudo systemctl enable --now mm-sim.timer >/dev/null; fi   # resting-order test log (needs the US key)
  sudo systemctl try-restart depth-logger   # global order book depth, read-only: picks up new code if running
  sudo systemctl try-restart mm-hedged   # two-sided quoting shadow, sends no orders: picks up new code if running
  sudo systemctl disable --now mmk-logger mmk-sim.timer >/dev/null 2>&1 || true   # Kalshi-anchored maker test ended early Dec 15 2026, user's decision: its log filled the disk
  sudo systemctl enable lagtrader-dashboard >/dev/null
  sudo systemctl restart lagtrader-dashboard
  if [ -f $APP/web/dist/index.html ]; then sudo systemctl enable tradingbot-web >/dev/null; sudo systemctl restart tradingbot-web; fi   # web dashboard (build web/ on the laptop first)
  sleep 20
  systemctl --no-pager --lines=5 status lagtrader"
echo "== done. Check it any time with: deploy/status.sh $TARGET"
echo "   Dashboard: ssh -N -L 8501:127.0.0.1:8501 $TARGET   then open http://localhost:8501"
