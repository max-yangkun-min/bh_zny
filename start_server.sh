#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

if [[ ! -f .env ]]; then
    cp .env.example .env
    echo "已创建 .env，请按需修改后再次运行"
fi

exec uv run python -m skill_registry "$@"
