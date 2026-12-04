#!/usr/bin/env bash
# Stop and remove the dashboard tunnel LaunchAgent installed by install_tunnel.sh.
set -euo pipefail
LABEL=com.tradingbot.dashboard-tunnel
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
rm -f "$HOME/Library/LaunchAgents/$LABEL.plist"
echo "removed $LABEL"
