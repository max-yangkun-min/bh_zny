import argparse
import logging
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
from sqlmodel import func, select

from . import database
from .auth import build_auth_router, close_auth_runtime
from .auth.db import configure_user_db
from .config import settings
from .database import init_db
from .health_checker import HealthChecker
from .registry import registry
from .resource_models import DiscoveredTool, Resource
from .resource_service import validate_skill_bindings
from .routers.me import router as me_router
from .routers.orgs import router as orgs_router
from .routers.resources import router as resources_router
from .routers.skills import router as skills_router
from .search.document import discovered_tool_to_document
from .search.engine import search_engine
from .solutions.registry import solution_registry
from .solutions.routers.solutions import router as solutions_router
from .solutions.watcher import SolutionWatcher
from .watcher import SkillWatcher

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)-7s] %(name)s - %(message)s")
# Suppress noisy third-party debug logs
for _lib in ("jieba", "watchdog", "httpcore", "httpx", "openai"):
    logging.getLogger(_lib).setLevel(logging.WARNING)
logger = logging.getLogger(__name__)


async def _load_tool_search_documents(session) -> list:
    """Load tool search docs from the unified resources table."""
    tool_resources = (await session.exec(
        select(Resource).where(Resource.type == "tool").order_by(Resource.id)
    )).all()
    docs = []
    for resource in tool_resources:
        if resource.id is None:
            continue
        tools = (await session.exec(
            select(DiscoveredTool)
            .where(DiscoveredTool.resource_id == resource.id)
            .order_by(DiscoveredTool.tool_key)
        )).all()
        docs.extend(discovered_tool_to_document(t, resource) for t in tools)
    return docs


async def _revalidate_skill_bindings():
    """Re-validate official skill bindings after runtime skill changes."""
    try:
        async with database.async_session_factory() as session:
            count = await validate_skill_bindings(session)
            if count:
                logger.warning("%d resource(s) marked unavailable after skill change", count)
    except Exception:
        logger.exception("Error revalidating skill bindings")


async def _init_embedding_background():
    """Initialize embedding model and rebuild indexes in background thread."""
    import asyncio
    loop = asyncio.get_running_loop()
    try:
        # Run the blocking embedding init in a thread pool
        await loop.run_in_executor(None, search_engine.init_embedding)
        if search_engine.embedding_ready:
            # Acquire the update lock to avoid racing with concurrent index mutations
            def _locked_rebuild():
                with search_engine._update_lock:
                    search_engine.rebuild()
            await loop.run_in_executor(None, _locked_rebuild)
            logger.info("Background embedding initialization complete")
    except Exception:
        logger.warning("Background embedding initialization failed, BM25 only", exc_info=True)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup
    logger.info("Starting skill registry...")
    configure_user_db(settings.auth_db_path)
    await init_db()

    # Remote embedding (openai) init is fast — do it before scan so rebuild includes embeddings.
    # Local embedding (model loading) is slow — defer to background after startup.
    if settings.embedding_provider != "local":
        search_engine.init_embedding()

    import asyncio
    _loop = asyncio.get_running_loop()

    def _on_registry_change(event):
        search_engine.update(event, registry.skills)
        # Re-validate skill bindings when skills are added/removed.
        # This callback may run from the watchdog thread, so use
        # call_soon_threadsafe to schedule the coroutine on the main loop.
        _loop.call_soon_threadsafe(
            _loop.create_task, _revalidate_skill_bindings()
        )

    registry.on_change(_on_registry_change)
    registry.scan_all()
    # Solution registry runs independently of the skill search engine for now —
    # MVP doesn't index solutions in BM25/embedding. Errors in the initial
    # scan (e.g. duplicate org names across SOLUTION_PATHS, or a path that
    # doesn't end in /solutions) are fatal: continuing would silently expose
    # an empty registry instead of surfacing the misconfiguration.
    solution_registry.scan_all()
    async with database.async_session_factory() as session:
        search_engine.update_tools(await _load_tool_search_documents(session))

    # Validate official skill bindings for all resources
    async with database.async_session_factory() as session:
        unavailable_count = await validate_skill_bindings(session)
        if unavailable_count:
            logger.warning("%d resource(s) marked unavailable due to missing official skills", unavailable_count)

    watcher = SkillWatcher()
    watcher.start()
    solution_watcher = SolutionWatcher()
    try:
        solution_watcher.start()
    except Exception:
        logger.exception("Failed to start solution watcher (continuing)")
    health_checker = HealthChecker()
    app.state.health_checker = health_checker
    health_checker.start()

    if settings.embedding_provider == "local":
        logger.info(
            "Startup complete: %d skills loaded, auth_enabled=%s (BM25 ready, local embedding loading in background...)",
            len(registry.skills),
            settings.auth_enabled(),
        )
        _loop.create_task(_init_embedding_background())
    else:
        logger.info(
            "Startup complete: %d skills loaded, auth_enabled=%s",
            len(registry.skills),
            settings.auth_enabled(),
        )

    yield

    # Shutdown
    await close_auth_runtime()
    await health_checker.stop()
    watcher.stop()
    try:
        solution_watcher.stop()
    except Exception:
        logger.exception("Error stopping solution watcher")
    logger.info("Skill registry shut down")


app = FastAPI(title="Skill Registry", lifespan=lifespan)

# CORS origins from config
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(build_auth_router())
app.include_router(skills_router, prefix="/api")
app.include_router(resources_router, prefix="/api")
app.include_router(me_router, prefix="/api")
app.include_router(orgs_router, prefix="/api")
app.include_router(solutions_router, prefix="/api")


# Health check
@app.get("/api/health")
async def health():
    async with database.async_session_factory() as session:
        # Count resources by type
        rows = (await session.exec(
            select(Resource.type, func.count()).group_by(Resource.type)
        )).all()
        counts = {row[0]: row[1] for row in rows}

    return {
        "status": "ok",
        "skill_count": len(registry.skills),
        "solution_count": len(solution_registry.solutions),
        "resource_counts": counts,
        "total_resources": sum(counts.values()),
        "embedding_ready": search_engine.embedding_ready,
        "embedding_provider": settings.embedding_provider,
    }


# Serve frontend static files (production build) — must be last
_web_dist = Path(__file__).parent.parent / "web" / "dist"


class _SPAStaticFiles(StaticFiles):
    """StaticFiles with SPA fallback: serves index.html for unmatched routes."""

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
    parser.add_argument("--paths", nargs="+", help="Skill directory paths")
    parser.add_argument("--solution-paths", nargs="+", help="Solution directory paths")
    parser.add_argument("--port", type=int, help="Server port")
    parser.add_argument("--host", type=str, help="Server host")
    parser.add_argument("--embedding", choices=["none", "local", "openai"], help="Embedding provider")
    parser.add_argument("--polling", action="store_true", help="Use polling observer for file watching")
    parser.add_argument("--log-level", default="info", choices=["debug", "info", "warning", "error"],
                        help="Log level (default: info)")
    args = parser.parse_args()

    logging.getLogger().setLevel(getattr(logging, args.log_level.upper()))

    if args.paths:
        settings.skill_paths = args.paths
    if args.solution_paths:
        settings.solution_paths = args.solution_paths
    if args.port:
        settings.port = args.port
    if args.host:
        settings.host = args.host
    if args.embedding:
        settings.embedding_provider = args.embedding
    if args.polling:
        settings.use_polling = True

    logger.info("Config: paths=%s embedding=%s host=%s port=%d",
                settings.skill_paths, settings.embedding_provider, settings.host, settings.port)

    uvicorn.run(app, host=settings.host, port=settings.port)


if __name__ == "__main__":
    cli()
