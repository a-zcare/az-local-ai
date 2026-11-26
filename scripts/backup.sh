#!/usr/bin/env bash
set -euo pipefail
umask 077

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DEST="$HOME/local-ai-backups"

mkdir -p "$DEST"

ARCHIVE="$DEST/local-ai-config-$(date +%Y%m%d-%H%M%S).tar.gz"

cd "$ROOT"

tar \
    --exclude='__pycache__' \
    --exclude='*.key' \
    --exclude='*.pem' \
    --exclude='*.token' \
    --exclude='*.log' \
    --exclude='*.pid' \
    --exclude='.env' \
    --exclude='.env.*' \
    --exclude='*.bak*' \
    --exclude='*.backup*' \
    --exclude='credentials.json' \
    --exclude='auth.json' \
    -czf "$ARCHIVE" \
    compose.yaml install.sh .gitignore \
    configs installer integrations launcher \
    models scripts workflows tests .github

tar -tzf "$ARCHIVE" >/dev/null
sha256sum "$ARCHIVE" > "$ARCHIVE.sha256"
sha256sum -c "$ARCHIVE.sha256"

echo "BACKUP: PASS"
ls -lh "$ARCHIVE"
