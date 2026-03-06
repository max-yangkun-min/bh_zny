import json
import logging
import shutil
from datetime import datetime, timezone
from pathlib import Path

from .models import SkillMetadata, VersionInfo

logger = logging.getLogger(__name__)

METADATA_FILE = "metadata.json"
VERSIONS_DIR = "versions"
SKILL_FILENAME = "SKILL.md"

# Files/dirs that should NOT be moved during legacy migration
MIGRATION_EXCLUDE = {METADATA_FILE, VERSIONS_DIR, ".git"}


def load_metadata(skill_dir: Path) -> SkillMetadata:
    meta_path = skill_dir / METADATA_FILE
    if not meta_path.exists():
        return SkillMetadata()
    try:
        data = json.loads(meta_path.read_text(encoding="utf-8"))
        return SkillMetadata(**data)
    except (json.JSONDecodeError, ValueError):
        logger.warning("Corrupted metadata.json in %s, resetting", skill_dir)
        return SkillMetadata()


def save_metadata(skill_dir: Path, meta: SkillMetadata) -> None:
    meta_path = skill_dir / METADATA_FILE
    meta_path.write_text(
        json.dumps(meta.model_dump(), indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )


def reconcile(skill_dir: Path) -> SkillMetadata | None:
    """Reconcile metadata.json with actual versions/ directory contents.

    Returns None if no valid versions exist.
    """
    versions_dir = skill_dir / VERSIONS_DIR
    if not versions_dir.is_dir():
        return None

    # Scan actual version directories that contain SKILL.md
    actual_versions: set[str] = set()
    for child in versions_dir.iterdir():
        if child.is_dir() and (child / SKILL_FILENAME).exists():
            actual_versions.add(child.name)

    if not actual_versions:
        return None

    meta = load_metadata(skill_dir)
    old_dump = meta.model_dump()

    # Build a lookup of existing version records
    existing = {v.version: v for v in meta.versions}

    # Remove versions that no longer exist on disk
    meta.versions = [v for v in meta.versions if v.version in actual_versions]

    # Add versions that exist on disk but not in metadata
    now = datetime.now(timezone.utc).isoformat()
    for ver in sorted(actual_versions):
        if ver not in existing:
            meta.versions.append(VersionInfo(version=ver, created_at=now))

    # Sort versions by created_at
    meta.versions.sort(key=lambda v: v.created_at)

    # Fix latest pointer
    if meta.latest not in actual_versions:
        meta.latest = meta.versions[-1].version if meta.versions else None

    # Fix release pointer
    if meta.release is not None and meta.release not in actual_versions:
        meta.release = None

    # Only write if metadata actually changed to avoid triggering watcher loops
    if meta.model_dump() != old_dump:
        save_metadata(skill_dir, meta)
    return meta


def migrate_legacy(skill_dir: Path) -> SkillMetadata:
    """Migrate a legacy (versionless) skill directory to the new versioned structure.

    Detects skill_dir with SKILL.md but no versions/ directory,
    moves all files into versions/1.0.0/, and creates metadata.json.
    """
    version = "1.0.0"
    versions_dir = skill_dir / VERSIONS_DIR
    target_dir = versions_dir / version

    target_dir.mkdir(parents=True, exist_ok=True)

    # Move all files/dirs except metadata.json, versions/, .git
    for item in list(skill_dir.iterdir()):
        if item.name in MIGRATION_EXCLUDE:
            continue
        dest = target_dir / item.name
        shutil.move(str(item), str(dest))

    now = datetime.now(timezone.utc).isoformat()
    meta = SkillMetadata(
        latest=version,
        release=version,
        versions=[VersionInfo(version=version, created_at=now)],
    )
    save_metadata(skill_dir, meta)
    logger.info("Migrated legacy skill %s to versioned structure", skill_dir.name)
    return meta


def resolve_active_version(meta: SkillMetadata) -> str | None:
    """Return the version to use for search/display: release > latest."""
    if meta.release:
        return meta.release
    return meta.latest


def ensure_versioned(skill_dir: Path) -> SkillMetadata | None:
    """Ensure a skill directory has versioned structure.

    - If versions/ exists: reconcile metadata
    - If SKILL.md exists at root (legacy): migrate
    - Otherwise: return None (not a valid skill)
    """
    versions_dir = skill_dir / VERSIONS_DIR
    skill_file = skill_dir / SKILL_FILENAME

    if versions_dir.is_dir():
        return reconcile(skill_dir)
    elif skill_file.exists():
        return migrate_legacy(skill_dir)
    else:
        return None
