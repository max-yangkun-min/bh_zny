"""Solutions 业务模型。新架构下 solution = 一个 Gitea repo（带 `solution--`
前缀），无文件系统 path——SolutionInfo 字段对照前端 types，便于直接复用。"""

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
    """打包在 `<solution>/skills/builtin/<id>/SKILL.md` 里的内嵌 skill。
    `content` 是去 frontmatter 后的正文；超大文件 `content` 留空避免 detail 响应炸。"""

    id: str
    name: str
    description: str
    summary: str | None = None
    content: str = ""


class SolutionInfo(BaseModel):
    """parser 解出的内部表示，与前端 SolutionDetail 字段一致。"""

    id: str  # "<org>/<solution_id>"
    name: str
    description: str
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


class SolutionSummary(BaseModel):
    id: str
    name: str
    description: str
    org: str
    org_display_name: str | None = None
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
    org_display_name: str | None = None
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
