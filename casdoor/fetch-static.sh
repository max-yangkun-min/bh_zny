#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
DEST="${SCRIPT_DIR}/static"

if [ -d "${DEST}/.git" ]; then
    echo "Static assets exist, pulling updates..."
    git -C "${DEST}" pull
else
    echo "Downloading Casdoor static assets..."
    rm -rf "${DEST}"
    git clone --depth 1 https://github.com/casbin/static.git "${DEST}"
fi

rm -rf "${DEST}/.git"
echo "Done. Assets at ${DEST} ($(du -sh "${DEST}" | cut -f1))"
