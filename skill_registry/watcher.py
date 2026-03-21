import logging
import threading
import time
from pathlib import Path

from watchdog.events import FileSystemEvent, FileSystemEventHandler
from watchdog.observers import Observer
from watchdog.observers.polling import PollingObserver

from .config import settings
from .registry import registry

logger = logging.getLogger(__name__)

IGNORE_DIRS = {".git", "__pycache__", "node_modules", ".venv", ".tox"}
SKILL_FILENAME = "SKILL.md"
COMMAND_FILENAME = "COMMAND.md"
ENTRY_FILENAMES = {SKILL_FILENAME, COMMAND_FILENAME}
METADATA_FILENAME = "metadata.json"
VERSIONS_DIR = "versions"
MAX_READ_RETRIES = 3
RETRY_DELAYS = [0.1, 0.2, 0.5]


def _should_ignore(path: Path) -> bool:
    for part in path.parts:
        if part in IGNORE_DIRS:
            return True
    return False


# #40: Expanded retry — catch FileNotFoundError and OSError too
def _read_with_retry(path: Path) -> str | None:
    for i in range(MAX_READ_RETRIES):
        try:
            return path.read_text(encoding="utf-8")
        except (PermissionError, FileNotFoundError, OSError) as e:
            if i < MAX_READ_RETRIES - 1:
                time.sleep(RETRY_DELAYS[i])
            else:
                logger.error("Failed to read %s after retries: %s", path, e)
                return None
    return None


def _find_skill_root(path: Path) -> Path | None:
    """Walk up from path to find the skill root directory."""
    current = path
    while current.parent != current:
        if current.parent.name in ("skills", "commands"):
            return current
        current = current.parent
    return None


class SkillEventHandler(FileSystemEventHandler):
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

    # #39: Clean up fired timers
    def _run_and_cleanup(self, key: str, callback, args: tuple) -> None:
        with self._lock:
            self._debounce_timers.pop(key, None)
        try:
            callback(*args)
        except Exception:
            logger.exception("Error in debounced callback for %s", key)

    def _handle_skill_change(self, skill_dir: Path) -> None:
        """Reload a skill from its root directory."""
        org_name = registry.org_for_path(skill_dir)
        if not org_name:
            return
        skill_id = f"{org_name}/{skill_dir.name}"
        registry.reload_skill(skill_id)

    def _handle_dir_deleted(self, skill_dir: Path) -> None:
        """Handle deletion of an entire skill directory."""
        if skill_dir.exists():
            return  # Not actually deleted, possibly a transient event
        registry.remove(skill_dir)

    def _handle_tools_change(self, skill_dir: Path) -> None:
        org_name = registry.org_for_path(skill_dir)
        if not org_name or registry.mcp_registry is None:
            return
        skill_id = f"{org_name}/{skill_dir.name}"
        registry.mcp_registry.mark_dirty(skill_id)

    def _handle_legacy_change(self, path: Path) -> None:
        """Handle entry file changes at skill root (legacy or fallback)."""
        skill_dir = path.parent
        for filename in ENTRY_FILENAMES:
            entry_file = skill_dir / filename
            if entry_file.exists():
                _read_with_retry(entry_file)
                registry.add_or_update(skill_dir)
                return
        registry.remove(skill_dir)

    # #41: Also watch for version directory additions/removals
    def on_any_event(self, event: FileSystemEvent) -> None:
        path = Path(event.src_path)
        if _should_ignore(path):
            return

        # metadata.json changed -> reload skill
        if path.name == METADATA_FILENAME:
            skill_dir = path.parent
            if skill_dir.parent.name in ("skills", "commands"):
                logger.debug("Metadata event: %s %s", event.event_type, path)
                self._debounce(str(skill_dir), self._handle_skill_change, skill_dir)
            return

        # Entry file changed
        if path.name in ENTRY_FILENAMES:
            # Check if it's inside a versions/ directory
            if VERSIONS_DIR in path.parts:
                skill_dir = _find_skill_root(path)
                if skill_dir:
                    logger.debug("Versioned entry file event: %s %s", event.event_type, path)
                    self._debounce(str(skill_dir), self._handle_skill_change, skill_dir)
            else:
                logger.debug("Legacy entry file event: %s %s", event.event_type, path)
                self._debounce(str(path.parent), self._handle_legacy_change, path)
            return

        # #41: Directory created/deleted inside versions/ → reload skill
        if event.event_type in ("created", "deleted", "moved") and VERSIONS_DIR in path.parts:
            skill_dir = _find_skill_root(path)
            if skill_dir:
                logger.debug("Version dir event: %s %s", event.event_type, path)
                self._debounce(str(skill_dir), self._handle_skill_change, skill_dir)
            return

        if path.suffix == ".py" and VERSIONS_DIR in path.parts:
            skill_dir = _find_skill_root(path)
            if skill_dir:
                logger.debug("Versioned python event: %s %s", event.event_type, path)
                self._debounce(f"mcp:{skill_dir}", self._handle_tools_change, skill_dir)
            return

        # Legacy tools.py at skill root
        if path.name == "tools.py" and path.parent.parent.name in ("skills", "commands"):
            skill_dir = path.parent
            logger.debug("Legacy tools.py event: %s %s", event.event_type, path)
            self._debounce(f"mcp:{skill_dir}", self._handle_tools_change, skill_dir)
            return

        # Skill directory itself deleted → remove from registry
        # (FSEvents on macOS may not reliably set is_directory, so check path hierarchy)
        if event.event_type == "deleted" and path.parent.name in ("skills", "commands"):
            logger.debug("Skill dir deleted: %s %s", event.event_type, path)
            self._debounce(str(path), self._handle_dir_deleted, path)


class SkillWatcher:
    def __init__(self) -> None:
        ObserverClass = PollingObserver if settings.use_polling else Observer
        self._observer = ObserverClass()
        self._handler = SkillEventHandler()

    def start(self) -> None:
        for base_path in settings.resolved_org_roots():
            if base_path.exists():
                self._observer.schedule(
                    self._handler, str(base_path), recursive=True
                )
                logger.info("Watching: %s", base_path)
        self._observer.daemon = True
        self._observer.start()

    def stop(self) -> None:
        self._observer.stop()
        self._observer.join(timeout=5)
