"""Unified resource model.

只保留一张 ``resources`` 表——用户私有的"已配置实例"，含明文 config 和
加密前的 secret。本轮简化决策：
- 不要 SkillInstallation（"安装"语义改走 Gitea star）
- 不要 SkillBinding（skill ↔ resource 改为软链接，由统一 skill 文档指导）

Note: ``from __future__ import annotations`` 故意不开。
SQLModel/SQLAlchemy 解析关系需要运行期注解。
"""

from datetime import datetime, timezone
from typing import Optional

import sqlalchemy as sa
from sqlmodel import Field, SQLModel


def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class Resource(SQLModel, table=True):
    __tablename__ = "resources"
    __table_args__ = (
        # 普通约束：owner 不为 null 时同 type/subtype/driver/name 不重复。
        sa.UniqueConstraint(
            "owner_user_id",
            "type",
            "subtype",
            "driver",
            "name",
            name="uq_resources_owner_type_subtype_driver_name",
        ),
        # 匿名模式补丁：NULL 被当 distinct，上面的 UNIQUE 不卡 owner=null 的重复。
        # 用 partial unique index 单独约束"公共资源"那一片。两个方言各给一次 where：
        # sqlite_where 给 SQLite、postgresql_where 给 PG——否则 PG 上会退化成无条件
        # 唯一索引，把「有主人的同名资源」也误判为冲突。达梦不支持部分索引，届时
        # 改生成列 + 普通 UNIQUE（见迁移文档）。
        sa.Index(
            "uq_resources_public_type_subtype_driver_name",
            "type",
            "subtype",
            "driver",
            "name",
            unique=True,
            sqlite_where=sa.text("owner_user_id IS NULL"),
            postgresql_where=sa.text("owner_user_id IS NULL"),
        ),
    )

    id: Optional[int] = Field(default=None, primary_key=True)
    type: str = Field(sa_column=sa.Column(sa.Text(), nullable=False))
    subtype: str = Field(sa_column=sa.Column(sa.Text(), nullable=False))
    driver: str = Field(default="", sa_column=sa.Column(sa.Text(), nullable=False, server_default=""))
    name: str = Field(sa_column=sa.Column(sa.Text(), nullable=False))
    description: str = Field(default="", sa_column=sa.Column(sa.Text(), nullable=False))
    tags: str = Field(default="", sa_column=sa.Column(sa.Text(), nullable=False))
    config_json: str = Field(default="{}", sa_column=sa.Column(sa.Text(), nullable=False))
    secrets_json: str = Field(default="{}", sa_column=sa.Column(sa.Text(), nullable=False))
    # owner_user_id=null 表示"公共 resource"——匿名模式下创建/无 owner 校验，
    # 跟 legacy 语义对齐：null owner 的 resource 谁都能看/改。
    owner_user_id: Optional[str] = Field(
        default=None,
        sa_column=sa.Column(sa.Text(), nullable=True, index=True),
    )
    created_at: str = Field(default_factory=_utcnow_iso, sa_column=sa.Column(sa.Text(), nullable=False))
    updated_at: str = Field(default_factory=_utcnow_iso, sa_column=sa.Column(sa.Text(), nullable=False))
    # 上次「测试连接」结果——给列表/详情徽章用，点一次测试刷新一次。
    last_tested_at: Optional[str] = Field(default=None, sa_column=sa.Column(sa.Text(), nullable=True))
    last_test_ok: Optional[bool] = Field(default=None, sa_column=sa.Column(sa.Boolean(), nullable=True))
    # ok=绿(2xx/3xx/TCP) / warn=黄(HTTP 4xx·5xx，可达但异常) / fail=红(连不上)。
    # last_test_ok 仍是「是否绿」的兼容布尔（warn 和 fail 都 False）。
    last_test_level: Optional[str] = Field(default=None, sa_column=sa.Column(sa.Text(), nullable=True))
    last_test_msg: Optional[str] = Field(default=None, sa_column=sa.Column(sa.Text(), nullable=True))
