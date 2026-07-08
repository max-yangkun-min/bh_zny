"""软件工厂模板的 Pydantic schema——对齐 manifest.json 规范。

列表页只需要摘要（TemplateSummary）；详情页返回完整 manifest（TemplateDetail）。
必填字段给出明确类型，选填字段一律带默认值，缺失不报错——前端据此做优雅降级
（没填的整块隐藏，不影响界面美观）。extra 字段忽略，方便 manifest 向前扩展。
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class _Base(BaseModel):
    # 忽略 manifest 里前端 / 后端暂时用不到的额外字段，保持向前兼容。
    model_config = ConfigDict(extra="ignore")


class Category(_Base):
    id: str = "custom"
    label: str = "自定义"


class Badge(_Base):
    text: str | None = None
    color: str | None = None


class Meta(_Base):
    stack: list[str] = Field(default_factory=list)
    fit: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    difficulty: str | None = None
    estimated_minutes: int | None = None
    author: str | None = None
    updated_at: str | None = None


class CoverImage(_Base):
    path: str | None = None
    alt: str | None = None


class DemoVideo(_Base):
    path: str | None = None
    mime_type: str | None = None
    size_bytes: int | None = None
    duration_seconds: int | None = None
    poster: str | None = None
    title: str | None = None
    description: str | None = None


class Screenshot(_Base):
    path: str | None = None
    title: str | None = None


class Media(_Base):
    cover: CoverImage | None = None
    demo_video: DemoVideo | None = None
    screenshots: list[Screenshot] = Field(default_factory=list)


class UsageStep(_Base):
    step: int = 0
    title: str = ""
    description: str | None = None


class TemplateAgent(_Base):
    key: str | None = None
    name: str = ""
    role: str | None = None
    description: str | None = None
    default: bool = False


class Output(_Base):
    type: str | None = None
    name: str = ""
    description: str | None = None


class TemplateSummary(_Base):
    """列表页卡片所需字段。"""

    schema_version: str = "1.0"
    id: str = ""
    slug: str = ""
    title: str = ""
    summary: str = ""
    category: Category = Field(default_factory=Category)
    badge: Badge | None = None
    meta: Meta = Field(default_factory=Meta)
    # 封面图的包内相对路径——仅当文件真实存在时由 scanner 填入，卡片据此显示真图，
    # 缺失则前端回退渐变占位。
    cover: str | None = None
    # 列表排序用（越小越靠前）；manifest 可不填，默认沉底、再按标题稳定排序。
    order: int = 999


class TemplateListResponse(_Base):
    templates: list[TemplateSummary]
    total: int
    offset: int = 0
    limit: int | None = None


class TemplateDetail(TemplateSummary):
    """详情页完整 manifest。"""

    description: str = ""
    media: Media = Field(default_factory=Media)
    included: list[str] = Field(default_factory=list)
    usage_steps: list[UsageStep] = Field(default_factory=list)
    creation: dict | None = None
    capabilities: list[str] = Field(default_factory=list)
    agents: list[TemplateAgent] = Field(default_factory=list)
    outputs: list[Output] = Field(default_factory=list)
