#!/usr/bin/env bash
# Keep the server dashboard's SSH tunnel open on this Mac, so http://localhost:8501 always works.
#
#   deploy/mac/install_tunnel.sh root@203.0.113.7      # install (or reinstall) and start it
#   deploy/mac/uninstall_tunnel.sh                     # stop and remove it
#
# A per-user LaunchAgent runs `ssh -N -L 8501:127.0.0.1:8501 HOST`: it starts at login, and launchd restarts it
# whenever it exits (laptop sleep, Wi-Fi change, server restart), at most every 30s. It uses your normal SSH key and
# never prompts (BatchMode); the tunnel target is 127.0.0.1 because the server resolves "localhost" to IPv6 first.
# Log: ~/Library/Logs/tradingbot-tunnel.log
set -euo pipefail
TARGET=${1:?usage: deploy/mac/install_tunnel.sh user@host}
LABEL=com.tradingbot.dashboard-tunnel
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
LOG="$HOME/Library/Logs/tradingbot-tunnel.log"

mkdir -p "$HOME/Library/LaunchAgents" "$HOME/Library/Logs"
cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>/usr/bin/ssh</string>
    <string>-N</string>
    <string>-o</string><string>BatchMode=yes</string>
    <string>-o</string><string>ExitOnForwardFailure=yes</string>
    <string>-o</string><string>ServerAliveInterval=15</string>
    <string>-o</string><string>ServerAliveCountMax=3</string>
    <string>-o</string><string>ConnectTimeout=15</string>
    <string>-L</string><string>8501:127.0.0.1:8501</string>
    <string>-L</string><string>8502:127.0.0.1:8502</string>
    <string>$TARGET</string>
  </array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>30</integer>
  <key>StandardErrorPath</key><string>$LOG</string>
  <key>StandardOutPath</key><string>$LOG</string>
</dict>
</plist>
EOF
plutil -lint "$PLIST" >/dev/null
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"
echo "installed $PLIST; dashboards at http://localhost:8501 (Streamlit) and http://localhost:8502 (web) (log: $LOG)"
