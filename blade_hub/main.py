import argparse
import asyncio
import contextlib
import json
import logging
import os
import time
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import uvicorn
from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from .auth import build_auth_router, close_auth_runtime
from .auth import bo_authz
from .auth.db import configure_user_db
from .auth.gitea_provisioning import close_gitea_provisioning_runtime, start_gitea_provisioning_runtime
from .auth.routes import apply_auth_cookie_security
from .bootstrap import run_bootstrap
from .config import settings
from . import database as _db, skill_catalog
from .database import configure_database, init_db
from .endpoints import load_public_endpoints, optional_service_url
from .kb.parse import SUPPORTED_EXT
from .registry.router import build_all as build_registry_routers
from .registry.seed import seed_builtin
from .gitea.crypto import assert_encryption_ready
from .gitea.runtime import close_gitea_client, get_gitea_client
from .kb.pipeline import get_indexer
from .kb.router import router as kb_router
from .local.routers.skills import router as local_skills_router
from .local.routers.solutions import router as local_solutions_router
from .routers.me import router as me_router
from .routers.config import router as config_router
from .routers.orgs import router as orgs_router
from .routers.resources import router as resources_router
from .routers.featured import router as featured_router
from .routers.skill_sharing import router as skill_sharing_router
from .routers.skill_archive import router as skill_archive_router
from .routers.skill_stats_router import router as skill_stats_router
from .routers.skills import router as gitea_skills_router
from .software_factory.router import router as software_factory_router
from .solutions.routers.solutions import router as gitea_solutions_router

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)-7s] %(name)s - %(message)s")
for _lib in ("httpcore", "httpx"):
    logging.getLogger(_lib).setLevel(logging.WARNING)
logger = logging.getLogger(__name__)


def _app_version() -> str | None:
    """当前应用版本（侧边栏展示 + schema_meta 审计）。

    优先读 env ``BLADE_HUB_APP_VERSION``——发版时由镜像构建从 git release tag
    塞入（见 Dockerfile + .github/workflows），保证「跑着的镜像版本 = 发版 tag」。
    pyproject 的静态 version 没人 bump（团队只打 tag），所以包元数据只作本地兜底。
    """
    import os

    env = (os.environ.get("BLADE_HUB_APP_VERSION") or "").strip().lstrip("vV")
    if env:
        return env
    from importlib.metadata import PackageNotFoundError, version

    try:
        return version("blade-hub")
    except PackageNotFoundError:
        return None


