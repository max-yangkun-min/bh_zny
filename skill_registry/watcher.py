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
MAX_READ_RETRIES = 3
RETRY_DELAYS = [0.1, 0.2, 0.5]


def _should_ignore(path: Path) -> bool:
    for part in path.parts:
        if part in IGNORE_DIRS:
            return True
    return False


def _read_with_retry(path: Path) -> str | None:
    for i in range(MAX_READ_RETRIES):
        try:
            return path.read_text(encoding="utf-8")
        except PermissionError:
            if i < MAX_READ_RETRIES - 1:
                time.sleep(RETRY_DELAYS[i])
            else:
                logger.error("Failed to read %s after retries", path)
                return None
    return None


class SkillEventHandler(FileSystemEventHandler):
    def __init__(self) -> None:
        super().__init__()
        self._debounce_timers: dict[str, threading.Timer] = {}
        self._lock = threading.Lock()

    def _debounce(self, key: str, callback, *args) -> None:
        with self._lock:
            if key in self._debounce_timers:
                self._debounce_timers[key].cancel()
            timer = threading.Timer(
                settings.debounce_ms / 1000.0, callback, args=args
            )
            self._debounce_timers[key] = timer
            timer.start()

    def _handle_change(self, path: Path) -> None:
        skill_dir = path.parent
        if (skill_dir / SKILL_FILENAME).exists():
            _read_with_retry(skill_dir / SKILL_FILENAME)
            registry.add_or_update(skill_dir)
        else:
            registry.remove(skill_dir.name)

    def on_any_event(self, event: FileSystemEvent) -> None:
        path = Path(event.src_path)
        if _should_ignore(path):
            return
        if path.name != SKILL_FILENAME:
            return
        logger.debug("File event: %s %s", event.event_type, path)
        self._debounce(str(path.parent), self._handle_change, path)


class SkillWatcher:
    def __init__(self) -> None:
        ObserverClass = PollingObserver if settings.use_polling else Observer
        self._observer = ObserverClass()
        self._handler = SkillEventHandler()

    def start(self) -> None:
        for base_path in settings.resolved_skill_paths():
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
