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


class SkillInfo(BaseModel):
    id: str
    name: str
    description: str
    content: str
    path: Path

    model_config = {"arbitrary_types_allowed": True}


class SearchResult(BaseModel):
    id: str
    name: str
    description: str
    score: float


class SearchResponse(BaseModel):
    results: list[SearchResult]
    total: int


class SkillSummary(BaseModel):
    id: str
    name: str
    description: str


class SkillListResponse(BaseModel):
    skills: list[SkillSummary]
    total: int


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
