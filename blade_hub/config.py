"""应用配置——env 通过 `BLADE_HUB_` 前缀注入。

Skill 内容和版本委托 Gitea，目录及权限投影维护在 BH 数据库。
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Annotated

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode

from .endpoints import optional_service_url

logger = logging.getLogger(__name__)


class Settings(BaseSettings):
    model_config = {
        "env_prefix": "BLADE_HUB_",
        "env_file": ".env",
        "env_file_encoding": "utf-8",
        "extra": "ignore",
    }

    # ---- 服务端口 ----
    port: int = 8010
    host: str = "0.0.0.0"

    # ---- 前端静态目录 ----
    # 留空 = 仓库里的 web/dist。镜像同时带默认前端 web/dist 与低版本浏览器前端 web/dist-legacy
    # （VITE_LEGACY_BROWSERS=1 构建，见 docs/legacy-browser-build.md），部署时设
    # BLADE_HUB_WEB_DIST_DIR=/app/web/dist-legacy 即切换，不另出镜像。
    web_dist_dir: str = ""

    # ---- 前端 CORS ----
    cors_origins: Annotated[list[str], NoDecode] = [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ]
    enable_api_docs: bool = Field(default=False, validation_alias="BLADE_ENABLE_API_DOCS")

    # ---- 文件读取上限（影响单文件下载/展示） ----
    max_file_read_bytes: int = 3 * 1024 * 1024  # 3 MB

    # ---- 插件 / 工作流 / Hook 注册表的文件包目录（元数据在 resources DB）----
    registry_data_dir: str = "./data/registry"

    # ---- Auth ----
    auth_db_path: str = "./data/auth.db"

    # ---- Resources DB ----
    # 用户私有 resource（datasource / tool / knowledge_base / agent...）的
    # 元数据 + 凭据存储，SQLModel + aiosqlite。和 auth_db_path 分文件，
    # 避免裸 sqlite3 与 async sqlalchemy 在同一文件上抢锁/连接管理。
    resources_db_path: str = "./data/resources.db"

    # ---- 统一 DATABASE_URL（迁移 PG 用）----
    # 配了就作为 auth + resources 的 engine URL，压过 resources_db_path / auth_db_path。
    # 当前支持：sqlite:///...（与默认等价）、postgresql://...（+asyncpg 自动补全）。
    # 达梦（dm+dmPython://）尚未适配：dmPython 是同步驱动、不能喂 async engine，且
    # skill_stats 的 UPSERT 目前只分 PG/SQLite——留到 Phase 5 专门适配，勿在生产直填。
    # 留空则回退 sqlite 文件，老部署零改动。
    database_url: str = ""

    def resources_db_url_or_path(self) -> str:
        """resources engine 的 URL/路径来源：优先 database_url，否则老 sqlite 文件。"""
        return self.database_url.strip() or self.resources_db_path

    def external_db(self) -> bool:
        """是否是非 SQLite 的外部库（PG 等）。为真才走 Alembic、跳过 SQLite 专属的
        数据代号/降级/裸 sqlite3 legacy 迁移机制。

        注意判据是"方言非 sqlite"而非"URL 非空"：`database_url=sqlite:///...` 仍是
        SQLite 存储，那些安全机制必须保留，不能因为配了 URL 就误关。"""
        url = self.database_url.strip()
        return bool(url) and not url.startswith("sqlite")
    # OAuth 配置统一由 blade-auth-client 从 YAML 读取；env 变量名跟 SDK 约定保持
    # 一致（``OAUTH_CONFIG_YAML_PATH``，无 BLADE_HUB_ 前缀）。
    oauth_config_yaml_path: str = Field(
        default="./configs/oauth_config.yaml",
        alias="OAUTH_CONFIG_YAML_PATH",
    )

    # ---- Gitea 后端 ----
    # Skill 内容、版本、组织、用户 star 由外部 Gitea 管理。
    # 地址走内部投影 BLADE_SERVICE_GITEA_URL（见 endpoints.py），这里只留凭据。
    gitea_admin_token: str = ""  # 用于建用户、签 PAT、bootstrap 预置 org/repo
    # provisioning 跑在认证热路径，Gitea 不可达时不应卡住每个请求 30s
    gitea_http_timeout: float = 10.0
    skill_catalog_enabled: bool = True
    skill_catalog_interval: float = Field(default=300.0, gt=0)
    # 加密用户 PAT 时使用的 Fernet 密钥（44 字符 base64）；
    # 用 `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"` 生成。
    pat_encryption_key: str = ""
    # 预置 org / skill 的 YAML 清单路径；缺省时启动 bootstrap 跳过。
    presets_yaml_path: str = "./configs/presets.yaml"

    # ---- 委托给 Blade OAuth(bo) 经纪人取 Gitea PAT ----
    # 内部投影里有 oauth 地址、且配了密钥 → provisioning 不再自己建号签 PAT，而是带 sub + 内部密钥调 bo 的
    # POST /api/v1/internal/gitea/pat 取该用户的 Gitea 账号 + PAT（由 bo 统一管理）。
    # 留空则维持本地自建逻辑（需 gitea_admin_token）。
    bo_internal_secret: str = ""

    def delegate_pat_to_bo(self) -> bool:
        return bool(optional_service_url("oauth") and self.bo_internal_secret.strip())

    # ---- 整机 license 校验门 ----
    # 每个已认证请求校验 bo 的证书状态（invalid → 403），同时用于读取 OAuth 托管的
    # Hub Logo（OAuth 侧需为同一把 key 配 license:read + asset:read）。地址取内部投影的 oauth；
    # 地址与 token 任一为空 → 门不启用（fail-open，local/dev 一致）。
    license_service_token: str = ""

    # ---- bo 目录接口（auth/bo_directory.py）----
    # 同一把 license_service_token，OAuth 侧再加 memberships:read；按用户缓存这么多秒。
    bo_directory_cache_ttl: float = 60.0
    # 生命周期对账（skill_lifecycle）：多久问一次 bo「登记了公司 skill 的人还在不在」、清解散的 Team。0 = 关
    skill_lifecycle_interval: float = 600.0
    # 删除进归档区保留几天，期间可恢复；0 = 不归档、删除即真删（老行为）
    skill_archive_days: float = 30.0
    # 多久扫一次归档区：到期的真删，做到一半的（归档 / 恢复中断）续完。0 = 关
    skill_archive_interval: float = 3600.0
    # 清读不到的 star（让安装计数准确）：多久跑一轮，0 = 关（默认关）
    star_cleanup_interval: float = 0.0
    star_cleanup_batch: int = 100  # 每轮最多看多少个仓库，下一轮接着往后
    star_cleanup_delay: float = 0.2  # 每次 Gitea 调用之间歇多久（秒），别压垮 Gitea

    def license_base_url(self) -> str:
        return optional_service_url("oauth") or ""

    # ---- Blade OS 部署集成（解决方案"上线/部署"调 os 能力） ----
    # 内部投影里有 os 地址才开放 solution 的部署端点;部署时调 blade-os
    # POST /api/v1/services/managed{kind:deployment},由 blade-os 回拉归档起 compose。
    blade_os_service_token: str = ""  # blade-os 的 service token(Bearer)
    blade_os_http_timeout: float = 15.0

    def blade_os_enabled(self) -> bool:
        return bool(optional_service_url("os"))

    # ---- 知识库（docs/knowledge-base-design.md） ----
    # 独立 SQLite 文件：元数据 + FTS5 同库同事务。主库走 PG 时 kb 仍是本地 sqlite（FTS5 只在 sqlite 里）。
    kb_db_path: str = "./data/kb.db"
    # 源文件目录：上传件索引完**保留**（预览、重建索引、从源刷新都靠它），按 <kb_id>/ 分目录。
    kb_files_dir: str = "./data/kb_files"
    # 源文件配额（按上传者名下所有库累计，MB；0 = 不限）。管理员按 bo 的 is_admin 声明用另一档。
    kb_user_quota_mb: int = 1024
    # 外部引擎：平台侧异步解析的巡检间隔 / 超时（秒）
    kb_external_sweep_interval: float = 5.0
    kb_external_index_timeout: int = 7200
    kb_admin_quota_mb: int = 5120
    # ---- 本地模式 ----
    # gitea 内部地址未配时 fallback 到本地文件夹后端——一个 root 下挂
    # `skills/<id>/SKILL.md` 与 `solutions/<id>/solution.yaml`。无鉴权、无版本、
    # 无 star/team/release/diff/fork，敏捷开发临时调试用。
    local_data_path: str = "./data/local"

    # ---- 软件工厂模板（gitea-native） ----
    # 模板作为 gitea repo 存在专用 org 下（repo 名 template--<slug>），由运维/作者直接
    # 推到 gitea，BH 只读展示 + 下载。仅 gitea 模式提供（本地模式不带软件工厂）。
    software_factory_org: str = "software-factory"

    def runtime_mode(self) -> str:
        """`gitea` 或 `local`——Gitea 内部地址配了就是 gitea，否则 local。"""
        return "gitea" if optional_service_url("gitea") else "local"

    @field_validator("enable_api_docs", mode="before")
    @classmethod
    def _parse_enable_api_docs(cls, value):
        if isinstance(value, str):
            return value.strip().lower() == "true"
        return value

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _parse_origin_lists(cls, value):
        if value is None:
            return []
        if isinstance(value, list):
            return [str(item).rstrip("/") for item in value if str(item).strip()]
        if isinstance(value, str):
            raw = value.strip()
            if not raw:
                return []
            if raw.startswith("["):
                parsed = json.loads(raw)
                if not isinstance(parsed, list):
                    raise ValueError("Origin list JSON must decode to a list")
                return [str(item).rstrip("/") for item in parsed if str(item).strip()]
            return [item.strip().rstrip("/") for item in raw.split(",") if item.strip()]
        return value

    def auth_enabled(self) -> bool:
        # local mode 永远不开 auth——即使运维忘删 oauth yaml 也不应该有副作用，
        # 跟 auth/routes.py 的"local mode 强制无鉴权"语义对齐。
        if self.runtime_mode() == "local":
            return False
        return Path(self.oauth_config_yaml_path).is_file()

    @model_validator(mode="after")
    def _warn_legacy_address_vars(self):
        """旧地址变量已全部让位给服务表（BLADE_SERVICE_*_URL / endpoints.json）。

        不做回退——只配旧变量的部署升级后相关功能会静默隐藏或 503。启动时把它们点名
        警告，把静默失败变成可诊断。"""
        import os

        legacy = {
            "BLADE_HUB_GITEA_BASE_URL": "BLADE_SERVICE_GITEA_URL",
            "BLADE_HUB_BO_INTERNAL_URL": "BLADE_SERVICE_OAUTH_URL",
            "BLADE_HUB_LICENSE_URL": "BLADE_SERVICE_OAUTH_URL",
            "BLADE_HUB_BLADE_OS_BASE_URL": "BLADE_SERVICE_OS_URL",
            "BLADE_HUB_SELF_PUBLIC_BASE_URL": "BLADE_SERVICE_HUB_URL",
            "BLADE_HUB_BLADE_AGENT_URL": "endpoints.json 的 services.agent",
            "BLADE_HUB_BLADE_OS_PUBLIC_BASE_URL": "endpoints.json 的 services.os",
            "SKILL_REGISTRY_BLADE_AGENT_BASE_URL": "endpoints.json 的 services.agent",
        }
        env_file_keys: set[str] = set()
        # extra='ignore' 把 .env 里的旧 key 静默丢弃、且不写进 os.environ——单查
        # os.environ 会漏掉把旧变量留在 .env(而非 export)的部署，所以补查 env_file。
        try:
            raw_env = Path(self.model_config.get("env_file") or ".env").read_text(
                encoding="utf-8"
            )
        except OSError:
            raw_env = ""
        for raw in raw_env.splitlines():
            line = raw.strip()
            if line and not line.startswith("#") and "=" in line:
                env_file_keys.add(line.split("=", 1)[0].strip().upper())

        stale = [
            f"{old} → {new}"
            for old, new in legacy.items()
            if os.environ.get(old) or old in env_file_keys
        ]
        if stale:
            logger.warning(
                "检测到已废弃的地址变量，它们不再生效；请改配服务表：%s。"
                "内部地址走 BLADE_SERVICE_*_URL，用户可见地址走部署器渲染的 "
                "endpoints.json（容器内 /etc/blade/endpoints.json）。",
                "；".join(stale),
            )
        return self

settings = Settings()