@asynccontextmanager
async def lifespan(app: FastAPI):
    mode = settings.runtime_mode()
    logger.info("Starting skill registry (mode=%s)...", mode)
    # 数据代号/降级保护是 SQLite 存量盒子专属机制（裸 sqlite3 读 auth.db.schema_meta）。
    # 外部统一库（PG/达梦）是全新库、schema 由 Alembic 管，无历史代号可言——整体跳过，
    # 也避免 run_startup_generation 在 PG 部署下误建一个游离的 sqlite 文件。
    if not settings.external_db():
        # 降级保护必须在任何 schema 写入【之前】：数据代号比本程序新则拒启动（Codex P2）。
        from .migration.generation import precheck_downgrade, run_startup_generation

        precheck_downgrade(settings.auth_db_path)

    configure_user_db(settings.auth_db_path)
    # Resource 表（datasource / tool / kb / agent...）的存储：默认独立 sqlite 文件，
    # 配了 BLADE_HUB_DATABASE_URL 则走 PG/达梦（schema 由 Alembic 建）。
    configure_database(settings.resources_db_url_or_path())
    await init_db()

    if not settings.external_db():
        # 数据架构代(generation)：盖初始代号 + 跑迁移链。详见
        # docs/legacy-data-migration-and-generation.md。
        gen = run_startup_generation(
            settings.auth_db_path,
            legacy_present=False,  # 迁移走页面拖拽上传，启动期无固定 legacy 源
            app_version=_app_version(),
        )
        logger.info("数据架构代: V%d", gen)
    else:
        logger.info("外部统一库(PG)模式：跳过 SQLite 数据代号/降级机制，schema 由 Alembic 管")
        # 存量 sqlite 文件不会自动迁进 PG——PG 是全新库。若两者并存，提醒运维别以为
        # 数据自动搬过来了（sqlite→PG 数据迁移是独立步骤，不在启动期做）。
        from pathlib import Path as _P

        stray = [p for p in (settings.auth_db_path, settings.resources_db_path) if _P(p).exists()]
        if stray:
            logger.warning(
                "检测到存量 SQLite 文件 %s，但已配 BLADE_HUB_DATABASE_URL 走外部库——"
                "这些 sqlite 数据【不会】自动迁移，应用将从空 PG 库起步。如需迁移请单独导数据。",
                stray,
            )
    if mode == "gitea":
        start_gitea_provisioning_runtime()
        # 触发 GiteaClient 初始化日志（不强制——base_url 缺省时返回 None）
        get_gitea_client()
        # 启动期 bootstrap——preset org / seed repo / topics。Gitea 不可达时不抛，
        # 由 bootstrap 内部 log warning 后继续。
        try:
            await run_bootstrap()
        except Exception:
            logger.exception("bootstrap 抛出未捕获异常——继续启动")
    else:
        # 本地模式：确保目录存在，提示用户在哪儿放 skill / solution
        from pathlib import Path as _Path

        root = _Path(settings.local_data_path)
        (root / "skills").mkdir(parents=True, exist_ok=True)
        (root / "solutions").mkdir(parents=True, exist_ok=True)
        logger.info("本地模式数据根目录: %s", root.resolve())
    # 注册表内置资源(插件/工作流/Hook 演示)——两种 mode 都 seed,不依赖 Gitea。
    try:
        async with _db.async_session_factory() as session:
            seeded = await seed_builtin(session)
        logger.info("注册表内置资源 seed 完成: %d 个", seeded)
    except Exception:
        logger.exception("注册表内置资源 seed 失败——继续启动")
    if mode == "gitea" and not settings.auth_enabled():
        logger.warning("gitea 模式但 auth 未启用:注册表(插件/工作流/Hook)所有请求共用 owner=local")
    # 知识库索引后台协程（docs/knowledge-base-design.md §4）
    await get_indexer().start()
    background: list[asyncio.Task] = []
    if mode == "gitea" and skill_catalog.enabled() and (client := get_gitea_client()) is not None:
        await skill_catalog.invalidate()
        background.append(asyncio.create_task(skill_catalog.run_reconciler(client)))
    if mode == "gitea" and settings.auth_enabled() and settings.skill_lifecycle_interval > 0:
        from .skill_lifecycle import run_reconciler

        background.append(asyncio.create_task(run_reconciler(settings.skill_lifecycle_interval)))
    if mode == "gitea" and settings.skill_archive_interval > 0:
        from .skill_archive import run_archive_sweeper

        background.append(asyncio.create_task(run_archive_sweeper(settings.skill_archive_interval)))
    if mode == "gitea" and settings.star_cleanup_interval > 0:
        from .star_cleanup import run_star_cleanup

        background.append(asyncio.create_task(run_star_cleanup(settings.star_cleanup_interval)))
    logger.info("Startup complete: mode=%s auth_enabled=%s", mode, settings.auth_enabled())

    yield

    for task in background:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
    await get_indexer().stop()
    await bo_authz.close()
    await close_auth_runtime()
    if mode == "gitea":
        await close_gitea_provisioning_runtime()
        await close_gitea_client()
    logger.info("Skill registry shut down")


_enable_api_docs = settings.enable_api_docs
_API_DOC_PATHS = {"docs", "docs/oauth2-redirect", "redoc", "openapi.json"}
app = FastAPI(
    title="Blade Hub",
    lifespan=lifespan,
    docs_url="/docs" if _enable_api_docs else None,
    redoc_url="/redoc" if _enable_api_docs else None,
    openapi_url="/openapi.json" if _enable_api_docs else None,
    swagger_ui_oauth2_redirect_url="/docs/oauth2-redirect" if _enable_api_docs else None,
)

