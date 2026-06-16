import argparse
import logging
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from .auth import build_auth_router, close_auth_runtime
from .auth.db import configure_user_db
from .bootstrap import run_bootstrap
from .config import settings
from .database import configure_database, init_db
from .gitea.runtime import close_gitea_client, get_gitea_client
from .local.routers.skills import router as local_skills_router
from .local.routers.solutions import router as local_solutions_router
from .routers.internal import router as internal_router
from .routers.me import router as me_router
from .routers.orgs import router as orgs_router
from .routers.resources import router as resources_router
from .routers.skills import router as gitea_skills_router
from .solutions.routers.solutions import router as gitea_solutions_router

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)-7s] %(name)s - %(message)s")
for _lib in ("httpcore", "httpx"):
    logging.getLogger(_lib).setLevel(logging.WARNING)
logger = logging.getLogger(__name__)


def _app_version() -> str | None:
    """当前应用版本（仅审计用，盖进 schema_meta.app_version）。"""
    from importlib.metadata import PackageNotFoundError, version

    try:
        return version("skill-registry")
    except PackageNotFoundError:
        return None


@asynccontextmanager
async def lifespan(app: FastAPI):
    mode = settings.runtime_mode()
    logger.info("Starting skill registry (mode=%s)...", mode)
    # 降级保护必须在任何 schema 写入【之前】:若数据代号比本程序新（如用旧镜像启动
    # 了 V3 数据），先抛错拒启动，绝不让老程序碰新库 schema（Codex P2）。
    from .migration.generation import precheck_downgrade, run_startup_generation

    precheck_downgrade(settings.auth_db_path)
    configure_user_db(settings.auth_db_path)
    # Resource 表（datasource / tool / kb / agent...）跑在独立的 sqlite 文件，
    # 启动时确保 schema 存在；后期接 alembic 时改成只跑 migrations。
    configure_database(settings.resources_db_path)
    await init_db()
    # 数据架构代(generation)：盖初始代号 + 跑迁移链。教训——V1 没盖戳导致 V2 瞎眼，
    # 从这版起每代都有据可查，V2→V3 自动升级。详见
    # docs/legacy-data-migration-and-generation.md。
    gen = run_startup_generation(
        settings.auth_db_path,
        legacy_present=False,  # 迁移走页面拖拽上传，启动期无固定 legacy 源
        app_version=_app_version(),
    )
    logger.info("数据架构代: V%d", gen)
    if mode == "gitea":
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
    logger.info("Startup complete: mode=%s auth_enabled=%s", mode, settings.auth_enabled())

    yield

    await close_auth_runtime()
    if mode == "gitea":
        await close_gitea_client()
    logger.info("Skill registry shut down")


app = FastAPI(title="Skill Registry", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(build_auth_router())
# 按 runtime mode 挂载 skills/solutions 路由：Gitea 配了走 Gitea 版（需鉴权 + 业务全集），
# 否则走 local 版（无鉴权、无版本、文件系统直读）。运行时不切换——重启换模式。
if settings.runtime_mode() == "gitea":
    app.include_router(gitea_skills_router, prefix="/api")
    app.include_router(gitea_solutions_router, prefix="/api")
    app.include_router(me_router, prefix="/api")
    app.include_router(orgs_router, prefix="/api")
    app.include_router(internal_router, prefix="/api")
    # 旧版(V1)数据迁移——gitea 模式下常驻（走拖拽上传备份包，不再依赖 LEGACY_DATA_PATH）。
    from .routers.migration import router as migration_router

    app.include_router(migration_router, prefix="/api")
else:
    app.include_router(local_skills_router, prefix="/api")
    app.include_router(local_solutions_router, prefix="/api")

# Resource 路由在两种 mode 下都暴露——存储独立、不依赖 Gitea。
app.include_router(resources_router, prefix="/api")


@app.get("/api/runtime")
async def runtime_info():
    """前端启动时拿来判断 UI 该露哪些入口。"""
    return {
        "mode": settings.runtime_mode(),
        "auth_enabled": settings.auth_enabled(),
        # gitea 模式下迁移入口常驻（拖拽上传备份包即可，无需配 LEGACY_DATA_PATH）。
        "legacy_migration_enabled": settings.runtime_mode() == "gitea",
    }


@app.get("/api/health")
async def health():
    if settings.runtime_mode() == "local":
        return {"status": "ok", "mode": "local"}
    client = get_gitea_client()
    gitea_reachable = False
    if client is not None:
        try:
            gitea_reachable = await client.ping()
        except Exception:
            gitea_reachable = False
    return {
        "status": "ok",
        "mode": "gitea",
        "gitea_configured": client is not None,
        "gitea_reachable": gitea_reachable,
    }


# 静态前端必须最后挂
_web_dist = Path(__file__).parent.parent / "web" / "dist"


class _SPAStaticFiles(StaticFiles):
    async def get_response(self, path: str, scope):
        try:
            return await super().get_response(path, scope)
        except StarletteHTTPException as ex:
            if ex.status_code == 404:
                return await super().get_response("index.html", scope)
            raise


if _web_dist.is_dir():
    app.mount("/", _SPAStaticFiles(directory=str(_web_dist), html=True), name="frontend")


def cli():
    parser = argparse.ArgumentParser(description="Skill Registry Service")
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

    logger.info("Config: host=%s port=%d gitea=%s", settings.host, settings.port, settings.gitea_base_url or "<unset>")
    uvicorn.run(app, host=settings.host, port=settings.port)


if __name__ == "__main__":
    cli()
