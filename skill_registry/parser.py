from pathlib import Path

import yaml

from .models import SkillInfo


def parse_skill_md(skill_dir: Path, org_name: str) -> SkillInfo | None:
    skill_file = skill_dir / "SKILL.md"
    if not skill_file.exists():
        return None

    text = skill_file.read_text(encoding="utf-8")
    skill_id = f"{org_name}/{skill_dir.name}"

    # Parse frontmatter
    name = skill_id
    description = ""
    content = text

    if text.startswith("---"):
        parts = text.split("---", 2)
        if len(parts) >= 3:
            try:
                meta = yaml.safe_load(parts[1])
                if isinstance(meta, dict):
                    name = meta.get("name", skill_id)
                    description = meta.get("description", "")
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
        path=skill_dir,
    )
