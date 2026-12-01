#!/usr/bin/env bash
# Refresh the server's tax ledger now and copy it to ./tax/ (git-ignored: it's your financial record).
#   deploy/pull_tax.sh root@HOST
set -euo pipefail
TARGET=${1:?usage: deploy/pull_tax.sh user@host}
# Kalshi (tax-ledger) into ./tax/, Polymarket US (pmus-tax-ledger) into ./tax/polymarket-us/.
ssh "$TARGET" "sudo systemctl start tax-ledger.service && journalctl -u tax-ledger --no-pager -n 30 -o cat | sed -n '/^{/,/^}/p'"
ssh "$TARGET" "[ -f /etc/tradingbot/pmus.env ] && sudo systemctl start pmus-tax-ledger.service && journalctl -u pmus-tax-ledger --no-pager -n 30 -o cat | sed -n '/^{/,/^}/p' || true"
mkdir -p tax/polymarket-us
scp -q "$TARGET:/var/lib/tradingbot/tax/*" tax/
scp -q "$TARGET:/var/lib/tradingbot/tax-pmus/*" tax/polymarket-us/ 2>/dev/null || true
echo "copied to ./tax/: $(ls tax | tr '\n' ' ')"
echo "copied to ./tax/polymarket-us/: $(ls tax/polymarket-us 2>/dev/null | tr '\n' ' ')"
