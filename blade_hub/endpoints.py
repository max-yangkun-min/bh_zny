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
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

# 服务名全展开，不用缩写（compose 服务 ID bh/ba/bo/bos 是另一套命名，不在此列）。
SERVICE_NAMES = ("os", "hub", "agent", "oauth", "llmGateway", "gitea", "tile")

# 部署器渲染 /opt/blade/endpoints.json，只读挂载到容器内这个路径。
DEFAULT_ENDPOINTS_FILE = "/etc/blade/endpoints.json"

_SERVICE_ENV_RE = re.compile(r"BLADE_SERVICE_[A-Z0-9_]+_URL")

# 显式写成这些值才允许用内部表投影公开表；其余（含未设置、拼错）一律按生产处理。
_DEV_ENVS = {"dev", "development", "local", "test"}

# 允许 base URL 自带 query 的服务——**唯一判据是「消费者是否结构化合并」**，
# 不是「这个服务重不重要」。目前只有 agent：
#   · 后端 _open_solution_url() 用 urlsplit 拆开再合并；
#   · 前端 buildBaSkillEditUrl() 用 URL 构造。
# 两者都能正确保留 ?tenant=acme。其余服务（os 的「上传镜像」跳转等）都是
# `${base}/#open-app?id=...` 这类裸拼接，base 带 query 会被污染成 ?tenant=acme/。
# 将来某个服务的消费者改成结构化合并了，再往这里加。
_QUERY_OK_SERVICES = frozenset({"agent"})

# 服务名以外、同样要从 .env 补读的键（都无 BLADE_HUB_ 前缀，pydantic 不管）。
_DOTENV_EXTRA_KEYS = {"BLADE_ENDPOINTS_FILE", "BLADE_ENV"}


def _normalize(raw: str, *, allow_query: bool = False) -> str:
    """把表里的值规整成可用地址，非法值一律当「未配置」。

    只检查非空是不够的：``auth.example.com``（漏 scheme）能通过非空检查，却在
    下游拼接/跳转时表现成坏链，或让调用方回退到内部地址。边界上校验，坏值当场
    变成「未配置」。
    """
    value = (raw or "").strip().rstrip("/")
    if not value:
        return ""
    # 整串不得含空白或控制字符。必须在 urlparse 之前查 value 而不是查 hostname：
    #   · ``http://bad host`` 的 hostname 是 "bad host"，urlparse 不判非法，
    #     会被当成已配置，然后每次请求都在 DNS 解析处失败——比明确「未配置」难查；
    #   · ``http://bad\nhost`` 更隐蔽：urlparse 按 WHATWG 静默剥掉换行/tab，查
    #     hostname 完全看不出来，而这里返回的是**原始 value**，换行会被原样带进
    #     下游的 base_url。
    # 故意只做这一层黑名单，不写 RFC 主机名校验器：方案原文写明不为 punycode /
    # IPvFuture 这类边界堆复杂校验。IPv6（[::1]）与 IDN 照常放行。
    if any(c.isspace() or ord(c) < 0x20 or c == "\\" for c in value):
        logger.warning("忽略非法地址 %r——含空白、换行或控制字符", raw)
        return ""
    try:
        parsed = urlparse(value)
        # 判 hostname 而非 netloc：``http://:8080`` 的 netloc 是 ":8080"（非空）但
        # 没有主机名，混过 netloc 检查后会拼出连不上的地址。
        host = parsed.hostname
        # 端口也要在这里碰一下：urllib 只在**访问 .port 时**才报畸形端口，
        # 光看 hostname 的话 ``http://gitea:bad`` 会被判成已配置，然后在
        # httpx.AsyncClient(base_url=...) 构造时抛 InvalidURL——用一个「已配置」
        # 的坏值把请求打崩，而不是走「未配置」的降级分支。
        parsed.port
    except ValueError:
        # urlparse 对畸形的方括号主机（``http://[bad``）直接抛 ValueError。
        # 这里必须接住：本模块在 import 期就会跑（_load_dotenv），漏接会让进程起不来；
        # 公开表里出现同样的值则让 /config.json 返 500，而不是「按未配置处理」。
        parsed, host = None, None
    if parsed is None or parsed.scheme not in ("http", "https") or not host:
        logger.warning("忽略非法地址 %r——必须是带 scheme 与 host 的绝对 http(s) URL", raw)
        return ""
    # base URL 里带 fragment 会静默打错端点：调用方一律用 base + path 拼接，
    # ``http://bo:8080#frag`` + ``/api/v1/internal/gitea/pat`` 拼出来的请求实际
    # path 是 ``/``——# 之后全被当成 fragment 吞掉，请求打到根路径拿个意料之外的
    # 响应，而不是明确失败。
    #
    # path 不判——反代子路径是正常形态（``https://example.com/hub``）。
    # query 按投影区分，见 allow_query。
    # 判 "#" 字符本身而不是 parsed.fragment：``http://bo:8080/#`` 的 fragment 是
    # 空串，但 # 还留在返回值里，下游字符串拼接照样被吞（与上面换行那条同理——
    # 本函数返回的是原始 value，不是 urlparse 重组的结果）。
    if "#" in value:
        logger.warning("忽略非法地址 %r——base URL 不能带 # fragment（会让拼出的请求打到根路径）", raw)
        return ""
    # query 同理会被字符串拼接吞掉：``http://bo:8080?x=1`` + ``/api/v1/...`` 的请求
    # path 是 ``/``，整条 API 路径跑进了 query 里。取 PAT、license 校验、BO 探活
    # 全是这种裸拼接，所以**内部投影一律不许带 query**。
    #
    # 公开投影里也只有 _QUERY_OK_SERVICES 里的服务放行（见那里的说明）：
    # 判据是消费者是否结构化合并，不是投影本身。
    if not allow_query and "?" in value:
        logger.warning("忽略非法地址 %r——内部投影的 base URL 不能带 ? query（会被拼接吞掉）", raw)
        return ""
    return value


