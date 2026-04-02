import argparse
import logging
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from sqlmodel import select

from . import database
from .config import settings
from .database import init_db
from .health_checker import HealthChecker
from .registry import registry
from .routers.agents import router as agents_router
from .routers.data_sources import router as data_sources_router
from .routers.knowledge_bases import router as kb_router
from .routers.scenarios import router as scenarios_router
from .routers.skills import router as skills_router
from .routers.tools import router as tools_router
from .search.engine import search_engine
from .resource_models import Agent, DataSource, KnowledgeBase
from .scenario_models import Scenario
from .tool_models import ToolProvider
from .tool_registry import list_tool_search_documents
from .watcher import SkillWatcher

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)-7s] %(name)s - %(message)s")
# Suppress noisy third-party debug logs
for _lib in ("jieba", "watchdog", "httpcore", "httpx", "openai"):
    logging.getLogger(_lib).setLevel(logging.WARNING)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup
    logger.info("Starting skill registry...")
    await init_db()
    search_engine.init_embedding()

    registry.on_change(lambda event: search_engine.update(event, registry.skills))
    registry.scan_all()
    async with database.async_session_factory() as session:
        search_engine.update_tools(await list_tool_search_documents(session))

    watcher = SkillWatcher()
    watcher.start()
    health_checker = HealthChecker()
    app.state.health_checker = health_checker
    health_checker.start()

    logger.info("Startup complete: %d skills loaded", len(registry.skills))

    yield

    # Shutdown
    await health_checker.stop()
    watcher.stop()
    logger.info("Skill registry shut down")


app = FastAPI(title="Skill Registry", lifespan=lifespan)

# #65: CORS origins from config
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(skills_router)
app.include_router(tools_router)
app.include_router(data_sources_router)
app.include_router(kb_router)
app.include_router(agents_router)
app.include_router(scenarios_router)


# #64: Enhanced health check
@app.get("/health")
async def health():
    async with database.async_session_factory() as session:
        tool_provider_count = len((await session.exec(select(ToolProvider))).all())
        data_source_count = len((await session.exec(select(DataSource))).all())
        knowledge_base_count = len((await session.exec(select(KnowledgeBase))).all())
        agent_count = len((await session.exec(select(Agent))).all())
        scenario_count = len((await session.exec(select(Scenario))).all())

    return {
        "status": "ok",
        "skill_count": len(registry.skills),
        "tool_provider_count": tool_provider_count,
        "data_source_count": data_source_count,
        "knowledge_base_count": knowledge_base_count,
        "agent_count": agent_count,
        "scenario_count": scenario_count,
        "embedding_ready": search_engine.embedding_ready,
        "embedding_provider": settings.embedding_provider,
    }


# Serve frontend static files (production build) — must be last
_web_dist = Path(__file__).parent.parent / "web" / "dist"
if _web_dist.is_dir():
    app.mount("/", StaticFiles(directory=str(_web_dist), html=True), name="frontend")


def cli():
    parser = argparse.ArgumentParser(description="Skill Registry Service")
    parser.add_argument("--paths", nargs="+", help="Skill directory paths")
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
