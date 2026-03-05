import logging
from pathlib import Path

from .config import settings
from .models import SkillInfo
from .parser import parse_skill_md

logger = logging.getLogger(__name__)

IGNORE_DIRS = {".git", "__pycache__", "node_modules", ".venv", ".tox"}


class SkillRegistry:
    def __init__(self) -> None:
        self._skills: dict[str, SkillInfo] = {}
        self._on_change_callbacks: list = []

    @property
    def skills(self) -> dict[str, SkillInfo]:
        return self._skills

    def on_change(self, callback) -> None:
        self._on_change_callbacks.append(callback)

    def _notify(self) -> None:
        for cb in self._on_change_callbacks:
            try:
                cb()
            except Exception:
                logger.exception("Error in registry change callback")

    def scan_all(self) -> None:
        self._skills.clear()
        for base_path in settings.resolved_skill_paths():
            if not base_path.exists():
                logger.warning("Skill path does not exist: %s", base_path)
                continue
            for child in sorted(base_path.iterdir()):
                if child.is_dir() and child.name not in IGNORE_DIRS and not child.name.startswith("."):
                    info = parse_skill_md(child)
                    if info:
                        self._skills[info.id] = info
        logger.info("Loaded %d skills", len(self._skills))
        self._notify()

    def add_or_update(self, skill_dir: Path) -> None:
        info = parse_skill_md(skill_dir)
        if info:
            self._skills[info.id] = info
            logger.info("Updated skill: %s", info.id)
            self._notify()

    def remove(self, skill_id: str) -> None:
        if skill_id in self._skills:
            del self._skills[skill_id]
            logger.info("Removed skill: %s", skill_id)
            self._notify()

    def get(self, skill_id: str) -> SkillInfo | None:
        return self._skills.get(skill_id)

    def all_skills(self) -> list[SkillInfo]:
        return list(self._skills.values())


registry = SkillRegistry()
