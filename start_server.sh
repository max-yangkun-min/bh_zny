#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

if [[ ! -f .env ]]; then
    cp .env.example .env
    echo "已创建 .env，请按需修改后再次运行"
fi

# ── license 门开发旁路（fail-close 配套，spec 260707-license-fail-close §5A） ──
# 单独起 bh（无 bo）时 license 门对 unknown 默认拒，mock 身份也会被 403。
# 源码环境存在 auth/dev_license_unlock.py（镜像构建时剔除并断言），密串校验通过则
# 旁路 license 门。要连真 bo 调试 license 行为：启动前 export BLADE_OAUTH_URL 或
# 在 .env 配好 license_url；BLADE_ENV=production 下旁路恒不生效。
# 明文只在本脚本，不落 .env（避免明文入库/被 bind mount 带走）。
if [[ -z "${BLADE_HUB_LICENSE_URL:-}" && -z "${BLADE_DEV_LICENSE_UNLOCK:-}" ]]; then
    export BLADE_DEV_LICENSE_UNLOCK="bdlu-1adbb4e4162764e0c5e4e7106551c3e9601ab382da351e78"
    echo "==> license 门开发旁路已启用（BLADE_DEV_LICENSE_UNLOCK，仅源码环境有效）"
fi

exec uv run python -m blade_hub "$@"
