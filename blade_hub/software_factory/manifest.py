"""`manifest.json` 的 schema、校验与规范化。

对外响应模型也在这里——两者必须是同一套定义。历史教训：上传时只检查了 `title` 非空，
于是形状非法的 manifest 也能建仓成功并返回 201，但列表和详情都会在 `model_validate`
处失败，产出一个「既列不出、又打不开、还占着 slug」的僵尸仓库。所以 `parse_upload()`
按**完整的响应模型**校验，不合格就 400，绝不落地。

必填字段给明确类型，选填一律带默认值、缺失不报错——前端据此优雅降级（没填的整块
隐藏）。`extra="ignore"` 让 manifest 可以向前扩展。
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Annotated, ClassVar

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    model_validator,
)

from . import MANIFEST_FILENAME, is_servable_media

# 单个 manifest.json 的大小上限。正常就几 KB；不设闸的话，一个畸形模板能让我们把
# 上百 MB 解析成 dict 并长期驻留在缓存里。
MAX_MANIFEST_BYTES = 1024 * 1024

# 每个字段自己的闸。上面那道 1MB 只管**一次解析**有多大，管不住**留下多少**：摘要会被
# 投影后放进缓存（64 条），作者直接推一份合法但把 tags 灌成几万条、summary 写满 1MB 的
# manifest，就能在 worker 里留下几百 MB 常驻对象。字段级上限让"合法"本身有边界。
# 正常模板离这些数字很远——真撞上就是异常内容，宁可不列出来（与 schema 不合格同样处理）。
_Line = Annotated[str, StringConstraints(max_length=200)]
_Text = Annotated[str, StringConstraints(max_length=2000)]
_MAX_ITEMS = 50


class ManifestError(ValueError):
    """manifest 不合法——路由层映射成 400，附带具体原因。"""


class _Base(BaseModel):
    model_config = ConfigDict(extra="ignore")


class Category(_Base):
    id: _Line = "custom"
    label: _Line = "自定义"


class Badge(_Base):
    text: _Line | None = None
    color: _Line | None = None


class Meta(_Base):
    stack: list[_Line] = Field(default_factory=list, max_length=_MAX_ITEMS)
    fit: list[_Line] = Field(default_factory=list, max_length=_MAX_ITEMS)
    tags: list[_Line] = Field(default_factory=list, max_length=_MAX_ITEMS)
    difficulty: _Line | None = None
    estimated_minutes: int | None = None
    author: _Line | None = None
    updated_at: _Line | None = None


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


class _LiftStr(_Base):
    """manifest 里写成裸字符串时升级成对象，填进 LIFT_FIELD。

    `["第一步", "第二步"]` 这种简写在实际模板里很常见，不该让整个详情页因为一处简写
    就校验失败（前端会静默退化成"没有任何素材"）。
    """

    LIFT_FIELD: ClassVar[str]

    @model_validator(mode="before")
    @classmethod
    def _lift(cls, value: object) -> object:
        return {cls.LIFT_FIELD: value} if isinstance(value, str) else value


class UsageStep(_LiftStr):
    LIFT_FIELD = "title"

    step: int = 0
    title: str = ""
    description: str | None = None


class TemplateAgent(_LiftStr):
    LIFT_FIELD = "name"

    key: str | None = None
    name: str = ""
    role: str | None = None
    description: str | None = None
    default: bool = False


class Output(_LiftStr):
    LIFT_FIELD = "name"

    type: str | None = None
    name: str = ""
    description: str | None = None


class TemplateSummary(_Base):
    """列表卡片所需字段。"""

    schema_version: str = "1.0"
    # id = "<owner>/<slug>"，与 skill 同形。owner / slug / id 由 reader 填，manifest
    # 里写什么都会被覆盖——命名空间是 gitea 的事实，不是作者能声明的。
    id: str = ""
    owner: str = ""
    slug: str = ""
    # 因人而异，绝不进内容缓存（见 reader.viewer_fields）
    is_mine: bool = False
    can_admin: bool = False
    title: _Line = ""
    summary: _Text = ""
    category: Category = Field(default_factory=Category)
    badge: Badge | None = None
    meta: Meta = Field(default_factory=Meta)
    # 封面图的包内相对路径——仅当文件真实存在时才填，缺失则前端回退渐变占位。
    cover: _Line | None = None
    # 列表排序用（越小越靠前）；manifest 可不填，默认沉底、再按标题稳定排序。
    order: int = 999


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


class TemplateListResponse(_Base):
    templates: list[TemplateSummary]
    total: int
    offset: int = 0
    limit: int | None = None


def loads(raw_bytes: bytes) -> dict:
    """字节 → manifest dict。只做解析，不做 schema 校验。"""
    if len(raw_bytes) > MAX_MANIFEST_BYTES:
        raise ManifestError(f"{MANIFEST_FILENAME} 过大（上限 {MAX_MANIFEST_BYTES} 字节）")
    try:
        data = json.loads(raw_bytes.decode("utf-8"))
    except Exception as exc:
        raise ManifestError(f"{MANIFEST_FILENAME} 不是合法的 UTF-8 JSON") from exc
    if not isinstance(data, dict):
        raise ManifestError(f"{MANIFEST_FILENAME} 顶层必须是对象")
    return data


def parse_upload(files: dict[str, bytes]) -> dict:
    """上传包 → 校验通过的 manifest dict。不合格抛 ManifestError（路由映射 400）。

    按**完整的 TemplateDetail** 校验，而不只是 title——只查 title 会放过形状非法的
    manifest，建出既列不出也打不开的僵尸仓库。
    """
    raw_bytes = files.get(MANIFEST_FILENAME)
    if raw_bytes is None:
        raise ManifestError(f"包里缺 {MANIFEST_FILENAME}")
    data = loads(raw_bytes)
    if not str(data.get("title") or "").strip():
        raise ManifestError(f"{MANIFEST_FILENAME} 缺 title")
    try:
        TemplateDetail.model_validate(data)
    except ValidationError as exc:
        first = exc.errors()[0] if exc.errors() else {}
        loc = ".".join(str(p) for p in first.get("loc", ())) or "?"
        raise ManifestError(
            f"{MANIFEST_FILENAME} 不符合模板 schema：{loc} — {first.get('msg', '校验失败')}"
        ) from exc
    return data


def normalize_media(raw: dict, exists: Callable[[str], bool]) -> None:
    """裁掉服务不出去的素材，并回填 summary 用的 cover。就地修改。

    判据是「**存在** 且 **能被 /media 端点服务**」——两个条件缺一不可，而且必须
    与路由用的是同一个（`is_servable_media`）。只判存在的话，作者写一个 .svg 封面
    会被接口如实宣称，前端去请求却拿到 404，界面上是一张裂图——比直接不显示更糟。
    """
    def usable(path: str) -> bool:
        return exists(path) and is_servable_media(path)

    media = raw.get("media")
    cover_path = None
    if isinstance(media, dict):
        cov = media.get("cover")
        if isinstance(cov, dict):
            p = cov.get("path")
            if isinstance(p, str) and usable(p):
                cover_path = p
            else:
                media.pop("cover", None)
        video = media.get("demo_video")
        if isinstance(video, dict):
            p = video.get("path")
            if not (isinstance(p, str) and usable(p)):
                media.pop("demo_video", None)
            elif video.get("poster") and not (
                isinstance(video.get("poster"), str) and usable(video["poster"])
            ):
                video.pop("poster", None)
        shots = media.get("screenshots")
        if isinstance(shots, list):
            media["screenshots"] = [
                s for s in shots
                if isinstance(s, dict) and isinstance(s.get("path"), str) and usable(s["path"])
            ]
    raw["cover"] = cover_path
