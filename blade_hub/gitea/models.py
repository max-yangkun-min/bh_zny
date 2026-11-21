"""Gitea API 响应的 Pydantic 模型。

只保留应用真正使用的字段，未列出的字段忽略（model_config 允许 extra）。
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class _GiteaModel(BaseModel):
    model_config = ConfigDict(extra="ignore")


class GiteaOrg(_GiteaModel):
    id: int
    username: str = Field(..., alias="username")  # Gitea: organization 的"用户名"即 org name
    full_name: str = ""
    description: str = ""
    avatar_url: str = ""
    visibility: str = "public"  # public / limited / private


class GiteaUser(_GiteaModel):
    id: int
    login: str
    full_name: str = ""
    email: str = ""
    avatar_url: str = ""
    is_admin: bool = False


class GiteaPermissions(_GiteaModel):
    """repo 响应里相对当前 token 的权限。匿名/admin token 下是该 token 的权限。"""

    admin: bool = False
    push: bool = False
    pull: bool = False


class GiteaRepo(_GiteaModel):
    id: int
    name: str
    full_name: str  # "{owner}/{name}"
    description: str = ""
    private: bool = False
    internal: bool = False  # public repo in a non-public organization
    fork: bool = False
    archived: bool = False
    default_branch: str = "main"
    html_url: str = ""
    clone_url: str = ""
    website: str = ""  # 挪用作 skill 分类（中文自由文本，见 docs §12.1 hack）
    stars_count: int = 0
    updated_at: datetime | None = None
    created_at: datetime | None = None
    owner: GiteaUser | GiteaOrg | None = None
    parent: "GiteaRepo | None" = None  # fork 来源
    permissions: GiteaPermissions | None = None
    # repo 列表端点（/orgs/{o}/repos、/user/repos 等）本来就带 topics，接住它就能
    # 省掉列表页逐条回捞的那次请求（见 service.topics_for_listing）。用 None 而非 []
    # 区分「这个端点没返回」和「真的没有 topic」——前者必须回退去捞，后者不必。
    topics: list[str] | None = None

    @property
    def can_manage(self) -> bool:
        """当前 token 能否管理此 repo 元数据（写权限）。

        用 Gitea 真实权限（push/admin）判，而非 namespace owner——org 化之后
        org owner 的用户名 ≠ org slug，namespace 判断会漏掉 org 维护者。
        permissions 缺省（部分列表端点不返回）时保守按 False。
        """
        p = self.permissions
        return bool(p and (p.admin or p.push))

    @property
    def owner_login(self) -> str:
        """统一拿 owner 名字——user 走 login，org 走 username，缺省回退 full_name。

        Gitea 在不同端点对 owner 的字段名不一致（/repos 用 login，/orgs 用 username）；
        Pydantic union 解析后我们已经知道是哪种实例，这里集中处理。
        """
        owner = self.owner
        if owner is not None:
            login = getattr(owner, "login", None)
            if login:
                return login
            username = getattr(owner, "username", None)
            if username:
                return username
        # 最后回退：从 full_name 切出来——repo response 必带 full_name
        if "/" in self.full_name:
            return self.full_name.split("/", 1)[0]
        return ""

    @property
    def owner_display_name(self) -> str:
        """owner 的展示名（org full_name 可中文）；空则回退 login。"""
        owner = self.owner
        if owner is not None:
            fn = getattr(owner, "full_name", None)
            if fn:
                return fn
        return self.owner_login


class GiteaRelease(_GiteaModel):
    id: int
    tag_name: str
    name: str = ""
    body: str = ""
    draft: bool = False
    prerelease: bool = False
    target_commitish: str = "main"
    created_at: datetime | None = None
    published_at: datetime | None = None
    tarball_url: str = ""
    zipball_url: str = ""
    # Gitea 没有显式的 is_latest 字段——"最新 release"是查询时计算出来的
    # （非 prerelease + 非 draft + 时间最近）。这里不维护此布尔位。


class GiteaContent(_GiteaModel):
    """`/repos/{owner}/{repo}/contents/{path}` 返回结构。

    既可表示文件也可表示目录。type ∈ {file, dir, symlink, submodule}。
    """

    name: str
    path: str
    sha: str = ""
    size: int = 0
    type: str = "file"
    encoding: str | None = None
    content: str | None = None  # base64; 仅 file 且 path 指向单文件时存在
    download_url: str | None = None
    html_url: str | None = None


# 解决 GiteaRepo.parent 的自引用
GiteaRepo.model_rebuild()
