#!/usr/bin/env bash
# Refresh the server's tax ledger now and copy it to ./tax/ (git-ignored: it's your financial record).
#   deploy/pull_tax.sh root@HOST
set -euo pipefail
TARGET=${1:?usage: deploy/pull_tax.sh user@host}
ssh "$TARGET" "sudo systemctl start tax-ledger.service && journalctl -u tax-ledger --no-pager -n 30 -o cat | sed -n '/^{/,/^}/p'"
mkdir -p tax
scp -q "$TARGET:/var/lib/tradingbot/tax/*" tax/
echo "copied to ./tax/: $(ls tax | tr '\n' ' ')"
