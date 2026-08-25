"""注册表两张表:资源行 + 安装关系。文件包在数据目录,见 storage.py。

Note: ``from __future__ import annotations`` 故意不开——SQLModel 需要运行期注解。
"""

from datetime import datetime, timezone
from typing import Optional

import sqlalchemy as sa
from sqlmodel import Field, SQLModel

BUILTIN_OWNER = "builtin"


def utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class RegistryResource(SQLModel, table=True):
    __tablename__ = "registry_resources"
    __table_args__ = (
        sa.UniqueConstraint("owner", "kind", "name", name="uq_registry_owner_kind_name"),
    )

    id: Optional[int] = Field(default=None, primary_key=True)
    # 'builtin' 或 user_id;用户只能看见 builtin 与自己的
    owner: str = Field(sa_column=sa.Column(sa.Text(), nullable=False, index=True))
    kind: str = Field(sa_column=sa.Column(sa.Text(), nullable=False))
    name: str = Field(sa_column=sa.Column(sa.Text(), nullable=False))
    display_name: str = Field(default="", sa_column=sa.Column(sa.Text(), nullable=False))
    version: str = Field(default="", sa_column=sa.Column(sa.Text(), nullable=False))
    description: str = Field(default="", sa_column=sa.Column(sa.Text(), nullable=False))
    keywords_json: str = Field(default="[]", sa_column=sa.Column(sa.Text(), nullable=False))
    extras_json: str = Field(default="{}", sa_column=sa.Column(sa.Text(), nullable=False))
    # 文件包内容摘要:内容不变的覆盖不 bump updated_at(ba 靠 updated_at/digest 判重装)
    digest: str = Field(default="", sa_column=sa.Column(sa.Text(), nullable=False))
    created_at: str = Field(default_factory=utcnow_iso, sa_column=sa.Column(sa.Text(), nullable=False))
    updated_at: str = Field(default_factory=utcnow_iso, sa_column=sa.Column(sa.Text(), nullable=False))


class RegistryInstall(SQLModel, table=True):
    __tablename__ = "registry_installs"
    __table_args__ = (
        sa.UniqueConstraint("user_id", "resource_id", name="uq_registry_install_user_resource"),
    )

    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: str = Field(sa_column=sa.Column(sa.Text(), nullable=False, index=True))
    resource_id: int = Field(
        sa_column=sa.Column(
            sa.Integer(),
            sa.ForeignKey("registry_resources.id", ondelete="CASCADE"),
            nullable=False,
        )
    )
    created_at: str = Field(default_factory=utcnow_iso, sa_column=sa.Column(sa.Text(), nullable=False))
