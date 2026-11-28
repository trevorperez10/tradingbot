#!/usr/bin/env bash
# Copy the server's database to ./lag_trades_server.db for the dashboard and lag_replay.py.
# Takes a consistent SQLite snapshot first, so the copy is safe while the bot keeps writing. The snapshot goes to
# /var/tmp (disk): /tmp is a small RAM disk on Ubuntu 26.04, and the DB outgrows it within a week.
#
#   deploy/pull_db.sh root@203.0.113.7
#   .venv/bin/python lag_replay.py --db lag_trades_server.db
#   DASHBOARD_DB=lag_trades_server.db .venv/bin/streamlit run dashboard.py
set -euo pipefail
TARGET=${1:?usage: deploy/pull_db.sh user@host}
OUT=${2:-lag_trades_server.db}
cd "$(dirname "$0")/.."
# VACUUM INTO, not .backup: .backup restarts whenever the bot writes (every 15s), so on a multi-GB DB it never
# finished (10h and counting, Nov 28 2026). VACUUM INTO reads in one transaction; WAL lets the bot keep writing.
ssh "$TARGET" "rm -f /var/tmp/lag_snapshot.db && sqlite3 /var/lib/tradingbot/lag_trades.db \"VACUUM INTO '/var/tmp/lag_snapshot.db'\" && gzip -f /var/tmp/lag_snapshot.db"
rsync -z --progress "$TARGET:/var/tmp/lag_snapshot.db.gz" "$OUT.gz"
gunzip -f "$OUT.gz"
ssh "$TARGET" "rm -f /var/tmp/lag_snapshot.db.gz"
echo "wrote $OUT ($(du -h "$OUT" | cut -f1))"
