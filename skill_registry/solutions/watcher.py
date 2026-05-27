"""SolutionWatcher — incremental reload on solution.yaml changes.

Layout watched: <solutions_root>/<solution_id>/solution.yaml. No versions/
nesting; the marker file lives directly inside the solution directory.
"""

from __future__ import annotations

import logging
import threading
from pathlib import Path

from watchdog.events import FileSystemEvent, FileSystemEventHandler
from watchdog.observers import Observer
from watchdog.observers.polling import PollingObserver

from ..config import settings
from .registry import solution_registry

logger = logging.getLogger(__name__)

IGNORE_DIRS = {".git", "__pycache__", "node_modules", ".venv", ".tox"}
SOLUTION_FILENAME = "solution.yaml"


def _should_ignore(path: Path) -> bool:
    for part in path.parts:
        if part in IGNORE_DIRS:
            return True
    return False


def _find_solution_root(path: Path) -> Path | None:
    """Walk up until the parent directory's name is 'solutions'."""
    current = path
    while current.parent != current:
        if current.parent.name == "solutions":
            return current
        current = current.parent
    return None


_WATCHED_EVENTS = {"created", "modified", "deleted", "moved"}


class SolutionEventHandler(FileSystemEventHandler):
    def __init__(self) -> None:
        super().__init__()
        self._debounce_timers: dict[str, threading.Timer] = {}
        self._lock = threading.Lock()

    def _debounce(self, key: str, callback, *args) -> None:
        with self._lock:
            old = self._debounce_timers.get(key)
            if old is not None:
                old.cancel()
            timer = threading.Timer(
                settings.debounce_ms / 1000.0, self._run_and_cleanup, args=(key, callback, args)
            )
            self._debounce_timers[key] = timer
            timer.start()

    def _run_and_cleanup(self, key: str, callback, args: tuple) -> None:
        with self._lock:
            self._debounce_timers.pop(key, None)
        try:
            callback(*args)
        except Exception:
            logger.exception("Error in debounced solution callback for %s", key)

    def _handle_change(self, solution_dir: Path) -> None:
        # No reload cooldown — the debounce timer above (settings.debounce_ms,
        # default 500 ms) already coalesces multi-file save storms. A second
        # cooldown layer was previously dropping legitimate events that
        # happened to land within 2 seconds of a prior reload (e.g. saving
        # solution.yaml + role.yaml in quick succession), leaving the registry
        # serving stale data until an unrelated later edit.
        org_name = solution_registry.org_for_path(solution_dir)
        if not org_name:
            return
        solution_id = f"{org_name}/{solution_dir.name}"
        solution_registry.reload_solution(solution_id)

    def _handle_dir_deleted(self, solution_dir: Path) -> None:
        if solution_dir.exists():
            return
        solution_registry.remove(solution_dir)

    def on_any_event(self, event: FileSystemEvent) -> None:
        if event.event_type not in _WATCHED_EVENTS:
            return
        path = Path(event.src_path)
        if _should_ignore(path):
            return

        # solution.yaml changes (any depth in case of role/skill assets):
        # find the solution root and reload.
        if path.name == SOLUTION_FILENAME:
            solution_dir = path.parent
            if solution_dir.parent.name == "solutions":
                self._debounce(str(solution_dir), self._handle_change, solution_dir)
            return

        # Anything else inside a solution tree (role.yaml, AGENTS.md.j2,
        # init/run.sh, builtin skill files): debounce a reload on the
        # owning solution.
        if event.event_type in ("created", "modified", "deleted", "moved"):
            solution_dir = _find_solution_root(path)
            if solution_dir is not None:
                self._debounce(str(solution_dir), self._handle_change, solution_dir)
                return

        # Solution directory itself deleted.
        if event.event_type == "deleted" and path.parent.name == "solutions":
            self._debounce(str(path), self._handle_dir_deleted, path)


class SolutionWatcher:
    def __init__(self) -> None:
        ObserverClass = PollingObserver if settings.use_polling else Observer
        self._observer = ObserverClass()
        self._handler = SolutionEventHandler()

    def start(self) -> None:
        for base_path in settings.resolved_solution_paths():
            if not base_path.exists():
                logger.warning("Solution path does not exist, not watching: %s", base_path)
                continue
            self._observer.schedule(self._handler, str(base_path), recursive=True)
            logger.info("Watching solutions: %s", base_path)
        self._observer.daemon = True
        self._observer.start()

    def stop(self) -> None:
        self._observer.stop()
        self._observer.join(timeout=5)
        logger.info("Solution watcher stopped")
