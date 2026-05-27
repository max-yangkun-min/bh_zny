from pathlib import Path
from typing import Any

from pydantic import BaseModel


class SolutionRoleInfo(BaseModel):
    id: str
    name: str
    description: str | None = None
    layout_type: str | None = None
    initial_mode: str | None = None
    initial_message: str | None = None
    local_skills: list[str] = []
    imported_skills: list[str] = []
    has_agents_md: bool = False
    has_init_script: bool = False


class SolutionBuiltinSkill(BaseModel):
    """A SKILL.md packaged under <solution>/skills/builtin/<id>/, parsed for
    display in the solution detail page. `content` is the body with the YAML
    frontmatter stripped; oversized files (>max_skill_md_bytes) come back with
    an empty `content` so the detail response can't be ballooned by one bad
    skill."""

    id: str               # "builtin/<skill_id>"
    name: str             # frontmatter `name`, falls back to id
    description: str      # frontmatter `description`
    summary: str | None = None  # frontmatter `summary` — short label shown in card header
    content: str = ""     # markdown body (no frontmatter)


class SolutionInfo(BaseModel):
    id: str  # "<org>/<solution_id>"
    name: str
    description: str
    path: Path
    # Display-only version string read from solution.yaml's top-level `version:`
    # field. Not used for storage routing — every solution lives at one flat
    # path; the manifest's version is purely informational.
    version: str | None = None
    manifest_version: int = 3
    layout_type: str = "default"
    initial_mode: str | None = None
    initial_message: str | None = None
    skill_tools_enabled: bool = False
    roles: list[SolutionRoleInfo] = []
    data: dict[str, Any] = {}
    # `builtin_skill_ids` kept as the cheap summary used by the list endpoint;
    # `builtin_skills` is the richer payload (name/description/content) the
    # detail page renders as cards.
    builtin_skill_ids: list[str] = []
    builtin_skills: list[SolutionBuiltinSkill] = []

    model_config = {"arbitrary_types_allowed": True}


class SolutionSummary(BaseModel):
    id: str
    name: str
    description: str
    org: str
    version: str | None = None
    layout_type: str = "default"
    role_count: int = 0
    builtin_skill_count: int = 0


class SolutionListResponse(BaseModel):
    solutions: list[SolutionSummary]
    total: int
    offset: int = 0
    limit: int | None = None


class SolutionDetail(BaseModel):
    id: str
    name: str
    description: str
    org: str
    version: str | None = None
    manifest_version: int = 3
    layout_type: str = "default"
    initial_mode: str | None = None
    initial_message: str | None = None
    skill_tools_enabled: bool = False
    roles: list[SolutionRoleInfo] = []
    data: dict[str, Any] = {}
    builtin_skill_ids: list[str] = []
    builtin_skills: list[SolutionBuiltinSkill] = []


class SolutionUploadResponse(BaseModel):
    id: str
    message: str
