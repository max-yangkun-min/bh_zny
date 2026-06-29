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


class SolutionHealthCheck(BaseModel):
    """deploy/meta.yaml 的 health_check 块——部署后 blade-os 据此探活。"""

    type: str = "http"  # http | tcp | command
    target: str
    expected_status: int = 200
    interval_seconds: int = 10
    timeout_seconds: int = 5
    retries: int = 3
    start_period_seconds: int = 30


class SolutionDeployMeta(BaseModel):
    """deploy/meta.yaml——是否需要真正部署 + 探活方式（schema 见 docs/解决方案schema.md §6）。"""

    install_required: bool = False
    compose_file: str = "docker-compose.yaml"
    service_url: str | None = None
    health_check: SolutionHealthCheck | None = None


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
    deploy: SolutionDeployMeta | None = None  # deploy/meta.yaml 解析结果（无则 None）
    type: str = "embedded"  # solution.yaml 的 type:embedded(内嵌,用平台页面)|custom(自定义,自带前端)
    logo_path: str | None = None  # 仓库内 logo 文件相对路径(根 logo.* 或 logo/ 目录;无则 None)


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
    install_required: bool = False  # deploy/meta.yaml install_required
    installed: bool = False  # 当前用户是否已收藏（star）
    install_count: int = 0  # = Gitea stars_count（star==安装），卡片「安装量」读这个
    # 部署管理态:draft(未上线)|starting|running|error;由 blade-os 实时给出。
    deploy_status: str | None = None
    service_url: str | None = None
    type: str = "embedded"  # solution.yaml 的 type:embedded(内嵌)|custom(自定义)
    logo_path: str | None = None  # 有 logo 时前端用 /logo 接口取图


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
    deploy: SolutionDeployMeta | None = None
    installed: bool = False
    install_count: int = 0  # = Gitea stars_count（star==安装），「安装量」
    is_owner: bool = False  # 当前用户对该方案仓库有 admin 权限(owner)——删除/下载才放行
    deployment: "SolutionDeploymentStatus | None" = None  # 实时部署状态(由 blade-os 给)
    type: str = "embedded"  # solution.yaml 的 type:embedded(内嵌)|custom(自定义)
    logo_path: str | None = None


class SolutionDeploymentStatus(BaseModel):
    """blade-os 侧托管服务的实时状态投影(spec 260623 的 ManagedService)。

    ``status`` 取 blade-os 管理态;``draft`` 表示尚未在 blade-os 部署过。
    """

    status: str = "draft"  # draft|pending|pulling|creating|probing|running|stopping|stopped|tearing_down|error
    service_url: str | None = None
    last_error: str | None = None
    blade_os_id: str | None = None


class SolutionUploadResponse(BaseModel):
    id: str
    message: str


# deployment 是 SolutionDetail 之后定义的前向引用,显式 rebuild 解析。
SolutionDetail.model_rebuild()
