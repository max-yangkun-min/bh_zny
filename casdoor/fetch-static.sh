#!/usr/bin/env bash
# 下载 Casdoor 所需的离线静态资源（图标、字体、logo 等）。
# 构建 Docker 镜像前运行一次即可：
#   bash casdoor/fetch-static.sh
#   docker compose -f docker-compose.casdoor.yml build

set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
DEST="$SCRIPT_DIR/static"

if [ -d "$DEST/.git" ]; then
    echo "静态资源已存在，执行 git pull 更新..."
    git -C "$DEST" pull
else
    echo "下载 Casdoor 静态资源..."
    rm -rf "$DEST"
    git clone --depth 1 https://github.com/casbin/static.git "$DEST"
fi

rm -rf "$DEST/.git"
echo "完成。静态资源已下载到 $DEST（$(du -sh "$DEST" | cut -f1)）"
