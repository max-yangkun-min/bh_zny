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
from .gitea.runtime import close_gitea_client, get_gitea_client
from .routers.internal import router as internal_router
from .routers.me import router as me_router
from .routers.orgs import router as orgs_router
from .routers.skills import router as skills_router
from .solutions.routers.solutions import router as solutions_router

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)-7s] %(name)s - %(message)s")
for _lib in ("httpcore", "httpx"):
    logging.getLogger(_lib).setLevel(logging.WARNING)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Starting skill registry...")
    configure_user_db(settings.auth_db_path)
    # 触发 GiteaClient 初始化日志（不强制——base_url 缺省时返回 None）
    get_gitea_client()
    # 启动期 bootstrap——preset org / seed repo / topics。Gitea 不可达时不抛，
    # 由 bootstrap 内部 log warning 后继续。
    try:
        await run_bootstrap()
    except Exception:
        logger.exception("bootstrap 抛出未捕获异常——继续启动")
    logger.info("Startup complete: auth_enabled=%s", settings.auth_enabled())

    yield

    await close_auth_runtime()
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
app.include_router(skills_router, prefix="/api")
app.include_router(me_router, prefix="/api")
app.include_router(orgs_router, prefix="/api")
app.include_router(internal_router, prefix="/api")
app.include_router(solutions_router, prefix="/api")


@app.get("/api/health")
async def health():
    client = get_gitea_client()
    gitea_reachable = False
    if client is not None:
        try:
            gitea_reachable = await client.ping()
        except Exception:
            gitea_reachable = False
    return {
        "status": "ok",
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
