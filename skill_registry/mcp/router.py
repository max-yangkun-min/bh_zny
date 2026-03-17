from __future__ import annotations

import asyncio
import logging
import re
import threading
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote, unquote

from fastapi import HTTPException
from starlette.responses import JSONResponse

from ..registry import SkillRegistry
from .call_log import CallLog
from .handler import create_mcp_handler
from .tool_loader import find_tools_py, invalidate_scan_cache, load_langchain_tools, scan_tool_names

logger = logging.getLogger(__name__)

_PATH_RE = re.compile(r"^/tools/([^/]+)/([^/]+)/mcp(/.*)?$")
_SAFE_NAME_RE = re.compile(r"^[\w][\w ._:-]*$", re.UNICODE)


def _validate_path_component(value: str, param_name: str) -> str:
    if not value or ".." in value or "/" in value or "\\" in value:
        raise HTTPException(status_code=400, detail=f"Invalid {param_name}: {value!r}")
    if not _SAFE_NAME_RE.match(value):
        raise HTTPException(status_code=400, detail=f"Invalid {param_name}: {value!r}")
    return value


@dataclass(slots=True)
class HandlerEntry:
    manager: Any
    context: Any
    tool_names: list[str]
    in_flight: int = 0


@dataclass(slots=True)
class EndpointInfo:
    skill_id: str
    url: str
    status: str
    tool_count: int
    tool_names: list[str]
    error: str | None = None


