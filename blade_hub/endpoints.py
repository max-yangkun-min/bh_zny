"""服务地址查表——一张表，两个投影（线上部署方案 RFC v2.1 阶段一）。

地址不推导，只枚举。代码里只留服务名，端口与主机都是数据：

- **内部投影**（env ``BLADE_SERVICE_<NAME>_URL``）：后端互调、JWKS、服务端 HTTP。
  走容器内网，不过反向代理。
- **公开投影**（``endpoints.json``，经 ``/config.json`` 下发）：浏览器跳转、用户链接、
  回调、分享/二维码、写进 Prompt 的用户可见地址。

按**用途**选投影，不按进程选：后端两种用途都有，所以两套都能查。两套投影不得混用，
也不得互相推导（不许拿内部地址改 host/端口造公开地址，反之亦然）。
"""

from __future__ import annotations

import json
import logging
import os
import re
from pathlib import Path

logger = logging.getLogger(__name__)

# 服务名全展开，不用缩写（compose 服务 ID bh/ba/bo/bos 是另一套命名，不在此列）。
SERVICE_NAMES = ("os", "hub", "agent", "oauth", "llmGateway", "gitea", "tile")

# 部署器渲染 /opt/blade/endpoints.json，只读挂载到容器内这个路径。
DEFAULT_ENDPOINTS_FILE = "/etc/blade/endpoints.json"

_SERVICE_ENV_RE = re.compile(r"BLADE_SERVICE_[A-Z0-9_]+_URL")

_dev_projection_warned = False


def _load_dotenv(path: Path = Path(".env")) -> None:
    """把 ``.env`` 里的服务表变量补进 ``os.environ``（真实环境变量优先）。

    这些变量**不是** Settings 字段（它们无 ``BLADE_HUB_`` 前缀、跨组件共用同一份命名），
    而 pydantic-settings 读 ``.env`` 只填字段、不回写环境——不补这一手，照 .env.example
    配好的开发者会看到「配了等于没配」：Gitea 静默降级 local、部署能力关闭。
    只认服务表相关的键，不做整体 source（数组值等交给 pydantic 自己解析）。
    """
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError:
        return
    for line in raw.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        if not (_SERVICE_ENV_RE.fullmatch(key) or key == "BLADE_ENDPOINTS_FILE"):
            continue
        if key in os.environ:  # 显式 env 压过 .env
            continue
        value = value.split(" #", 1)[0].strip().strip("\"'")
        if value:
            os.environ[key] = value


class ServiceNotConfigured(RuntimeError):
    """必需的服务地址未配置——明确失败，绝不猜一个可能错的地址。"""


def _env_key(name: str) -> str:
    """``llmGateway`` → ``BLADE_SERVICE_LLM_GATEWAY_URL``。"""
    snake = re.sub(r"(?<!^)(?=[A-Z])", "_", name).upper()
    return f"BLADE_SERVICE_{snake}_URL"


def _check_name(name: str) -> None:
    if name not in SERVICE_NAMES:
        raise ValueError(f"未知服务名 {name!r}；可用：{', '.join(SERVICE_NAMES)}")


# ---------------------------------------------------------------------------
# 内部投影：后端互调
# ---------------------------------------------------------------------------


def optional_service_url(name: str) -> str | None:
    """内部地址，未配返回 None（调用方把相关功能报「未配置」）。"""
    _check_name(name)
    return (os.environ.get(_env_key(name)) or "").strip().rstrip("/") or None


def service_url(name: str) -> str:
    """内部地址，未配抛 :class:`ServiceNotConfigured`。用于必需依赖。"""
    url = optional_service_url(name)
    if not url:
        raise ServiceNotConfigured(f"服务 {name!r} 的内部地址未配置（缺 {_env_key(name)}）")
    return url


# ---------------------------------------------------------------------------
# 公开投影：浏览器与用户可见地址
# ---------------------------------------------------------------------------


def _is_production() -> bool:
    return os.environ.get("BLADE_ENV", "").strip().lower() == "production"


def load_public_endpoints() -> dict[str, str]:
    """浏览器可见的公开表。``/config.json`` 直出这份内容。

    生产环境只认文件：缺文件即空表（相关入口一律「未配置」），**禁止**用内部表投影——
    内部地址会被原样发到浏览器。非生产缺文件时投影内部表并打一行 dev 警告，
    让本地开发不必维护第二份配置。
    """
    global _dev_projection_warned

    path = Path(os.environ.get("BLADE_ENDPOINTS_FILE") or DEFAULT_ENDPOINTS_FILE)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raw = None
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("公开服务表 %s 读取失败：%s；按未配置处理", path, exc)
        return {}

    if raw is not None:
        services = raw.get("services") if isinstance(raw, dict) else None
        if not isinstance(services, dict):
            logger.warning("公开服务表 %s 缺 services 对象；按未配置处理", path)
            return {}
        # 只认非空字符串：部署器渲染出的 null/false 是「未配置」，str() 会把它们
        # 变成 "None"/"False" 这种非空假地址，前端据此显示入口、后端据此生成坏链。
        return {
            k: v.strip().rstrip("/")
            for k, v in services.items()
            if k in SERVICE_NAMES and isinstance(v, str) and v.strip()
        }

    if _is_production():
        logger.warning("公开服务表 %s 不存在；所有用户可见地址按未配置处理", path)
        return {}

    projected = {n: u for n in SERVICE_NAMES if (u := optional_service_url(n))}
    if not _dev_projection_warned:
        _dev_projection_warned = True
        logger.warning(
            "开发投影：公开服务表 %s 不存在，暂用内部表 BLADE_SERVICE_* 顶替（%s）。"
            "生产环境必须挂载真实文件。",
            path,
            ", ".join(projected) or "空",
        )
    return projected


def public_service_url(name: str) -> str | None:
    """用户可见地址，未配返回 None（调用方隐藏入口，不得拿内部地址顶上去）。"""
    _check_name(name)
    return load_public_endpoints().get(name)


_load_dotenv()
