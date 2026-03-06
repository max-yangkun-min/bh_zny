from pathlib import Path

import yaml

from .metadata import ensure_versioned, load_metadata, resolve_active_version
from .models import SkillInfo

VERSIONS_DIR = "versions"
SKILL_FILENAME = "SKILL.md"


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

    text = skill_file.read_text(encoding="utf-8")

    # Parse frontmatter
    name = skill_id
    description = ""
    content = text

    if text.startswith("---"):
        parts = text.split("---", 2)
        if len(parts) >= 3:
            try:
                fm = yaml.safe_load(parts[1])
                if isinstance(fm, dict):
                    name = fm.get("name", skill_id)
                    description = fm.get("description", "")
                    if isinstance(description, str):
                        description = description.strip()
            except yaml.YAMLError:
                pass
            content = parts[2].strip()

    return SkillInfo(
        id=skill_id,
        name=name,
        description=description,
        content=content,
        path=version_dir,
        version=version,
        created_at=created_at,
    )
