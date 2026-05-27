import logging
import re
from pathlib import Path
from typing import Any

import yaml

from ..config import settings
from .models import SolutionBuiltinSkill, SolutionInfo, SolutionRoleInfo

logger = logging.getLogger(__name__)

SOLUTION_FILENAME = "solution.yaml"
ROLE_FILENAME = "role.yaml"
ROLES_DIR = "roles"
SKILLS_DIR = "skills"
BUILTIN_DIR = "builtin"
SKILL_FILENAME = "SKILL.md"
AGENTS_TEMPLATE = "AGENTS.md.j2"
INIT_SCRIPT = "init/run.sh"

# Role IDs come from the user-controlled solution.yaml and are joined onto
# `roles/` to read role.yaml. Reject anything that could escape the roles dir
# or contain path separators — same rule the routers enforce on URL components.
_SAFE_ROLE_ID_RE = re.compile(r"^[\w][\w._-]*$", re.UNICODE)

# Frontmatter splitter for SKILL.md — matches `---\n…\n---\n<body>` at file
# start. Mirrors the regex used in `skill_registry/parser.py`; kept local to
# avoid creating an import cycle between solution / skill modules.
_FRONTMATTER_RE = re.compile(r"\A---[ \t]*\n(.*?\n)---[ \t]*\n(.*)", re.DOTALL)


def _yaml_load_safe(path: Path) -> dict[str, Any]:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        logger.warning("parse_solution: cannot read %s", path, exc_info=True)
        return {}
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError:
        logger.warning("parse_solution: invalid YAML in %s", path, exc_info=True)
        return {}
    return data if isinstance(data, dict) else {}


def _parse_role(role_dir: Path) -> SolutionRoleInfo | None:
    role_yaml = role_dir / ROLE_FILENAME
    if not role_yaml.is_file():
        return None
    data = _yaml_load_safe(role_yaml)
    role_id = str(data.get("id") or role_dir.name)
    local_skills = data.get("local_skills") or []
    imported_skills = data.get("imported_skills") or []
    if not isinstance(local_skills, list):
        local_skills = []
    if not isinstance(imported_skills, list):
        imported_skills = []
    return SolutionRoleInfo(
        id=role_id,
        name=str(data.get("name") or role_id),
        description=(str(data["description"]).strip() if data.get("description") else None),
        layout_type=(str(data["layout_type"]) if data.get("layout_type") else None),
        initial_mode=(str(data["initial_mode"]) if data.get("initial_mode") else None),
        initial_message=(str(data["initial_message"]) if data.get("initial_message") else None),
        local_skills=[str(s) for s in local_skills],
        imported_skills=[str(s) for s in imported_skills],
        has_agents_md=(role_dir / AGENTS_TEMPLATE).is_file(),
        has_init_script=(role_dir / INIT_SCRIPT).is_file(),
    )


def _parse_builtin_skill(skill_dir: Path) -> SolutionBuiltinSkill | None:
    """Parse one `<solution>/skills/builtin/<id>/SKILL.md` for detail-page display.

    Returns None when SKILL.md is missing / unreadable. When the file exceeds
    `settings.max_skill_md_bytes`, returns the frontmatter metadata with an
    empty `content` so the parent detail response stays bounded.
    """
    skill_file = skill_dir / SKILL_FILENAME
    if not skill_file.is_file():
        return None
    skill_id = f"{BUILTIN_DIR}/{skill_dir.name}"

    try:
        file_size = skill_file.stat().st_size
    except OSError:
        return None
    oversized = file_size > settings.max_skill_md_bytes

    try:
        text = skill_file.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        logger.warning("builtin SKILL.md unreadable at %s", skill_file)
        return None

    name = skill_id
    description = ""
    summary: str | None = None
    body = text
    match = _FRONTMATTER_RE.match(text)
    if match:
        try:
            fm = yaml.safe_load(match.group(1))
        except yaml.YAMLError:
            logger.warning("builtin SKILL.md has invalid frontmatter at %s", skill_file)
            fm = None
        if isinstance(fm, dict):
            raw_name = fm.get("name")
            if raw_name is not None:
                name = str(raw_name)
            raw_desc = fm.get("description")
            if raw_desc is not None:
                description = str(raw_desc).strip()
            raw_summary = fm.get("summary")
            if raw_summary is not None:
                summary = str(raw_summary).strip() or None
        body = match.group(2)

    if oversized:
        body = ""
        logger.warning(
            "builtin SKILL.md at %s is %d bytes (max %d) — content omitted",
            skill_file, file_size, settings.max_skill_md_bytes,
        )

    return SolutionBuiltinSkill(
        id=skill_id,
        name=name,
        description=description,
        summary=summary,
        content=body.strip(),
    )


