from pathlib import Path

from pydantic import BaseModel


class SkillMeta(BaseModel):
    name: str
    description: str


class SkillDetail(BaseModel):
    id: str
    name: str
    description: str
    content: str
    org_display_name: str | None = None
    org_is_mine: bool = False
    version: str | None = None
    release: str | None = None
    latest: str | None = None
    owner_user_id: str | None = None
    is_preset: bool = False
    is_owner: bool | None = None
    is_installed: bool | None = None
    preinstalled: bool = False
    uninstall_disabled: bool = False


class SkillInfo(BaseModel):
    id: str
    name: str
    description: str
    content: str
    path: Path
    version: str | None = None
    created_at: str | None = None
    preinstalled: bool = False
    uninstall_disabled: bool = False
    # True if the skill has a tools.py alongside SKILL.md.
    # Used by clients (e.g. blade-agent) to gate UI that only makes sense for
    # skills with code-tool support (per-skill env injection, etc.).
    has_tools: bool = False

    model_config = {"arbitrary_types_allowed": True}


class SearchResult(BaseModel):
    id: str
    name: str
    description: str
    score: float
    type: str = "skill"
    health_status: str | None = None


class SearchResponse(BaseModel):
    results: list[SearchResult]
    total: int


class SkillSummary(BaseModel):
    id: str
    name: str
    description: str
    org_display_name: str | None = None
    org_is_mine: bool = False
    created_at: str | None = None
    is_owner: bool | None = None
    is_installed: bool | None = None
    owner_user_id: str | None = None
    is_preset: bool = False
    preinstalled: bool = False
    uninstall_disabled: bool = False
    has_tools: bool = False


# #54: Pagination support
class SkillListResponse(BaseModel):
    skills: list[SkillSummary]
    total: int
    offset: int = 0
    limit: int | None = None


class FileEntry(BaseModel):
    path: str
    size: int
    is_binary: bool


class FileListResponse(BaseModel):
    files: list[FileEntry]


class FileContentResponse(BaseModel):
    path: str
    content: str
    language: str


# --- Version management models ---


class VersionInfo(BaseModel):
    version: str
    created_at: str
    changelog: str | None = None


class SkillMetadata(BaseModel):
    latest: str | None = None
    release: str | None = None
    versions: list[VersionInfo] = []
    # Full skill id (`org/name`) this skill was forked from, if any.
    # Set once at fork time, persisted in metadata.json. Used to skip similarity
    # check on save/release since forks are intentional derivatives.
    forked_from: str | None = None


class UploadResponse(BaseModel):
    id: str
    version: str
    message: str


class SetReleaseRequest(BaseModel):
    version: str


class VersionListResponse(BaseModel):
    versions: list[VersionInfo]
    latest: str | None
    release: str | None
