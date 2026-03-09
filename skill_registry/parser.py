import logging
import re
from pathlib import Path

import yaml

from .config import settings
from .metadata import ensure_versioned, load_metadata, resolve_active_version
from .models import SkillInfo

logger = logging.getLogger(__name__)

VERSIONS_DIR = "versions"
SKILL_FILENAME = "SKILL.md"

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

    if version:
        # Read a specific version
        skill_file = skill_dir / VERSIONS_DIR / version / SKILL_FILENAME
        version_dir = skill_dir / VERSIONS_DIR / version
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
        skill_file = version_dir / SKILL_FILENAME
        created_at = None
        for v in meta.versions:
            if v.version == version:
                created_at = v.created_at
                break

    if not skill_file.exists():
        return None

    # #50: File size check
    try:
        file_size = skill_file.stat().st_size
        if file_size > settings.max_skill_md_bytes:
            logger.warning(
                "SKILL.md too large (%d bytes) in %s, skipping",
                file_size, skill_file,
            )
            return None
    except OSError:
        return None

    try:
        text = skill_file.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        logger.warning("SKILL.md is not valid UTF-8 in %s", skill_file)
        return None

    # Parse frontmatter
    name: str = skill_id
    description: str = ""
    content: str = text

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
    )
