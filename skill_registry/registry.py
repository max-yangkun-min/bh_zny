import enum
import logging
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .config import settings
from .metadata import ensure_versioned, load_metadata, resolve_active_version
from .models import SkillInfo
from .parser import parse_skill_md

logger = logging.getLogger(__name__)


class ChangeType(enum.Enum):
    FULL = "full"
    UPSERT = "upsert"
    REMOVE = "remove"


@dataclass
class ChangeEvent:
    type: ChangeType
    skill_id: str | None = None
    skill: SkillInfo | None = None

IGNORE_DIRS = {".git", "__pycache__", "node_modules", ".venv", ".tox"}


class SkillRegistry:
    def __init__(self) -> None:
        self._skills: dict[str, SkillInfo] = {}
        self._on_change_callbacks: list = []
        # {org_name: org_root_dir}
        self._org_map: dict[str, Path] = {}
        self._mcp_registry: Any | None = None
        # #37: Thread-safe access
        self._lock = threading.Lock()

    @property
    def skills(self) -> dict[str, SkillInfo]:
        # #38: Return a snapshot copy, not a mutable reference
        with self._lock:
            return dict(self._skills)

    def on_change(self, callback) -> None:
        self._on_change_callbacks.append(callback)

    def set_mcp_registry(self, mcp_registry: Any | None) -> None:
        self._mcp_registry = mcp_registry

    @property
    def mcp_registry(self) -> Any | None:
        return self._mcp_registry

    def _notify(self, event: ChangeEvent) -> None:
        for cb in self._on_change_callbacks:
            try:
                cb(event)
            except Exception:
                logger.exception("Error in registry change callback")

    @property
    def org_map(self) -> dict[str, Path]:
        """Get a snapshot of the org to org root path mapping."""
        with self._lock:
            return dict(self._org_map)

    def org_for_path(self, skill_dir: Path) -> str | None:
        """Find the org name for a skill directory by matching its org root."""
        with self._lock:
            for org_name, org_root in self._org_map.items():
                if (
                    skill_dir.parent.parent == org_root
                    and skill_dir.parent.name in ("skills", "commands")
                ):
                    return org_name
        return None

    def skill_dir_for_id(self, skill_id: str) -> Path | None:
        """Return the skill root directory for a given skill_id (org/name).

        Prefers the registered skill's actual path if available, otherwise
        falls back to probing skills/ then commands/.
        """
        # If skill is registered, use its known path
        with self._lock:
            existing = self._skills.get(skill_id)
            if existing:
                # path points to versions/X.Y.Z, walk up to skill root
                skill_root = existing.path.parent.parent
                if skill_root.is_dir():
                    return skill_root

        parts = skill_id.split("/", 1)
        if len(parts) != 2:
            return None
        org_name, skill_name = parts
        with self._lock:
            org_root = self._org_map.get(org_name)
        if not org_root:
            return None
        for subdir in ("skills", "commands"):
            skill_dir = org_root / subdir / skill_name
            if skill_dir.is_dir():
                return skill_dir
        return None

    def scan_all(self) -> None:
        org_map = settings.validate_org_paths()
        skills: dict[str, SkillInfo] = {}
        for org_name, org_root in org_map.items():
            has_subdir = False
            for subdir in ("skills", "commands"):
                base_dir = org_root / subdir
                if not base_dir.is_dir():
                    continue
                has_subdir = True
                for child in sorted(base_dir.iterdir()):
                    if not child.is_dir():
                        continue
                    if child.name in IGNORE_DIRS or child.name.startswith("."):
                        continue
                    info = parse_skill_md(child, org_name)
                    if info is None:
                        continue
                    if info.id in skills:
                        logger.warning(
                            "ID collision: %s already registered, skipping %s",
                            info.id, child,
                        )
                        continue
                    skills[info.id] = info
            if not has_subdir:
                logger.warning(
                    "Org root '%s' has neither skills/ nor commands/ directory: %s",
                    org_name, org_root,
                )
        with self._lock:
            self._skills = skills
            self._org_map = org_map
        logger.info("Loaded %d skills from %d orgs", len(self._skills), len(self._org_map))
        self._notify(ChangeEvent(ChangeType.FULL))

    def add_or_update(self, skill_dir: Path) -> None:
        org_name = self.org_for_path(skill_dir)
        if not org_name:
            return
        info = parse_skill_md(skill_dir, org_name)
        if info:
            with self._lock:
                existing = self._skills.get(info.id)
                # Compare skill roots (grandparent of version path) to detect
                # cross-tree collisions while allowing normal version changes
                if existing and existing.path.parent.parent != info.path.parent.parent:
                    logger.warning(
                        "ID collision on update: %s already registered at %s, skipping %s",
                        info.id, existing.path.parent.parent, info.path.parent.parent,
                    )
                    return
                self._skills[info.id] = info
            if self._mcp_registry is not None:
                self._mcp_registry.mark_dirty(info.id)
            logger.info("Updated skill: %s", info.id)
            self._notify(ChangeEvent(ChangeType.UPSERT, skill_id=info.id, skill=info))

    def remove(self, skill_dir: Path) -> None:
        org_name = self.org_for_path(skill_dir)
        if not org_name:
            return
        skill_id = f"{org_name}/{skill_dir.name}"
        with self._lock:
            removed = self._skills.pop(skill_id, None)
        if removed:
            if self._mcp_registry is not None:
                self._mcp_registry.remove_handler(skill_id)
            logger.info("Removed skill: %s", skill_id)
            self._notify(ChangeEvent(ChangeType.REMOVE, skill_id=skill_id))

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
            with self._lock:
                removed = self._skills.pop(skill_id, None)
            if self._mcp_registry is not None:
                self._mcp_registry.remove_handler(skill_id)
            if removed:
                self._notify(ChangeEvent(ChangeType.REMOVE, skill_id=skill_id))
            return
        active = resolve_active_version(meta)
        if active is None:
            return
        info = parse_skill_md(skill_dir, org_name, version=active)
        if info:
            with self._lock:
                self._skills[info.id] = info
            if self._mcp_registry is not None:
                self._mcp_registry.mark_dirty(info.id)
            logger.info("Reloaded skill: %s (version %s)", info.id, active)
            self._notify(ChangeEvent(ChangeType.UPSERT, skill_id=info.id, skill=info))
        else:
            with self._lock:
                removed = self._skills.pop(skill_id, None)
            if self._mcp_registry is not None:
                self._mcp_registry.remove_handler(skill_id)
            if removed:
                self._notify(ChangeEvent(ChangeType.REMOVE, skill_id=skill_id))

    def get(self, skill_id: str) -> SkillInfo | None:
        with self._lock:
            return self._skills.get(skill_id)

    def all_skills(self) -> list[SkillInfo]:
        with self._lock:
            return list(self._skills.values())


registry = SkillRegistry()
