"""应用配置——env 通过 `BLADE_HUB_` 前缀注入。

重构后字段大幅精简：skill 存储/搜索/版本/资源全部委托 Gitea，本进程不再维护
文件系统索引、embedding、watchdog、resource handlers。
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Annotated

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode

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

    # ---- 前端 CORS ----
    cors_origins: Annotated[list[str], NoDecode] = [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ]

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
    # 所有 skill 内容、版本、组织、用户 star 全部委托给外部 Gitea 实例。
    # 应用本身只做"业务编排 + 鉴权代理"，无本地文件系统/索引/版本表。
    gitea_base_url: str = ""  # 例: http://gitea.internal:3000
    gitea_admin_token: str = ""  # 用于建用户、签 PAT、bootstrap 预置 org/repo
    # provisioning 跑在认证热路径，Gitea 不可达时不应卡住每个请求 30s
    gitea_http_timeout: float = 10.0
    # 加密用户 PAT 时使用的 Fernet 密钥（44 字符 base64）；
    # 用 `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"` 生成。
    pat_encryption_key: str = ""
    # 预置 org / skill 的 YAML 清单路径；缺省时启动 bootstrap 跳过。
    presets_yaml_path: str = "./configs/presets.yaml"

    # ---- 前端运行时配置（经 /api/runtime 下发，前端不再 build 时烤）----
    # blade-agent 站点地址（裸 origin，含 scheme/host，可带反代子路径如 /agent，但**别带
    # /chat、/studio 等具体路由**——那些由代码派生），浏览器可达。
    # 配了才显示相关入口，由代码派生三条 path：
    #   技能编辑     {base}/studio/skill-editor?skill_id=org/name
    #   方案对话     {base}/open-solution?id=org/name      （界面+skill 假上线外链）
    #   资源 AI 辅助  {base}/chat?mode=embed&intent=...      （详情页内嵌聊天 iframe）
    # 留空则上述入口全部隐藏。每套部署各自配 env BLADE_HUB_BLADE_AGENT_URL，
    # 同一镜像即可对不同 box，不必 build 时写死。
    blade_agent_url: str = ""

    # ---- 委托给 Blade OAuth(bo) 经纪人取 Gitea PAT ----
    # 两者都配了 → provisioning 不再自己建号签 PAT，而是带 sub + 内部密钥调 bo 的
    # POST /api/v1/internal/gitea/pat 取该用户的 Gitea 账号 + PAT（由 bo 统一管理）。
    # 留空则维持本地自建逻辑（需 gitea_admin_token）。
    bo_internal_url: str = ""
    bo_internal_secret: str = ""

    def delegate_pat_to_bo(self) -> bool:
        return bool(self.bo_internal_url.strip() and self.bo_internal_secret.strip())

    # ---- 整机 license 校验门 ----
    # 每个已认证请求校验 bo 的证书状态（invalid → 403）。license_url 留空则回退
    # bo_internal_url。两者与 token 任一为空 → 门不启用（fail-open，local/dev 一致）。
    license_url: str = ""
    license_service_token: str = ""

    def license_base_url(self) -> str:
        return (self.license_url or self.bo_internal_url).strip()

    # ---- Blade OS 部署集成（解决方案"上线/部署"调 os 能力） ----
    # 配了 base_url 才开放 solution 的部署端点;部署时调 blade-os
    # POST /api/v1/services/managed{kind:deployment},由 blade-os 回拉归档起 compose。
    blade_os_base_url: str = ""  # 例: http://blade-os.internal:8000
    blade_os_service_token: str = ""  # blade-os 的 service token(Bearer)
    blade_os_http_timeout: float = 15.0
    # 浏览器可达的 blade-os 地址(给前端「上传镜像」跳转用)。留空则按请求 host
    # 的 hostname + blade_os_base_url 的端口推断(box 风格,跨机器访问免硬编码)。
    blade_os_public_base_url: str = ""
    # blade-os 回拉解决方案归档的地址(它能访问到的本服务公网/内网基址);
    # 留空则部署时回退用请求的 base url。
    self_public_base_url: str = ""

    def blade_os_enabled(self) -> bool:
        return bool(self.blade_os_base_url.strip())

    # ---- 知识库（docs/knowledge-base-design.md） ----
    # 独立 SQLite 文件：元数据 + FTS5 + sqlite-vec 同库同事务。v1 即使主库走 PG，
    # kb 仍是本地 sqlite（sqlite-vec 只能在 sqlite 里跑；PG 版 KBIndex 留待有客户要）。
    kb_db_path: str = "./data/kb.db"
    # 上传来源的原文件暂存目录（索引完即删）。
    kb_upload_dir: str = "./data/kb_uploads"
    # embedding：local=进程内 fastembed(bge)，openai_compatible=外部 /v1/embeddings，
    # none=只用 BM25（无模型的盒子也能跑，只是没有语义召回）。
    embedding_provider: str = "local"
    # fastembed 内置的中文模型只有 bge-small-zh-v1.5（95MB, 512 维）和 jinaai/jina-embeddings-v2-base-zh
    # （base 量级, 768 维, 8k 上下文）。要 bge-base/large 走 openai_compatible 接外部端点。
    embedding_model: str = "BAAI/bge-small-zh-v1.5"
    embedding_base_url: str = ""  # openai_compatible 用，例 http://vllm:8000/v1
    embedding_api_key: str = ""
    # rerank 默认关：bge-reranker-base 在纯 CPU 上实测约 1s/对（20 候选 = 20s+），首次加载 60s+，
    # 交互检索扛不住。有 GPU / 更快 CPU 的盒子再打开；关着时按 BM25+向量 RRF 融合分排序。
    # ponytail: 想默认开需要更小的中文 reranker，fastembed 目前没有。
    rerank_enabled: bool = False
    rerank_model: str = "BAAI/bge-reranker-base"
    # 允许调 /api/kb/*/events、/sources(bos_file) 的服务身份（bo client_credentials 的
    # client_id，token 里 sub=client:<id>）。逗号分隔。
    kb_trusted_service_clients: str = "blade-os"

    # ---- 本地模式 ----
    # `gitea_base_url` 未配时 fallback 到本地文件夹后端——一个 root 下挂
    # `skills/<id>/SKILL.md` 与 `solutions/<id>/solution.yaml`。无鉴权、无版本、
    # 无 star/team/release/diff/fork，敏捷开发临时调试用。
    local_data_path: str = "./data/local"

    # ---- 软件工厂模板（gitea-native） ----
    # 模板作为 gitea repo 存在专用 org 下（repo 名 template--<slug>），由运维/作者直接
    # 推到 gitea，BH 只读展示 + 下载。仅 gitea 模式提供（本地模式不带软件工厂）。
    software_factory_org: str = "software-factory"

    def runtime_mode(self) -> str:
        """`gitea` 或 `local`——Gitea base url 配了就是 gitea，否则 local。"""
        return "gitea" if self.gitea_base_url.strip() else "local"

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
    def _warn_legacy_blade_agent_base_url(self):
        # 旧 SKILL_REGISTRY_BLADE_AGENT_BASE_URL(内网基址)已删、且**没**并入 blade_agent_url
        # 的 alias——它是内网地址,不能直接当浏览器可达地址下发(会 fail-silent)。只配过它
        # 的老部署升级后 BA 入口会隐藏、embedded 方案上线 503;启动时显式 warning,把静默失败
        # 变成可诊断。详见 issue #187。
        if self.blade_agent_url.strip():
            return self
        import os

        key = "SKILL_REGISTRY_BLADE_AGENT_BASE_URL"
        present = bool(os.environ.get(key))
        if not present:
            # extra='ignore' 把 .env 里的旧 key 静默丢弃、且不写进 os.environ——单查
            # os.environ 会漏掉把旧变量留在 .env(而非 export)的部署,所以补查 env_file。
            env_file = self.model_config.get("env_file") or ".env"
            try:
                for raw in Path(env_file).read_text(encoding="utf-8").splitlines():
                    line = raw.strip()
                    if (
                        line
                        and not line.startswith("#")
                        and line.split("=", 1)[0].strip().upper() == key
                    ):
                        present = True
                        break
            except OSError:
                pass
        if present:
            logger.warning(
                "检测到已废弃的 SKILL_REGISTRY_BLADE_AGENT_BASE_URL,但未配 "
                "BLADE_HUB_BLADE_AGENT_URL——BA 编辑/对话/AI 辅助入口将隐藏,"
                "embedded 方案上线会 503;请改配 BLADE_HUB_BLADE_AGENT_URL "
                "为浏览器可达的 blade-agent 地址(见 .env.example)。"
            )
        return self


settings = Settings()
