import enum
import json
import logging
import threading
from dataclasses import dataclass
from pathlib import Path

from .config import settings
from .metadata import ensure_versioned, resolve_active_version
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


def _load_skill_flags(path_str: str | None) -> dict[str, tuple[bool, bool]]:
    """Load the {preinstalled, uninstall_disabled} skill-id arrays from JSON.

    Returns a map from skill_id → (preinstalled, uninstall_disabled). A skill
    appearing in `uninstall_disabled` is implicitly also preinstalled. A skill
    appearing in both arrays is taken from `uninstall_disabled` and a warning
    is logged. Returns an empty map on any error so the rest of the registry
    keeps working — flags are an enrichment, not a hard dependency.
    """
    if not path_str:
        return {}
    path = Path(path_str)
    if not path.is_file():
        logger.warning("skill_flags file not found: %s; flags disabled", path)
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        logger.warning("Failed to parse skill_flags JSON at %s", path, exc_info=True)
        return {}
    if not isinstance(data, dict):
        logger.warning("skill_flags %s top-level must be an object; got %s", path, type(data).__name__)
        return {}

    flags: dict[str, tuple[bool, bool]] = {}
    pre_list = data.get("preinstalled") or []
    lock_list = data.get("uninstall_disabled") or []
    if not isinstance(pre_list, list) or not isinstance(lock_list, list):
        logger.warning("skill_flags %s: preinstalled / uninstall_disabled must be arrays", path)
        return {}

    for sid in pre_list:
        if not isinstance(sid, str) or "/" not in sid:
            logger.warning("skill_flags %s: skipping invalid preinstalled id %r", path, sid)
            continue
        flags[sid] = (True, False)
    for sid in lock_list:
        if not isinstance(sid, str) or "/" not in sid:
            logger.warning("skill_flags %s: skipping invalid uninstall_disabled id %r", path, sid)
            continue
        if sid in flags:
            logger.warning(
                "skill_flags %s: %r appears in both preinstalled and uninstall_disabled; "
                "treating as locked", path, sid,
            )
        flags[sid] = (True, True)  # locked implies preinstalled
    logger.info(
        "Loaded skill_flags from %s: %d preinstalled, %d locked",
        path,
        sum(1 for _, lk in flags.values() if not lk),
        sum(1 for _, lk in flags.values() if lk),
    )
    return flags