_dev_projection_warned = False


def _load_dotenv(path: Path = Path(".env")) -> None:
    """把 ``.env`` 里的服务表变量补进 ``os.environ``（真实环境变量优先）。

    这些变量**不是** Settings 字段（它们无 ``BLADE_HUB_`` 前缀、跨组件共用同一份命名），
    而 pydantic-settings 读 ``.env`` 只填字段、不回写环境——不补这一手，照 .env.example
    配好的开发者会看到「配了等于没配」：Gitea 静默降级 local、部署能力关闭。
    ``BLADE_ENV`` 同理：.env.example 把它作为开发投影的开关记在案上，漏读的话
    本地开发照文档配了 ``BLADE_ENV=dev`` 也开不出投影，公开表恒为空。
    只认这几个键，不做整体 source（数组值等交给 pydantic 自己解析）。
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
        if not (_SERVICE_ENV_RE.fullmatch(key) or key in _DOTENV_EXTRA_KEYS):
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
    # 内部地址一律不许带 query：消费者都是 base + path 裸拼接。
    return _normalize(os.environ.get(_env_key(name)) or "") or None


def service_url(name: str) -> str:
    """内部地址，未配抛 :class:`ServiceNotConfigured`。用于必需依赖。"""
    url = optional_service_url(name)
    if not url:
        raise ServiceNotConfigured(f"服务 {name!r} 的内部地址未配置（缺 {_env_key(name)}）")
    return url


# ---------------------------------------------------------------------------
# 公开投影：浏览器与用户可见地址
# ---------------------------------------------------------------------------


def _dev_projection_allowed() -> bool:
    """能否用内部表投影出公开表。

    **显式 opt-in，默认关闭**：只有 ``BLADE_ENV`` 明确写了开发类环境才允许。
    未设置、拼错（prod / online）一律视为生产——这条判据把关的是「内部地址会不会
    被发到浏览器」，不能让漏配一个环境变量就把它打开。
    """
    return os.environ.get("BLADE_ENV", "").strip().lower() in _DEV_ENVS


def load_public_endpoints() -> dict[str, str]:
    """浏览器可见的公开表。``/config.json`` 直出这份内容。

    缺文件时**默认不投影**（fail closed）：只有 ``BLADE_ENV`` 显式是
    dev/development/local/test 才允许用内部表顶替，并打一行开发警告——内部地址
    会被原样发到浏览器，这个开关不能靠「没写 production」来打开。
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
        out: dict[str, str] = {}
        for k, v in services.items():
            # 公开投影按服务放行 query：只有消费者结构化合并的服务才允许。
            if (
                k in SERVICE_NAMES
                and isinstance(v, str)
                and (url := _normalize(v, allow_query=k in _QUERY_OK_SERVICES))
            ):
                out[k] = url
        return out

    if not _dev_projection_allowed():
        logger.warning(
            "公开服务表 %s 不存在；所有用户可见地址按未配置处理"
            "（本地开发想用内部表顶替，设 BLADE_ENV=dev）",
            path,
        )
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
