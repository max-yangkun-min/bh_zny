#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

if [[ ! -f .env ]]; then
    cp .env.example .env
    echo "已创建 .env，请按需修改后再次运行"
fi

# ── 只把 license 旁路密串从 .env export 进环境 ──
# pydantic-settings 读 .env 只填 Settings 字段、且带 BLADE_HUB_ 前缀过滤，不会把
# BLADE_DEV_LICENSE_UNLOCK 这种无前缀变量填进 os.environ；dev_license_unlock 用
# os.environ.get 读它。这里只单独取这一行 export——不能全量 source .env，否则
# BLADE_HUB_CORS_ORIGINS 等数组值会变成 os.environ 字符串、pydantic 解析报错。
# license 门开发旁路（fail-close 配套，spec 260707-license-fail-close §5A）：
# 单独起 bh（无 bo）时 license 门对 unknown 默认拒、mock 身份也会 403。密串不入库、
# 不写死在脚本——开发者在自己的 .env（gitignore）填 BLADE_DEV_LICENSE_UNLOCK=<密串>，
# 值向维护者索取；模板见 .env.example。源码环境存在 auth/dev_license_unlock.py（镜像
# 构建时剔除并断言），密串校验通过才旁路。BLADE_ENV=production 下旁路恒不生效。
if [[ -z "${BLADE_DEV_LICENSE_UNLOCK:-}" && -f .env ]]; then
    _bdlu_line="$(grep -E '^[[:space:]]*BLADE_DEV_LICENSE_UNLOCK=' .env | tail -1 || true)"
    if [[ -n "$_bdlu_line" ]]; then
        export BLADE_DEV_LICENSE_UNLOCK="${_bdlu_line#*=}"
    fi
    unset _bdlu_line
fi
if [[ -n "${BLADE_DEV_LICENSE_UNLOCK:-}" ]]; then
    echo "==> license 门开发旁路已启用（读自 .env 的 BLADE_DEV_LICENSE_UNLOCK，仅源码环境有效）"
fi

exec uv run python -m blade_hub "$@"
