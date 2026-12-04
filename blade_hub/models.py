"""HTTP 响应模型——刻意保持与重构前一致的字段，前端无需改字段名。

注意：SkillInfo / SkillMetadata / UploadResponse / SetReleaseRequest 这些
被旧文件系统/上传流程消费的模型已删除——存储/版本管理迁到 Gitea 之后不再需要。
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from .showcase import SkillShowcase


class SkillSource(BaseModel):
    id: str
    display_name: str


class SkillDetail(BaseModel):
    showcase: SkillShowcase | None = None
    forked_from: SkillSource | None = None
    id: str
    name: str  # 对外 slug（拼音）——仅路由/标识用，不作主展示
    display_name: str = ""  # 中文展示名（= repo.description 首行）；详情页标题用它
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
    has_flow: bool = False  # flows/main.yaml 存在 = 主体是固定流程（⚡）；topic 或文件二者其一为真
    flow_steps: list[dict] | None = None  # flows/main.yaml 的只读步骤树（详情页「流程」页签）；无流程或不合法为 None
    category: str | None = None  # skill 分类（中文自由文本，存 Gitea repo website）
    can_manage: bool = False  # 当前用户能否管理此 skill（改分类/发版等），按 Gitea 权限判
    can_share: bool = False  # 能否打开点对点分享弹窗（需 repo admin；公司名下的 skill 只在有存量分享时为真）
    can_add_share: bool = False  # 能否新增点对点分享（公司名下的 skill 恒为 False，只能撤回存量）
    can_manage_scopes: bool = False  # 当前用户能否把它分享到 Team / 公司（公司名下的 skill 且我是 owner）
    owner_recorded: bool = False  # 公司 skill：skill_owners 里有登记（is_owner 没登记时退回 admin 位，不算数）
    can_transfer: bool = False  # 能否转让 owner：owner，或本公司的组织管理员代行
    admin_view: bool = False  # 组织管理员靠 admin token 才读到的（没分享给他）：装 / fork 用他自己的 PAT 会失败，前端别亮
    # 能否删除。公司 skill 只有登记的 owner / 组织管理员能删——转让后原 owner 还有可写权限，
    # can_manage 仍为真，不能拿它亮删除按钮。None = 沿用 can_manage（个人空间等）
    can_delete: bool | None = None
    can_set_preinstalled: bool = False  # 平台管理员 + 精选 org：可开关「预装」
    # 我对它是哪一档：owner（能删、能改分享范围、能转让）/ write（分享给我可写：能改、能发新版本）
    # / read。只描述关系，具体按钮仍按上面各 can_* 判
    access_level: Literal["owner", "write", "read"] | None = None
    updated_at: str | None = None  # Gitea repo 最后更新时间（详情页「更新 X 天前」用）
    install_count: int = 0  # = Gitea stars_count（star==安装），图里「安装数」读这个
    call_count: int = 0  # 累计调用量（getcontent 命中数），路由层填


ShareSource = Literal["company", "team", "direct"]


class SearchResult(BaseModel):
    id: str  # org/拼音slug——稳定 ID，供精确搜 / 安装路由用
    name: str  # 拼音 slug（= id 去掉 org 前缀）
    display_name: str = ""  # 中文展示名（= repo.description 首行）；ba/前端主展示用它
    description: str  # 一句话简介（= repo.description 第二行起）；无简介时回退为中文名，不留空
    score: float
    share_sources: list[ShareSource] = Field(default_factory=list)
    is_owner: bool | None = None
    type: str = "skill"
    health_status: str | None = None
    org_display_name: str | None = None
    org_is_mine: bool = False
    is_installed: bool | None = None
    is_preset: bool = False
    preinstalled: bool = False
    uninstall_disabled: bool = False
    has_flow: bool = False  # 主体是固定流程（⚡）
    category: str | None = None
    install_count: int = 0
    call_count: int = 0


class SkillCatalogFacets(BaseModel):
    categories: list[str]
    has_uncategorized: bool


class SearchResponse(BaseModel):
    results: list[SearchResult]
    total: int
    facets: SkillCatalogFacets | None = Field(default=None, exclude_if=lambda value: value is None)


class SkillSummary(BaseModel):
    recent_call_count: int = 0
    forked_from: SkillSource | None = None
    id: str
    name: str  # 对外 slug（拼音）——仅路由/标识用，不作主展示
    display_name: str = ""  # 中文展示名（= repo.description 约定），列表标题用它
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
    has_flow: bool = False  # flows/main.yaml 存在 = 主体是固定流程（⚡）；列表只看 has-flow topic
    category: str | None = None  # skill 分类（中文自由文本，存 Gitea repo website）
    share_sources: list[ShareSource] = Field(default_factory=list)  # 当前用户通过哪些分享范围可见，可同时属于多个
    shared_by: str | None = None  # 非空 = 别人点对点分享给我的，值为分享者 bh 用户名
    updated_at: str | None = None  # Gitea repo 最后更新时间（卡片「更新 X 天前」用）
    install_count: int = 0  # = Gitea stars_count（star==安装），卡片「安装数」读这个
    call_count: int = 0  # 累计调用量（getcontent 命中数），路由层填


class SkillListResponse(BaseModel):
    skills: list[SkillSummary]
    total: int
    offset: int = 0
    limit: int | None = None
    facets: SkillCatalogFacets | None = Field(default=None, exclude_if=lambda value: value is None)


class FileEntry(BaseModel):
    path: str
    size: int
    is_binary: bool


class FileListResponse(BaseModel):
    files: list[FileEntry]
    truncated: bool = False  # 文件/目录数超过上限时设 true，提示客户端展示不全


class DirEntry(BaseModel):
    """文件树「单层」条目——目录或文件。懒加载文件树用，点开哪层才拉哪层。"""

    name: str
    path: str
    type: str  # "dir" | "file"
    size: int = 0
    is_binary: bool = False


class DirListResponse(BaseModel):
    entries: list[DirEntry]


class FileContentResponse(BaseModel):
    path: str
    content: str
    language: str


class VersionInfo(BaseModel):
    version: str
    created_at: str
    changelog: str | None = None


class VersionListResponse(BaseModel):
    versions: list[VersionInfo]
    latest: str | None
    release: str | None


class UploadResponse(BaseModel):
    id: str
    version: str
    message: str


class DiffEntry(BaseModel):
    path: str
    status: str  # added / modified / deleted


class VersionDiffResponse(BaseModel):
    base: str
    head: str
    files: list[DiffEntry]
