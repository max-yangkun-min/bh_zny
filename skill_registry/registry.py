import logging
from pathlib import Path

from .config import settings
from .metadata import ensure_versioned, load_metadata, resolve_active_version
from .models import SkillInfo
from .parser import parse_skill_md

logger = logging.getLogger(__name__)

IGNORE_DIRS = {".git", "__pycache__", "node_modules", ".venv", ".tox"}


class SkillRegistry:
    def __init__(self) -> None:
        self._skills: dict[str, SkillInfo] = {}
        self._on_change_callbacks: list = []
        # {org_name: skills_dir_path}
        self._org_map: dict[str, Path] = {}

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

    def org_for_path(self, skill_dir: Path) -> str | None:
        """Find the org name for a skill directory by matching its parent against known skills dirs."""
        for org_name, skills_path in self._org_map.items():
            if skill_dir.parent == skills_path:
                return org_name
        return None

    def skill_dir_for_id(self, skill_id: str) -> Path | None:
        """Return the skill root directory for a given skill_id (org/name)."""
        parts = skill_id.split("/", 1)
        if len(parts) != 2:
            return None
        org_name, skill_name = parts
        skills_path = self._org_map.get(org_name)
        if not skills_path:
            return None
        skill_dir = skills_path / skill_name
        return skill_dir if skill_dir.is_dir() else None

    def scan_all(self) -> None:
        self._skills.clear()
        self._org_map = settings.validate_skill_paths()
        for org_name, skills_dir in self._org_map.items():
            for child in sorted(skills_dir.iterdir()):
                if child.is_dir() and child.name not in IGNORE_DIRS and not child.name.startswith("."):
                    info = parse_skill_md(child, org_name)
                    if info:
                        self._skills[info.id] = info
        logger.info("Loaded %d skills from %d orgs", len(self._skills), len(self._org_map))
        self._notify()

    def add_or_update(self, skill_dir: Path) -> None:
        org_name = self.org_for_path(skill_dir)
        if not org_name:
            return
        info = parse_skill_md(skill_dir, org_name)
        if info:
            self._skills[info.id] = info
            logger.info("Updated skill: %s", info.id)
            self._notify()

    def remove(self, skill_dir: Path) -> None:
        org_name = self.org_for_path(skill_dir)
        if not org_name:
            return
        skill_id = f"{org_name}/{skill_dir.name}"
        if skill_id in self._skills:
            del self._skills[skill_id]
            logger.info("Removed skill: %s", skill_id)
            self._notify()

    def reload_skill(self, skill_id: str) -> None:
        """Reload a single skill by ID (e.g. after upload or release change)."""
        skill_dir = self.skill_dir_for_id(skill_id)
        if not skill_dir:
            return
        org_name = self.org_for_path(skill_dir)
        if not org_name:
            return
        meta = ensure_versioned(skill_dir)
        if meta is None:
            # No valid versions, remove from registry
            if skill_id in self._skills:
                del self._skills[skill_id]
                self._notify()
            return
        active = resolve_active_version(meta)
        if active is None:
            return
        info = parse_skill_md(skill_dir, org_name, version=active)
        if info:
            self._skills[info.id] = info
            logger.info("Reloaded skill: %s (version %s)", info.id, active)
            self._notify()

    def get(self, skill_id: str) -> SkillInfo | None:
        return self._skills.get(skill_id)

    def all_skills(self) -> list[SkillInfo]:
        return list(self._skills.values())


registry = SkillRegistry()