def _collect_builtin_skills(solution_dir: Path) -> tuple[list[str], list[SolutionBuiltinSkill]]:
    """Walk <solution>/skills/builtin/* once; return both the cheap id list (for
    list-endpoint summaries) and the parsed cards (for the detail endpoint).

    Enforces an aggregate `max_solution_total_builtin_bytes` budget across all
    builtin SKILL.md bodies so a solution with many large skills can't blow up
    the detail response. Once the running total exceeds the budget, remaining
    skills are returned with `content=""` (metadata still included); the
    frontend already renders a "content too large" hint in that state.
    """
    builtin_dir = solution_dir / SKILLS_DIR / BUILTIN_DIR
    ids: list[str] = []
    parsed: list[SolutionBuiltinSkill] = []
    if not builtin_dir.is_dir():
        return ids, parsed
    total_bytes = 0
    budget_exceeded = False
    for child in sorted(builtin_dir.iterdir()):
        if not child.is_dir() or not (child / SKILL_FILENAME).is_file():
            continue
        ids.append(f"{BUILTIN_DIR}/{child.name}")
        info = _parse_builtin_skill(child)
        if info is None:
            continue
        if budget_exceeded:
            info.content = ""
        else:
            new_total = total_bytes + len(info.content.encode("utf-8", errors="ignore"))
            if new_total > settings.max_solution_total_builtin_bytes:
                logger.warning(
                    "builtin skill aggregate budget exceeded for %s at %s "
                    "(%d > %d bytes); remaining skills will return without content",
                    solution_dir, info.id, new_total,
                    settings.max_solution_total_builtin_bytes,
                )
                info.content = ""
                budget_exceeded = True
            else:
                total_bytes = new_total
        parsed.append(info)
    return ids, parsed


def parse_solution_yaml(solution_dir: Path, org_name: str) -> SolutionInfo | None:
    """Parse a solution directory (flat — no versions/ layer).

    Expected layout:
        <solution_dir>/solution.yaml
        <solution_dir>/roles/<role-id>/role.yaml
        <solution_dir>/roles/<role-id>/AGENTS.md.j2
        <solution_dir>/roles/<role-id>/init/run.sh
        <solution_dir>/skills/builtin/<skill-id>/SKILL.md
    """
    solution_id = f"{org_name}/{solution_dir.name}"
    solution_file = solution_dir / SOLUTION_FILENAME
    if not solution_file.is_file():
        logger.debug("parse_solution: solution.yaml missing at %s", solution_file)
        return None

    try:
        file_size = solution_file.stat().st_size
        if file_size > settings.max_solution_yaml_bytes:
            logger.warning(
                "solution.yaml too large (%d bytes) in %s, skipping",
                file_size, solution_file,
            )
            return None
    except OSError:
        return None

    raw = _yaml_load_safe(solution_file)
    if not raw:
        logger.warning("parse_solution: empty/invalid solution.yaml at %s", solution_file)
        return None

    manifest_version = raw.get("manifest_version")
    if manifest_version is not None and manifest_version != 3:
        logger.warning(
            "parse_solution: unsupported manifest_version=%r in %s (expected 3)",
            manifest_version, solution_file,
        )

    role_ids = raw.get("roles") or []
    roles_dir = solution_dir / ROLES_DIR
    parsed_roles: list[SolutionRoleInfo] = []
    if isinstance(role_ids, list):
        for rid in role_ids:
            rid_str = str(rid)
            if not _SAFE_ROLE_ID_RE.match(rid_str):
                logger.warning(
                    "parse_solution: skipping role id %r in %s (unsafe characters or path traversal)",
                    rid_str, solution_file,
                )
                continue
            role_dir = roles_dir / rid_str
            role = _parse_role(role_dir)
            if role is None:
                logger.warning(
                    "parse_solution: role %r declared in %s but role.yaml missing",
                    rid_str, solution_file,
                )
                continue
            parsed_roles.append(role)

    builtin_skill_ids, builtin_skills = _collect_builtin_skills(solution_dir)

    name = str(raw.get("name") or solution_id)
    description_raw = raw.get("description") or ""
    description = str(description_raw).strip() if description_raw else ""

    data_field = raw.get("data") or {}
    if not isinstance(data_field, dict):
        data_field = {}

    version_str = raw.get("version")
    version = str(version_str) if version_str is not None else None

    return SolutionInfo(
        id=solution_id,
        name=name,
        description=description,
        path=solution_dir,
        version=version,
        manifest_version=int(manifest_version) if isinstance(manifest_version, int) else 3,
        layout_type=str(raw.get("layout_type") or "default"),
        initial_mode=(str(raw["initial_mode"]) if raw.get("initial_mode") else None),
        initial_message=(str(raw["initial_message"]) if raw.get("initial_message") else None),
        skill_tools_enabled=bool(raw.get("skill_tools_enabled") or False),
        roles=parsed_roles,
        data=data_field,
        builtin_skill_ids=builtin_skill_ids,
        builtin_skills=builtin_skills,
    )