class SkillRegistry:
    def __init__(self) -> None:
        self._skills: dict[str, SkillInfo] = {}
        self._on_change_callbacks: list = []
        # {org_name: skills_dir_path}
        self._org_map: dict[str, Path] = {}
        # {skill_id: (preinstalled, uninstall_disabled)}, loaded once at scan
        # time from the JSON file pointed at by SKILL_REGISTRY_SKILL_FLAGS_PATH.
        # Skills not in the map default to (False, False).
        self._skill_flags: dict[str, tuple[bool, bool]] = {}
        # org names that represent a user's private space (user_id == org name).
        # Maintained as a subset of _org_map.keys() so we can distinguish
        # public/team orgs from personal spaces without an extra field.
        self._user_orgs: set[str] = set()
        # #37: Thread-safe access
        self._lock = threading.Lock()

    @property
    def skills(self) -> dict[str, SkillInfo]:
        # #38: Return a snapshot copy, not a mutable reference
        with self._lock:
            return dict(self._skills)

    def on_change(self, callback) -> None:
        self._on_change_callbacks.append(callback)

    def _notify(self, event: ChangeEvent) -> None:
        for cb in self._on_change_callbacks:
            try:
                cb(event)
            except Exception:
                logger.exception("Error in registry change callback")

    @property
    def org_map(self) -> dict[str, Path]:
        """Get a snapshot of the org to skills path mapping."""
        with self._lock:
            return dict(self._org_map)

    def get_skill_flags(self, skill_id: str) -> tuple[bool, bool]:
        """Return (preinstalled, uninstall_disabled) for the given skill_id.

        Defaults to (False, False) for skills not in the flags config.
        """
        with self._lock:
            return self._skill_flags.get(skill_id, (False, False))

    def org_for_path(self, skill_dir: Path) -> str | None:
        """Find the org name for a skill directory by matching its parent against known skills dirs."""
        with self._lock:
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
        with self._lock:
            skills_path = self._org_map.get(org_name)
        if not skills_path:
            return None
        skill_dir = skills_path / skill_name
        return skill_dir if skill_dir.is_dir() else None

    def scan_all(self) -> None:
        org_map = settings.validate_skill_paths()
        logger.info("Scanning skill paths: %s", {org: str(p) for org, p in org_map.items()})

        # Re-register dynamic orgs persisted from previous runs (created via
        # POST /api/orgs). Without this, users lose access to their org after
        # a restart even though the files still exist on disk.
        dynamic_entries: list[tuple[str, Path]] = []
        try:
            from .auth.db import get_user_db
            user_db = get_user_db()
            for name, root_path in user_db.list_dynamic_orgs():
                if name in org_map:
                    continue  # Conflicts with a static path — static wins.
                skills_dir = Path(root_path) / "skills"
                if not skills_dir.is_dir():
                    logger.warning(
                        "Dynamic org %r persisted but skills dir missing: %s — skipping",
                        name, skills_dir,
                    )
                    continue
                dynamic_entries.append((name, skills_dir))
        except Exception:
            # auth DB not configured yet at very early startup — non-fatal.
            logger.debug("Dynamic org restore skipped (auth DB unavailable)", exc_info=True)

        # Load the skill_flags table outside the lock — file I/O shouldn't
        # block readers. The map keys are full skill ids (`org/name`), so it
        # survives org renames as long as the JSON keeps the new names.
        new_skill_flags = _load_skill_flags(settings.skill_flags_path)

        with self._lock:
            self._skills.clear()
            self._org_map = dict(org_map)
            for name, skills_dir in dynamic_entries:
                self._org_map[name] = skills_dir
            self._skill_flags = new_skill_flags

        effective_orgs = dict(org_map)
        for name, skills_dir in dynamic_entries:
            effective_orgs[name] = skills_dir

        for org_name, skills_dir in effective_orgs.items():
            for child in sorted(skills_dir.iterdir()):
                if child.is_dir() and child.name not in IGNORE_DIRS and not child.name.startswith("."):
                    flags = new_skill_flags.get(f"{org_name}/{child.name}", (False, False))
                    info = parse_skill_md(child, org_name, flags=flags)
                    if info:
                        with self._lock:
                            self._skills[info.id] = info
                    else:
                        logger.debug("Skipped %s/%s: parse returned None", org_name, child.name)
        logger.info(
            "Loaded %d skills from %d orgs (%d dynamic)",
            len(self._skills), len(self._org_map), len(dynamic_entries),
        )
        self._notify(ChangeEvent(ChangeType.FULL))

    def add_or_update(self, skill_dir: Path) -> None:
        org_name = self.org_for_path(skill_dir)
        if not org_name:
            logger.debug("add_or_update: no org found for %s", skill_dir)
            return
        flags = self.get_skill_flags(f"{org_name}/{skill_dir.name}")
        info = parse_skill_md(skill_dir, org_name, flags=flags)
        if info:
            with self._lock:
                self._skills[info.id] = info
            logger.info("Updated skill: %s", info.id)
            self._notify(ChangeEvent(ChangeType.UPSERT, skill_id=info.id, skill=info))

    def remove(self, skill_dir: Path) -> None:
        org_name = self.org_for_path(skill_dir)
        if not org_name:
            logger.debug("remove: no org found for %s", skill_dir)
            return
        skill_id = f"{org_name}/{skill_dir.name}"
        with self._lock:
            removed = self._skills.pop(skill_id, None)
        if removed:
            logger.info("Removed skill: %s", skill_id)
            self._notify(ChangeEvent(ChangeType.REMOVE, skill_id=skill_id))

    def reload_skill(self, skill_id: str) -> None:
        """Reload a single skill by ID (e.g. after upload or release change)."""
        skill_dir = self.skill_dir_for_id(skill_id)
        if not skill_dir:
            logger.debug("reload_skill: no directory found for %s", skill_id)
            return
        org_name = self.org_for_path(skill_dir)
        if not org_name:
            logger.debug("reload_skill: no org found for %s", skill_id)
            return
        meta = ensure_versioned(skill_dir)
        if meta is None:
            with self._lock:
                removed = self._skills.pop(skill_id, None)
            if removed:
                self._notify(ChangeEvent(ChangeType.REMOVE, skill_id=skill_id))
            return
        active = resolve_active_version(meta)
        if active is None:
            logger.debug("reload_skill: no active version for %s", skill_id)
            return
        flags = self.get_skill_flags(skill_id)
        info = parse_skill_md(skill_dir, org_name, version=active, flags=flags)
        if info:
            with self._lock:
                self._skills[info.id] = info
            logger.info("Reloaded skill: %s (version %s)", info.id, active)
            self._notify(ChangeEvent(ChangeType.UPSERT, skill_id=info.id, skill=info))

    def get(self, skill_id: str) -> SkillInfo | None:
        with self._lock:
            return self._skills.get(skill_id)

    def all_skills(self) -> list[SkillInfo]:
        with self._lock:
            return list(self._skills.values())

    def add_org(self, org_name: str, org_root: Path) -> Path:
        """Register a new org. Creates `<org_root>/skills/` on disk and updates _org_map.

        `org_root` is the org's top-level directory (e.g. `<data>/<org_name>`).
        The actual skills directory is always `<org_root>/skills/`.
        Returns the skills_dir path.
        """
        skills_dir = org_root / "skills"
        with self._lock:
            if org_name in self._org_map:
                raise ValueError(f"Org already exists: {org_name}")
            skills_dir.mkdir(parents=True, exist_ok=True)
            self._org_map[org_name] = skills_dir
        logger.info("Added org %r at %s", org_name, skills_dir)
        # No FULL reload needed; no new skills to index yet.
        return skills_dir

    def ensure_user_space(self, user_id: str) -> Path:
        """Idempotently register a per-user skill space.

        Creates `<settings.user_skill_path>/<user_id>/skills/` on disk and
        adds it to `_org_map` + `_user_orgs`. Safe to call repeatedly.

        If an entry for `user_id` already exists but points somewhere OTHER
        than the expected user_skill_path (e.g. a public dynamic org was
        created with a colliding name), refuse to reclassify it — the caller
        is left without a private space until the conflict is resolved,
        rather than silently taking over someone else's org or letting an
        attacker hijack the user's namespace.
        """
        from .config import settings
        user_root = Path(settings.user_skill_path).resolve() / user_id
        expected_skills_dir = user_root / "skills"
        with self._lock:
            existing = self._org_map.get(user_id)
            if existing is not None:
                if existing.resolve() != expected_skills_dir.resolve():
                    logger.error(
                        "User-space conflict: org %r already registered at %s "
                        "but user_skill_path expects %s; refusing to reclassify",
                        user_id, existing, expected_skills_dir,
                    )
                    raise ValueError(
                        f"Org name {user_id!r} is in use by another location; "
                        f"expected {expected_skills_dir}, got {existing}"
                    )
                # Path matches — safe to (re-)mark as a user org
                self._user_orgs.add(user_id)
                return existing
            expected_skills_dir.mkdir(parents=True, exist_ok=True)
            self._org_map[user_id] = expected_skills_dir
            self._user_orgs.add(user_id)
            skills_dir = expected_skills_dir
        logger.info("Registered user space for %r at %s", user_id, skills_dir)
        # Scan for any existing skills in this user space (e.g. after restart
        # a user logs back in, their previous skills should be loaded).
        for child in sorted(skills_dir.iterdir()) if skills_dir.is_dir() else []:
            if child.is_dir() and child.name not in IGNORE_DIRS and not child.name.startswith("."):
                # Private-space skills won't normally appear in skill_flags
                # (flags target the public bundle), so this lookup almost
                # always returns the (False, False) default.
                flags = self.get_skill_flags(f"{user_id}/{child.name}")
                info = parse_skill_md(child, user_id, flags=flags)
                if info:
                    with self._lock:
                        self._skills[info.id] = info
                    self._notify(ChangeEvent(ChangeType.UPSERT, skill_id=info.id, skill=info))
        return skills_dir

    def is_user_org(self, org_name: str) -> bool:
        """True if `org_name` is a user's private space, False for public orgs."""
        with self._lock:
            return org_name in self._user_orgs

    @property
    def user_orgs(self) -> set[str]:
        with self._lock:
            return set(self._user_orgs)

    def remove_org(self, org_name: str) -> list[str]:
        """Remove an org and drop all its in-memory skill entries.

        Returns the list of skill_ids that were evicted from the registry.
        Caller is responsible for filesystem cleanup (rm -rf org_root) and DB cleanup.
        """
        evicted: list[str] = []
        with self._lock:
            if org_name not in self._org_map:
                raise KeyError(org_name)
            prefix = f"{org_name}/"
            evicted = [sid for sid in self._skills if sid.startswith(prefix)]
            for sid in evicted:
                self._skills.pop(sid, None)
            self._org_map.pop(org_name, None)
            self._user_orgs.discard(org_name)
        for sid in evicted:
            self._notify(ChangeEvent(ChangeType.REMOVE, skill_id=sid))
        logger.info("Removed org %r and evicted %d skills", org_name, len(evicted))
        return evicted


registry = SkillRegistry()