# 旧 skill 路径转发（迁入公司之后）。挂在 CORS 之外、路由之前
if settings.runtime_mode() == "gitea":
    from .skill_aliases import SkillAliasMiddleware

    app.add_middleware(SkillAliasMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[origin for origin in settings.cors_origins if origin.strip() != "*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def set_security_headers(response: Response) -> None:
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")


@app.exception_handler(500)
async def internal_server_error(_request: Request, _exc: Exception) -> Response:
    response = PlainTextResponse("Internal Server Error", status_code=500)
    set_security_headers(response)
    return response


@app.middleware("http")
async def add_security_headers(request, call_next):
    path = request.url.path.rstrip("/")
    measured = request.method == "GET" and path in ("/api/skills", "/api/me/skills", "/api/kb")
    started = time.monotonic()
    status = 500
    try:
        response = await call_next(request)
        set_security_headers(response)
        apply_auth_cookie_security(request, response)
        status = response.status_code
        return response
    finally:
        if measured:
            logger.info("hub_catalog path=%s status=%d duration_ms=%.1f",
                        path, status, (time.monotonic() - started) * 1000)


app.include_router(build_auth_router())
# 按 runtime mode 挂载 skills/solutions 路由：Gitea 配了走 Gitea 版（需鉴权 + 业务全集），
# 否则走 local 版（无鉴权、无版本、文件系统直读）。运行时不切换——重启换模式。
if settings.runtime_mode() == "gitea":
    app.include_router(skill_stats_router, prefix="/api")
    app.include_router(skill_sharing_router, prefix="/api")
    app.include_router(skill_archive_router, prefix="/api")
    app.include_router(featured_router, prefix="/api")
    app.include_router(gitea_skills_router, prefix="/api")
    app.include_router(gitea_solutions_router, prefix="/api")
    app.include_router(me_router, prefix="/api")
    app.include_router(orgs_router, prefix="/api")
    # 软件工厂模板：gitea-native（模板 = 专用 org 下的 template-- repo），只读展示 + 下载。
    # 仅 gitea 模式提供；本地模式只保留 skill / solution。
    app.include_router(software_factory_router, prefix="/api")
    # 旧版(V1)数据迁移——拖拽上传旧 sqlite 备份包，经裸 sqlite3 写 auth.db 账本。
    # 仅 SQLite 存量盒子需要；外部统一库(PG/达梦)是全新库、无 legacy 可迁，故不挂载。
    if not settings.external_db():
        from .routers.migration import router as migration_router

        app.include_router(migration_router, prefix="/api")
else:
    app.include_router(local_skills_router, prefix="/api")
    app.include_router(local_solutions_router, prefix="/api")

    # local 模式没有"已安装/star"概念，但 blade-agent 会调 /api/me/skills 计数来判断
    # 技能商店是否连通——缺这条路由它会判 remote_connected=false，UI 显示「尚未登录技能
    # 商店」。回个空列表即可：BA 收到 200 → 连通，显示「已安装 0 个技能」。
    @app.get("/api/me/skills")
    async def _local_me_skills() -> dict:
        return {"skills": [], "total": 0}

# Resource 路由在两种 mode 下都暴露——存储独立、不依赖 Gitea。
app.include_router(resources_router, prefix="/api")
app.include_router(config_router, prefix="/api")
# 插件 / 工作流 / Hook 注册表:纯私人,PG/SQLite + 数据目录,同样两种 mode 都暴露。
for _registry_router in build_registry_routers():
    app.include_router(_registry_router, prefix="/api")
app.include_router(kb_router, prefix="/api")


def _auth_mock() -> bool:
    """是否 mock 鉴权（本地无真实 casdoor）。前端据此跳过登出时跳外部 SSO end-session
    ——mock 下那个 URL（如 host:19000/logout）根本不存在、会把页面跳死。
    bh 不走 SDK 的模块级 configure()，从自己的 BladeAuth 实例读 config。"""
    try:
        from .auth.setup import get_auth

        auth = get_auth()
        return bool(auth and auth.config.oauth.mock)
    except Exception:  # noqa: BLE001
        return False


def _archive_days() -> float:
    from . import skill_archive

    return settings.skill_archive_days if settings.runtime_mode() == "gitea" and skill_archive.enabled() else 0.0


@app.get("/api/runtime")
async def runtime_info():
    """前端启动时拿来判断 UI 该露哪些入口。"""
    return {
        "mode": settings.runtime_mode(),
        "auth_enabled": settings.auth_enabled(),
        # gitea 模式下迁移入口常驻（拖拽上传备份包即可）。但外部库(PG)模式不挂载
        # /api/migration（SQLite 专属），故此处必须同判据，否则前端露按钮点了 404。
        "legacy_migration_enabled": settings.runtime_mode() == "gitea"
        and not settings.external_db(),
        # 应用版本（= blade-hub 包版本，pyproject）。侧边栏展示，空=不显示。
        "app_version": _app_version(),
        # mock 鉴权：前端登出时不跳外部 SSO（mock 没有真 casdoor，跳了就 404）。
        "auth_mock": _auth_mock(),
        # 删除进归档区保留几天（0 = 删除即真删）。前端删除确认框据此说清楚能不能恢复
        "skill_archive_days": _archive_days(),
        # 知识库可上传的扩展名——由后端 SUPPORTED_EXT 直出，前端 <input accept> 直接用。
        # 两边各维护一份手写清单必然跑偏（前端漏了 .py/.go/.sql 等，用户在选择框里
        # 根本选不中这些其实支持的文件），所以这里定单一真值来源。
        "kb_supported_ext": sorted(SUPPORTED_EXT),
    }


@app.get("/config.json")
async def public_config():
    """公开服务表——浏览器按 ``new URL("config.json", document.baseURI)`` 自定位来取。

    只含公开投影（用户可见地址），内部地址绝不出现在这里：这份响应会被原样发到浏览器。
    ``no-store`` 不能少——被缓存的话，改了配置对老用户的浏览器不生效，而且只有他们不生效。
    """
    return Response(
        content=json.dumps({"services": load_public_endpoints()}, ensure_ascii=False),
        media_type="application/json",
        headers={"Cache-Control": "no-store"},
    )


@app.get("/api/health")
async def health():
    """存活探针（liveness）：进程能响应就 200，**绝不探后端**（不碰 Gitea）。

    容器 HEALTHCHECK 用它——Gitea 抖动/卡顿不该把容器判成 unhealthy，也不该让探测
    被一次 5s 的 Gitea 调用拖住甚至堆积。要判断"后端真的可用"（部署验收/就绪）用
    ``/api/ready``。
    """
    return {"status": "ok", "mode": settings.runtime_mode()}


def _pat_encryption_ready() -> bool:
    """PAT 加密钥能否加载。OAuth 开启时登录会触发供给，供给存 PAT 前必须能加密——
    钥缺失/无效会让供给静默跳过、用户拿不到 gitea 凭证，过门后写路径全 503。"""
    try:
        assert_encryption_ready()
        return True
    except Exception:
        return False


async def _bo_link_healthy() -> bool:
    """委托模式下探一把 BO 内部端点可达性（GET {内部投影的 oauth 地址}/health）。

    委托部署的供给依赖 BO 真能返回 PAT；BO 宕机或 oauth 内部地址配错时，供给会静默
    失败、随后请求回退到缺 admin token 路径报 503——就绪必须在此之前判失败。
    （secret 是否正确没有无副作用的认证端点可探，这里只保证可达性。）
    """
    base = optional_service_url("oauth")
    if not base:
        return False
    try:
        async with httpx.AsyncClient(timeout=settings.gitea_http_timeout) as cli:
            resp = await cli.get(f"{base}/health")
        return resp.status_code == 200
    except Exception:
        return False


@app.get("/api/ready")
async def ready(response: Response):
    """就绪探针（readiness）：后端真的可用才 200，否则 503。

    - gitea 模式（内部投影里有 ``gitea``）：Gitea 必须可达 **且 admin token 必须有效**。
      只"可达"不够——token 空/失效时匿名/未配发请求仍会 503（见 routers/skills.py），
      所以这里实打一把鉴权调用（GET /user）确认 token 真能用，避免空 token 蒙混成就绪。
    - local 模式（没配 gitea）：``local_data_path`` 必须可用——已是目录，或尚不存在但父
      目录存在且可写（首次写时 lazily 建 skills/solutions）。存在却是普通文件 = 配错 → 503。

    部署验收门用这个而非 /api/health：让"起来但后端不可用"的 bh 在部署阶段红灯，
    而不是靠 /api/health 永远 200 蒙混过关。
    """
    mode = settings.runtime_mode()
    if mode == "local":
        local_path = Path(settings.local_data_path)
        if local_path.exists():
            # 存在须是目录且可写——只读挂载会过门却在 lazily 建 skills/solutions 时写失败。
            local_ok = local_path.is_dir() and os.access(local_path, os.W_OK)
        else:
            parent = local_path.parent
            local_ok = parent.is_dir() and os.access(parent, os.W_OK)  # 可 lazily 创建
        if not local_ok:
            response.status_code = 503
        return {
            "status": "ok" if local_ok else "error",
            "mode": "local",
            "local_data_path": str(local_path),
            "local_configured": local_ok,
        }

    client = get_gitea_client()
    gitea_reachable = False
    token_valid = False
    if client is not None:
        try:
            gitea_reachable = await client.ping()
        except Exception:
            gitea_reachable = False
        # 可达后再验 admin token：token 是匿名/预装路径的兜底凭证，空/失效 = 后端不可用。
        # 且必须是 admin——这把 token 后面要做 POST /admin/users 等管理操作，普通用户
        # token 能登录但建用户会失败，不能让它蒙混成就绪。
        if gitea_reachable and settings.gitea_admin_token:
            try:
                admin_user = await client.get_authenticated_user(
                    token=settings.gitea_admin_token
                )
                token_valid = admin_user.is_admin
            except Exception:
                token_valid = False
    # broker 模式（自管）要求 admin token 真可用；委托 BO 模式（配了 bo_internal_*）
    # 供给走 BO、本就不配本地 admin token，可达即就绪，不强制 token_valid。
    # OAuth 开启时登录会触发供给，加密钥缺失会让供给静默跳过、用户拿不到凭证——
    # 纳入就绪判定；auth 关闭则无供给，无需此钥。
    enc_ready = (not settings.auth_enabled()) or _pat_encryption_ready()
    if settings.delegate_pat_to_bo():
        # 委托模式：本就不配本地 admin token，但供给依赖 BO 真能返回 PAT——探一把 BO
        # 可达性，BO 挂/URL 配错时别误报就绪（否则过门后首登仍 503）。
        bo_reachable = await _bo_link_healthy()
        ready_ok = client is not None and gitea_reachable and bo_reachable and enc_ready
    else:
        bo_reachable = None
        ready_ok = client is not None and gitea_reachable and token_valid and enc_ready
    if not ready_ok:
        response.status_code = 503
    return {
        "status": "ok" if ready_ok else "error",
        "mode": "gitea",
        "gitea_configured": client is not None,
        "gitea_reachable": gitea_reachable,
        "admin_token_valid": token_valid,
        "delegated": settings.delegate_pat_to_bo(),
        "bo_reachable": bo_reachable,
        "pat_encryption_ready": enc_ready,
    }


# 静态前端必须最后挂
_web_dist = Path(settings.web_dist_dir) if settings.web_dist_dir else Path(__file__).parent.parent / "web" / "dist"


class _SPAStaticFiles(StaticFiles):
    async def get_response(self, path: str, scope):
        # 已注册的 API 在挂载之前匹配。剩余的 API 路径统一返回 JSON 404。
        if path == "api" or path.startswith("api/"):
            raise StarletteHTTPException(status_code=404)
        if path.lower().endswith(".map") or (
            not _enable_api_docs and path in _API_DOC_PATHS
        ):
            raise StarletteHTTPException(status_code=404)

        try:
            resp = await super().get_response(path, scope)
        except StarletteHTTPException as ex:
            if ex.status_code != 404:
                raise
            resp = await super().get_response("index.html", scope)
        # index.html（SPA 壳）绝不缓存：带 ETag/Last-Modified 的 HTML 一旦被浏览器缓存，
        # 既让用户拿不到新构建，也会在 /api 误命中时毒化接口调用（JS fetch 直接复用磁盘
        # 缓存、连 ignoreCache 刷新都绕不过）。哈希命名的 JS/CSS（非 text/html）仍可长缓存。
        if resp.headers.get("content-type", "").startswith("text/html"):
            resp.headers["Cache-Control"] = "no-cache, must-revalidate"
            resp.headers["Pragma"] = "no-cache"
        return resp


if _web_dist.is_dir():
    logger.info("前端静态目录：%s", _web_dist)
    app.mount("/", _SPAStaticFiles(directory=str(_web_dist), html=True), name="frontend")


def cli():
    parser = argparse.ArgumentParser(description="Blade Hub Service")
    parser.add_argument("--port", type=int, help="Server port")
    parser.add_argument("--host", type=str, help="Server host")
    parser.add_argument(
        "--log-level",
        default="info",
        choices=["debug", "info", "warning", "error"],
        help="Log level (default: info)",
    )
    args = parser.parse_args()

    logging.getLogger().setLevel(getattr(logging, args.log_level.upper()))

    if args.port:
        settings.port = args.port
    if args.host:
        settings.host = args.host

    logger.info(
        "Config: host=%s port=%d gitea=%s",
        settings.host,
        settings.port,
        optional_service_url("gitea") or "<unset>",
    )
    uvicorn.run(app, host=settings.host, port=settings.port)


if __name__ == "__main__":
    cli()