class McpRouter:
    """ASGI app dispatching /tools/{org}/{skill_name}/mcp to per-skill handlers."""

    def __init__(self, skill_registry: SkillRegistry, call_log: CallLog) -> None:
        self._skill_registry = skill_registry
        self._call_log = call_log
        self._handlers: dict[str, HandlerEntry] = {}
        self._dirty: set[str] = set()
        self._errors: dict[str, str] = {}
        self._loop: asyncio.AbstractEventLoop | None = None
        self._state_lock = threading.Lock()
        self._reload_locks: dict[str, asyncio.Lock] = {}
        self._retire_tasks: set[asyncio.Task[None]] = set()

    async def startup(self) -> None:
        self._loop = asyncio.get_running_loop()

    async def shutdown(self) -> None:
        with self._state_lock:
            entries = list(self._handlers.values())
            self._handlers.clear()
            self._dirty.clear()
            self._errors.clear()

        for task in list(self._retire_tasks):
            await asyncio.gather(task, return_exceptions=True)

        for entry in entries:
            await self._retire_entry(entry)

    def mark_dirty(self, skill_id: str) -> None:
        # Invalidate AST scan cache so tool names are re-scanned
        skill = self._skill_registry.get(skill_id)
        if skill:
            skill_dir = self._skill_registry.skill_dir_for_id(skill_id)
            if skill_dir:
                tools_py = find_tools_py(skill_dir, skill.version)
                if tools_py:
                    invalidate_scan_cache(tools_py)
        with self._state_lock:
            self._dirty.add(skill_id)
            self._errors.pop(skill_id, None)

    def remove_handler(self, skill_id: str) -> None:
        with self._state_lock:
            entry = self._handlers.pop(skill_id, None)
            self._dirty.discard(skill_id)
            self._errors.pop(skill_id, None)

        if entry is not None and self._loop is not None and self._loop.is_running():
            asyncio.run_coroutine_threadsafe(self._retire_entry(entry), self._loop)

    def get_endpoints(self) -> list[EndpointInfo]:
        endpoints: list[EndpointInfo] = []
        skills = sorted(self._skill_registry.all_skills(), key=lambda item: item.id)

        with self._state_lock:
            handlers_snapshot = dict(self._handlers)
            dirty_snapshot = set(self._dirty)
            errors_snapshot = dict(self._errors)

        for skill in skills:
            skill_dir = self._skill_registry.skill_dir_for_id(skill.id)
            if skill_dir is None:
                continue
            tools_py = find_tools_py(skill_dir, skill.version)
            if tools_py is None:
                continue

            handler = handlers_snapshot.get(skill.id)
            if skill.id in errors_snapshot:
                status = "error"
            elif skill.id in dirty_snapshot:
                status = "dirty"
            elif handler is not None:
                status = "loaded"
            else:
                status = "not_loaded"

            tool_names = list(handler.tool_names) if handler is not None else scan_tool_names(tools_py)
            endpoints.append(
                EndpointInfo(
                    skill_id=skill.id,
                    url=(
                        f"/tools/{quote(skill.id.split('/', 1)[0], safe='')}/"
                        f"{quote(skill.id.split('/', 1)[1], safe='')}/mcp"
                    ),
                    status=status,
                    tool_count=len(tool_names),
                    tool_names=tool_names,
                    error=errors_snapshot.get(skill.id),
                )
            )

        return endpoints

    def _schedule_retire(self, entry: HandlerEntry) -> None:
        task = asyncio.create_task(self._retire_entry(entry))
        self._retire_tasks.add(task)

        def _cleanup(done_task: asyncio.Task[None]) -> None:
            self._retire_tasks.discard(done_task)
            try:
                done_task.result()
            except Exception:
                logger.exception("Failed to retire MCP handler")

        task.add_done_callback(_cleanup)

    async def _retire_entry(self, entry: HandlerEntry) -> None:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            with self._state_lock:
                if entry.in_flight <= 0:
                    break
            await asyncio.sleep(0.05)

        try:
            await entry.context.__aexit__(None, None, None)
        except Exception:
            logger.exception("Error while closing MCP handler context")

    def _get_full_path(self, scope: dict[str, Any]) -> str:
        root_path = scope.get("root_path", "") or ""
        path = scope.get("path", "") or ""
        # If path already includes the mount prefix (/tools/), use it directly
        if path.startswith("/tools/"):
            return path
        full_path = f"{root_path}{path}"
        if full_path.startswith("/tools/"):
            return full_path
        return f"/tools{path}" if path.startswith("/") else f"/tools/{path}"

    async def _load_handler(self, skill_id: str) -> HandlerEntry | None:
        skill = self._skill_registry.get(skill_id)
        if skill is None:
            self.remove_handler(skill_id)
            return None

        skill_dir = self._skill_registry.skill_dir_for_id(skill_id)
        if skill_dir is None:
            self.remove_handler(skill_id)
            return None

        tools_py = find_tools_py(skill_dir, skill.version)
        if tools_py is None:
            self.remove_handler(skill_id)
            return None

        lc_tools = load_langchain_tools(tools_py, skill_id)
        if not lc_tools:
            self.remove_handler(skill_id)
            return None

        created_handler = create_mcp_handler(lc_tools, skill_id, self._call_log)
        context = created_handler.manager.run()
        await context.__aenter__()
        return HandlerEntry(
            manager=created_handler.manager,
            context=context,
            tool_names=created_handler.tool_names,
        )

    def _get_reload_lock(self, skill_id: str) -> asyncio.Lock:
        """Get or create a per-skill reload lock."""
        lock = self._reload_locks.get(skill_id)
        if lock is None:
            lock = asyncio.Lock()
            self._reload_locks[skill_id] = lock
        return lock

    async def _reload_handler(self, skill_id: str) -> HandlerEntry | None:
        async with self._get_reload_lock(skill_id):
            with self._state_lock:
                current = self._handlers.get(skill_id)
                is_dirty = skill_id in self._dirty
                # Snapshot: clear dirty now; if mark_dirty() is called during load,
                # it will re-add, and we won't lose it
                self._dirty.discard(skill_id)

            if current is not None and not is_dirty:
                return current

            try:
                new_entry = await self._load_handler(skill_id)
            except Exception as exc:
                logger.exception("Failed to load MCP handler for %s", skill_id)
                with self._state_lock:
                    self._errors[skill_id] = f"Load failed: {type(exc).__name__}"
                    self._dirty.add(skill_id)
                raise

            with self._state_lock:
                old_entry = self._handlers.get(skill_id)
                if new_entry is None:
                    self._handlers.pop(skill_id, None)
                else:
                    self._handlers[skill_id] = new_entry
                self._errors.pop(skill_id, None)
                # Note: dirty flag is NOT cleared here — it was cleared before load.
                # If mark_dirty() was called during load, it's already re-set.

            if old_entry is not None and old_entry is not new_entry:
                self._schedule_retire(old_entry)

            return new_entry

    async def _ensure_handler(self, skill_id: str) -> HandlerEntry | None:
        with self._state_lock:
            handler = self._handlers.get(skill_id)
            is_dirty = skill_id in self._dirty

        if handler is not None and not is_dirty:
            return handler

        return await self._reload_handler(skill_id)

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] == "lifespan":
            while True:
                message = await receive()
                if message["type"] == "lifespan.startup":
                    await send({"type": "lifespan.startup.complete"})
                elif message["type"] == "lifespan.shutdown":
                    await send({"type": "lifespan.shutdown.complete"})
                    return

        if scope["type"] != "http":
            response = JSONResponse({"detail": "Not found"}, status_code=404)
            await response(scope, receive, send)
            return

        full_path = self._get_full_path(scope)
        match = _PATH_RE.match(full_path)
        if not match:
            response = JSONResponse({"detail": "Not found"}, status_code=404)
            await response(scope, receive, send)
            return

        try:
            org = _validate_path_component(unquote(match.group(1)), "org")
            skill_name = _validate_path_component(unquote(match.group(2)), "skill_name")
        except HTTPException as exc:
            response = JSONResponse({"detail": exc.detail}, status_code=exc.status_code)
            await response(scope, receive, send)
            return
        remainder = match.group(3) or "/"
        skill_id = f"{org}/{skill_name}"

        if self._skill_registry.get(skill_id) is None:
            response = JSONResponse({"detail": f"Skill not found: {skill_id}"}, status_code=404)
            await response(scope, receive, send)
            return

        try:
            entry = await self._ensure_handler(skill_id)
        except Exception as exc:
            response = JSONResponse({"detail": f"Failed to load MCP handler: {type(exc).__name__}"}, status_code=500)
            await response(scope, receive, send)
            return

        if entry is None:
            response = JSONResponse({"detail": f"MCP endpoint not found: {skill_id}"}, status_code=404)
            await response(scope, receive, send)
            return

        inner_scope = dict(scope)
        inner_scope["path"] = remainder

        with self._state_lock:
            entry.in_flight += 1

        try:
            await entry.manager.handle_request(inner_scope, receive, send)
        finally:
            with self._state_lock:
                entry.in_flight -= 1
