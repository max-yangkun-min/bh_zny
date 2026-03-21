from enum import Enum
from pathlib import Path

from pydantic import BaseModel


class SkillMeta(BaseModel):
    name: str
    description: str


class SkillType(str, Enum):
    ATOMIC = "atomic"
    COMPOSITE = "composite"


class SkillDetail(BaseModel):
    id: str
    name: str
    description: str
    content: str
    version: str | None = None
    release: str | None = None
    latest: str | None = None
    type: SkillType = SkillType.ATOMIC
    context: str | None = None


class SkillInfo(BaseModel):
    id: str
    name: str
    description: str
    content: str
    path: Path
    version: str | None = None
    created_at: str | None = None
    type: SkillType = SkillType.ATOMIC
    context: str | None = None

    model_config = {"arbitrary_types_allowed": True}


class SearchResult(BaseModel):
    id: str
    name: str
    description: str
    score: float
    type: SkillType = SkillType.ATOMIC
    context: str | None = None


class SearchResponse(BaseModel):
    results: list[SearchResult]
    total: int


class SkillSummary(BaseModel):
    id: str
    name: str
    description: str
    created_at: str | None = None
    type: SkillType = SkillType.ATOMIC
    context: str | None = None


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


class UploadResponse(BaseModel):
    id: str
    version: str
    message: str


class CompositeSkillCreate(BaseModel):
    content: str
    name: str | None = None
    description: str | None = None


class SetReleaseRequest(BaseModel):
    version: str


class VersionListResponse(BaseModel):
    versions: list[VersionInfo]
    latest: str | None
    release: str | None


class McpEndpoint(BaseModel):
    skill_id: str
    url: str
    status: str
    tool_count: int
    tool_names: list[str]
    error: str | None = None


class McpEndpointListResponse(BaseModel):
    endpoints: list[McpEndpoint]


class McpLogEntry(BaseModel):
    skill_id: str
    tool_name: str
    arguments_summary: str
    result_summary: str
    timestamp: str
    duration_ms: float
    success: bool


class McpLogListResponse(BaseModel):
    logs: list[McpLogEntry]
