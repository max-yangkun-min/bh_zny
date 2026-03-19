import argparse
import logging
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from .config import settings
from .registry import registry
from .routers.skills import router as skills_router
from .search.engine import search_engine
from .watcher import SkillWatcher

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
logger = logging.getLogger(__name__)

# MCP is an optional dependency — gracefully degrade if not installed
try:
    from .mcp import McpRegistry
    from .routers.mcp_status import router as mcp_status_router
    from .routers.mcp_status import set_mcp_registry

    mcp_registry = McpRegistry(registry)
    _mcp_available = True
except ImportError:
    mcp_registry = None
    _mcp_available = False
    logger.info("MCP dependencies not installed — MCP registry features disabled")


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup
    search_engine.init_embedding()

    if _mcp_available and mcp_registry is not None:
        registry.set_mcp_registry(mcp_registry)
        set_mcp_registry(mcp_registry)
        await mcp_registry.startup()

    registry.on_change(lambda event: search_engine.update(event, registry.skills))
    registry.scan_all()

    watcher = SkillWatcher()
    watcher.start()

    yield

    # Shutdown
    watcher.stop()
    if _mcp_available and mcp_registry is not None:
        await mcp_registry.shutdown()
        registry.set_mcp_registry(None)
        set_mcp_registry(None)


app = FastAPI(title="Skill Registry", lifespan=lifespan)

# #65: CORS origins from config
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(skills_router)
if _mcp_available:
    app.include_router(mcp_status_router)


# #64: Enhanced health check
@app.get("/health")
async def health():
    return {
        "status": "ok",
        "skill_count": len(registry.skills),
        "embedding_ready": search_engine.embedding_ready,
        "embedding_provider": settings.embedding_provider,
        "mcp_available": _mcp_available,
    }


# MCP ASGI mount + frontend static files — order matters
_web_dist = Path(__file__).parent.parent / "web" / "dist"
if _mcp_available and mcp_registry is not None:
    app.mount("/tools", mcp_registry.router, name="mcp")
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

    uvicorn.run(app, host=settings.host, port=settings.port)


if __name__ == "__main__":
    cli()
