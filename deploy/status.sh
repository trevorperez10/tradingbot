#!/usr/bin/env bash
# Is the server's lag paper test running, and what has it logged?
#
#   deploy/status.sh root@203.0.113.7
set -euo pipefail
TARGET=${1:?usage: deploy/status.sh user@host}
ssh "$TARGET" "set -e
  echo \"bot: \$(systemctl is-active lagtrader)   polymarket-us log: \$(systemctl is-active pmus-logger)   arb log: \$(systemctl is-active arb-logger)   maker log: \$(systemctl is-active mm-logger)   kalshi maker log: \$(systemctl is-active mmk-logger)   dashboard: \$(systemctl is-active lagtrader-dashboard)   next settle: \$(systemctl show lagtrader-settle.timer -p NextElapseUSecRealtime --value)\"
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
  echo; echo \"REAL MONEY: \$( [ -f /etc/tradingbot/live.env ] && echo ON || echo off )\$( [ -f /var/lib/tradingbot/LIVE_STOP ] && echo ', LIVE_STOP file present' )\"
  sqlite3 -readonly -header -column /var/lib/tradingbot/lag_trades.db \"
    SELECT date(created_ts, 'unixepoch') AS day, status, COUNT(*) AS orders, SUM(fill_count > 0) AS filled,
           ROUND(SUM(cost), 2) AS cost, SUM(settled_ts IS NOT NULL) AS settled, ROUND(SUM(pnl), 2) AS pnl,
           ROUND(AVG(latency_ms)) AS avg_ms FROM live_orders GROUP BY 1, 2 ORDER BY 1 DESC LIMIT 14;
    SELECT ROUND(COALESCE(SUM(pnl), 0), 2) AS settled_pnl_total, ROUND(SUM(CASE WHEN settled_ts IS NULL THEN cost END), 2)
           AS open_cost FROM live_orders WHERE fill_count > 0;
    SELECT datetime(created_ts, 'unixepoch') AS utc, ticker, error FROM live_orders WHERE status != 'accepted'
           ORDER BY created_ts DESC LIMIT 5;\" 2>/dev/null || true
  echo; echo \"POLYMARKET US REAL MONEY: \$( [ -f /etc/tradingbot/pmus.env ] && echo ON || echo off )\$( [ -f /var/lib/tradingbot/PMUS_STOP ] && echo ', PMUS_STOP file present' )\"
  echo \"MAKER PILOT: service \$(systemctl is-active mm-live 2>/dev/null), real money \$( [ -f /etc/tradingbot/mm-live.env ] && echo ON || echo off )\$( [ -f /var/lib/tradingbot/MM_STOP ] && echo ', MM_STOP file present' )\"
  echo \"HEDGED QUOTING SHADOW: service \$(systemctl is-active mm-hedged 2>/dev/null)\"; [ -f /var/lib/tradingbot/mm_hedged.db ] && (cd /opt/tradingbot && sudo -u bot .venv/bin/python mm_live.py --db /var/lib/tradingbot/mm_hedged.db --report) || true
  echo; echo 'POLYMARKET US LOG'; [ -f /var/lib/tradingbot/pmus.db ] && (cd /opt/tradingbot && sudo -u bot .venv/bin/python pmus_trader.py --report --db /var/lib/tradingbot/pmus.db) || echo 'not started'
  echo; echo 'RESTING-ORDER (MAKER) TEST LOG'; [ -f /var/lib/tradingbot/mm.db ] && (cd /opt/tradingbot && sudo -u bot .venv/bin/python mm_logger.py --report --db /var/lib/tradingbot/mm.db) || echo 'not started'
  echo; [ -f /var/lib/tradingbot/depth.db ] && (cd /opt/tradingbot && sudo -u bot .venv/bin/python depth_logger.py --report --db /var/lib/tradingbot/depth.db) || echo 'Global depth log: not started'
  echo; echo 'KALSHI-ANCHORED MAKER TEST'; [ -f /var/lib/tradingbot/mmk.db ] && (cd /opt/tradingbot && sudo -u bot .venv/bin/python mmk_logger.py --report --db /var/lib/tradingbot/mmk.db && sudo -u bot .venv/bin/python mmk_sim.py --db /var/lib/tradingbot/mmk.db | tail -2) || echo 'not started'
  echo; echo 'KALSHI + POLYMARKET US ARBITRAGE LOG'; [ -f /var/lib/tradingbot/arb.db ] && (cd /opt/tradingbot && sudo -u bot .venv/bin/python arb_logger.py --report --db /var/lib/tradingbot/arb.db) || echo 'not started'
  echo; df -h /var/lib/tradingbot | tail -1; ls -lh /var/lib/tradingbot/lag_trades.db"
