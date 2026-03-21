import logging
import re
from pathlib import Path

import yaml

from .config import settings
from .metadata import ensure_versioned, load_metadata, resolve_active_version
from .models import SkillInfo, SkillType

logger = logging.getLogger(__name__)

VERSIONS_DIR = "versions"
SKILL_FILENAME = "SKILL.md"
COMMAND_FILENAME = "COMMAND.md"

# #51: Regex-based frontmatter extraction (handles --- in content correctly)
_FRONTMATTER_RE = re.compile(r"\A---[ \t]*\n(.*?\n)---[ \t]*\n(.*)", re.DOTALL)


def parse_skill_md(
    skill_dir: Path, org_name: str, version: str | None = None
) -> SkillInfo | None:
    """Parse a skill directory and return SkillInfo.

    If version is specified, read from versions/{version}/SKILL.md.
    If not specified, ensure versioned structure and use the active version.
    """
    skill_id = f"{org_name}/{skill_dir.name}"
    parent_name = skill_dir.parent.name
    if parent_name == "commands":
        skill_type = SkillType.COMPOSITE
        entry_filename = COMMAND_FILENAME
        other_filename = SKILL_FILENAME
    else:
        skill_type = SkillType.ATOMIC
        entry_filename = SKILL_FILENAME
        other_filename = COMMAND_FILENAME

    if version:
        # Read a specific version
        version_dir = skill_dir / VERSIONS_DIR / version
        skill_file = version_dir / entry_filename
        created_at = None
        meta = load_metadata(skill_dir)
        for v in meta.versions:
            if v.version == version:
                created_at = v.created_at
                break
    else:
        # Ensure versioned structure (migrate if needed)
        meta = ensure_versioned(skill_dir)
        if meta is None:
            return None
        active = resolve_active_version(meta)
        if active is None:
            return None
        version = active
        version_dir = skill_dir / VERSIONS_DIR / version
        skill_file = version_dir / entry_filename
        created_at = None
        for v in meta.versions:
            if v.version == version:
                created_at = v.created_at
                break

    other_file = version_dir / other_filename
    if skill_file.exists() and other_file.exists():
        logger.warning("Both SKILL.md and COMMAND.md in %s, skipping", version_dir)
        return None

    if not skill_file.exists():
        return None

    # #50: File size check
    try:
        file_size = skill_file.stat().st_size
        if file_size > settings.max_skill_md_bytes:
            logger.warning(
                "%s too large (%d bytes) in %s, skipping",
                entry_filename,
                file_size, skill_file,
            )
            return None
    except OSError:
        return None

    try:
        text = skill_file.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        logger.warning("%s is not valid UTF-8 in %s", entry_filename, skill_file)
        return None

    # Parse frontmatter
    name: str = skill_id
    description: str = ""
    content: str = text
    context: str | None = None

    # #51: Use regex for robust frontmatter extraction
    match = _FRONTMATTER_RE.match(text)
    if match:
        try:
            fm = yaml.safe_load(match.group(1))
            if isinstance(fm, dict):
                raw_name = fm.get("name", skill_id)
                # #52: Explicit type coercion for name
                name = str(raw_name) if raw_name is not None else skill_id
                raw_desc = fm.get("description", "")
                # #53: Explicit type coercion + strip for description
                if isinstance(raw_desc, str):
                    description = raw_desc.strip()
                elif raw_desc is not None:
                    description = str(raw_desc).strip()
                if skill_type == SkillType.ATOMIC:
                    raw_context = fm.get("context")
                    if raw_context == "fork":
                        context = "fork"
                    elif raw_context is not None:
                        logger.warning(
                            "Invalid context value %r in %s, ignoring",
                            raw_context, skill_file,
                        )
        except yaml.YAMLError:
            pass
        content = match.group(2).strip()

    return SkillInfo(
        id=skill_id,
        name=name,
        description=description,
        content=content,
        path=version_dir,
        version=version,
        created_at=created_at,
        type=skill_type,
        context=context,
    )
