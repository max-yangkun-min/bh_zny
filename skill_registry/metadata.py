import json
import logging
import os
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from .models import SkillMetadata, VersionInfo

logger = logging.getLogger(__name__)

METADATA_FILE = "metadata.json"
VERSIONS_DIR = "versions"
SKILL_FILENAME = "SKILL.md"
COMMAND_FILENAME = "COMMAND.md"

# Files/dirs that should NOT be moved during legacy migration
MIGRATION_EXCLUDE = {METADATA_FILE, VERSIONS_DIR, ".git"}


def _expected_entry_filename(skill_dir: Path) -> str:
    """Return the expected entry filename based on parent directory name."""
    if skill_dir.parent.name == "commands":
        return COMMAND_FILENAME
    return SKILL_FILENAME


def _has_entry_file(dir_path: Path, entry_filename: str | None = None) -> bool:
    if entry_filename:
        return (dir_path / entry_filename).exists()
    return (dir_path / SKILL_FILENAME).exists() or (dir_path / COMMAND_FILENAME).exists()


def _get_entry_file(dir_path: Path, entry_filename: str | None = None) -> Path | None:
    filenames = (entry_filename,) if entry_filename else (SKILL_FILENAME, COMMAND_FILENAME)
    for filename in filenames:
        entry_file = dir_path / filename
        if entry_file.exists():
            return entry_file
    return None


def load_metadata(skill_dir: Path) -> SkillMetadata:
    meta_path = skill_dir / METADATA_FILE
    if not meta_path.exists():
        return SkillMetadata()
    try:
        data = json.loads(meta_path.read_text(encoding="utf-8"))
        return SkillMetadata(**data)
    except (json.JSONDecodeError, ValueError):
        # #43: Don't silently discard — try to recover from disk
        logger.warning("Corrupted metadata.json in %s, attempting reconcile from disk", skill_dir)
        versions_dir = skill_dir / VERSIONS_DIR
        if versions_dir.is_dir():
            return _reconcile_from_disk(skill_dir)
        return SkillMetadata()


# #35: Atomic write — write to temp then rename
def save_metadata(skill_dir: Path, meta: SkillMetadata) -> None:
    meta_path = skill_dir / METADATA_FILE
    content = json.dumps(meta.model_dump(), indent=2, ensure_ascii=False) + "\n"
    fd, tmp_path = tempfile.mkstemp(dir=skill_dir, suffix=".tmp")
    closed = False
    try:
        os.write(fd, content.encode("utf-8"))
        os.close(fd)
        closed = True
        os.replace(tmp_path, meta_path)
    except Exception:
        if not closed:
            try:
                os.close(fd)
            except OSError:
                pass
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def _reconcile_from_disk(skill_dir: Path) -> SkillMetadata:
    """Build metadata purely from what's on disk (versions/ directory)."""
    entry_fn = _expected_entry_filename(skill_dir)
    other_fn = COMMAND_FILENAME if entry_fn == SKILL_FILENAME else SKILL_FILENAME
    versions_dir = skill_dir / VERSIONS_DIR
    meta = SkillMetadata()
    if not versions_dir.is_dir():
        return meta
    for child in sorted(versions_dir.iterdir()):
        entry_file = _get_entry_file(child, entry_fn) if child.is_dir() else None
        # Skip mixed versions (both entry files present)
        if entry_file is not None and (child / other_fn).exists():
            entry_file = None
        if entry_file is not None:
            # #56: Use directory mtime instead of current time for backfilled versions
            try:
                mtime = entry_file.stat().st_mtime
                created = datetime.fromtimestamp(mtime, tz=timezone.utc).isoformat()
            except OSError:
                created = datetime.now(timezone.utc).isoformat()
            meta.versions.append(VersionInfo(version=child.name, created_at=created))
    if meta.versions:
        meta.versions.sort(key=lambda v: v.created_at)
        meta.latest = meta.versions[-1].version
    return meta


def reconcile(skill_dir: Path) -> SkillMetadata | None:
    """Reconcile metadata.json with actual versions/ directory contents.

    Returns None if no valid versions exist.
    """
    entry_fn = _expected_entry_filename(skill_dir)
    versions_dir = skill_dir / VERSIONS_DIR
    if not versions_dir.is_dir():
        return None

    # Scan actual version directories that contain the expected entry file
    # Exclude mixed versions (both SKILL.md and COMMAND.md present)
    other_fn = COMMAND_FILENAME if entry_fn == SKILL_FILENAME else SKILL_FILENAME
    actual_versions: set[str] = set()
    for child in versions_dir.iterdir():
        if child.is_dir() and _has_entry_file(child, entry_fn):
            if not (child / other_fn).exists():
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
    # #56: Use file mtime instead of current time
    for ver in sorted(actual_versions):
        if ver not in existing:
            ver_dir = versions_dir / ver
            try:
                entry_file = _get_entry_file(ver_dir, entry_fn)
                if entry_file is None:
                    raise OSError("Entry file not found")
                mtime = entry_file.stat().st_mtime
                created = datetime.fromtimestamp(mtime, tz=timezone.utc).isoformat()
            except OSError:
                created = datetime.now(timezone.utc).isoformat()
            meta.versions.append(VersionInfo(version=ver, created_at=created))

    # #55: Sort by created_at (ISO string sort is correct for ISO format)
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


# #44: Extracted as standalone operation, NOT called from read path
def migrate_legacy(skill_dir: Path) -> SkillMetadata:
    """Migrate a legacy (versionless) skill directory to the new versioned structure.

    Detects skill_dir with a root entry file but no versions/ directory,
    moves all files into versions/1.0.0/, and creates metadata.json.
    """
    version = "1.0.0"
    versions_dir = skill_dir / VERSIONS_DIR
    target_dir = versions_dir / version

    # #45: Collect items first, then move atomically (best-effort)
    items_to_move = [
        item for item in skill_dir.iterdir()
        if item.name not in MIGRATION_EXCLUDE
    ]

    target_dir.mkdir(parents=True, exist_ok=True)

    moved: list[tuple[Path, Path]] = []
    try:
        for item in items_to_move:
            dest = target_dir / item.name
            shutil.move(str(item), str(dest))
            moved.append((dest, item))
    except Exception:
        # #45: Rollback on failure
        logger.error("Migration failed for %s, rolling back", skill_dir)
        for dest, orig in reversed(moved):
            try:
                shutil.move(str(dest), str(orig))
            except Exception:
                logger.error("Rollback failed for %s", dest)
        try:
            if target_dir.exists() and not any(target_dir.iterdir()):
                target_dir.rmdir()
            if versions_dir.exists() and not any(versions_dir.iterdir()):
                versions_dir.rmdir()
        except OSError:
            pass
        raise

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
    - If an entry file exists at root (legacy): migrate
    - Otherwise: return None (not a valid skill)
    """
    versions_dir = skill_dir / VERSIONS_DIR

    if versions_dir.is_dir():
        return reconcile(skill_dir)
    elif _has_entry_file(skill_dir, _expected_entry_filename(skill_dir)):
        return migrate_legacy(skill_dir)
    else:
        return None
