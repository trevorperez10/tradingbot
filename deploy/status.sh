#!/usr/bin/env bash
# Is the server's lag paper test running, and what has it logged?
#
#   deploy/status.sh root@203.0.113.7
set -euo pipefail
TARGET=${1:?usage: deploy/status.sh user@host}
ssh "$TARGET" "set -e
  echo \"bot: \$(systemctl is-active lagtrader)   tennis: \$(systemctl is-active lagtrader-tennis)   dashboard: \$(systemctl is-active lagtrader-dashboard)   next settle: \$(systemctl show lagtrader-settle.timer -p NextElapseUSecRealtime --value)\"
  echo; journalctl -u lagtrader --no-pager -n 8 -o short-iso
  echo; sqlite3 -readonly -header -column /var/lib/tradingbot/lag_trades.db \"
    SELECT run_id, quotes, datetime(start, 'unixepoch') AS first_utc, datetime(last, 'unixepoch') AS last_utc
    FROM lag_sessions ORDER BY start;\"
  echo; sqlite3 -readonly -header -column /var/lib/tradingbot/lag_trades.db \"
    SELECT run_id, COUNT(*) AS fills, ROUND(SUM(total_cost), 2) AS cost, SUM(status = 'settled') AS settled,
           ROUND(SUM(pnl), 2) AS settled_pnl FROM paper_trades GROUP BY run_id;\"
  echo; echo \"demo exchange: \$( [ -f /etc/tradingbot/demo.env ] && echo ON || echo off )\$( [ -f /var/lib/tradingbot/DEMO_STOP ] && echo ', STOP file present' )\"
  sqlite3 -readonly -header -column /var/lib/tradingbot/lag_trades.db \"
    SELECT date(created_ts, 'unixepoch') AS day, status, COUNT(*) AS orders, SUM(fill_count > 0) AS with_fills,
           ROUND(AVG(latency_ms)) AS avg_ms FROM demo_orders GROUP BY 1, 2 ORDER BY 1 DESC LIMIT 12;\" 2>/dev/null || true
  echo; df -h /var/lib/tradingbot | tail -1; ls -lh /var/lib/tradingbot/lag_trades.db"
