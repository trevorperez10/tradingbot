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
    SELECT run_id, COUNT(*) AS quotes, COUNT(DISTINCT event_id) AS matches,
           datetime(MIN(ts), 'unixepoch') AS first_utc, datetime(MAX(ts), 'unixepoch') AS last_utc
    FROM lag_quotes GROUP BY run_id ORDER BY MIN(ts);\"
  echo; sqlite3 -readonly -header -column /var/lib/tradingbot/lag_trades.db \"
    SELECT run_id, COUNT(*) AS fills, ROUND(SUM(total_cost), 2) AS cost, SUM(status = 'settled') AS settled,
           ROUND(SUM(pnl), 2) AS settled_pnl FROM paper_trades GROUP BY run_id;\"
  echo; df -h /var/lib/tradingbot | tail -1; ls -lh /var/lib/tradingbot/lag_trades.db"
