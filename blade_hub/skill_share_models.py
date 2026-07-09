"""Skill 点对点分享记录表。

记录「谁把哪个 skill 分享给了谁」。可见性靠它驱动——被分享方的 skill 列表 /
搜索会按本表主动把分享来的 skill 拼进去（Gitea 的 /user/repos 不返回协作者
repo，不能依赖）。实际读权限由分享时给 Gitea repo 加的 read 协作者保证。

Note: ``from __future__ import annotations`` 故意不开，与 resource_models 一致——
SQLModel/SQLAlchemy 解析需要运行期注解。
"""

from datetime import datetime, timezone
from typing import Optional

import sqlalchemy as sa
from sqlmodel import Field, SQLModel


def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class SkillShare(SQLModel, table=True):
    __tablename__ = "skill_shares"
    __table_args__ = (
        # 同一 skill 对同一接收者只一条（重复分享幂等）
        sa.UniqueConstraint(
            "skill_org",
            "skill_name",
            "recipient_user_id",
            name="uq_skill_shares_skill_recipient",
        ),
        # 「分享给我的有哪些」热查询
        sa.Index("idx_skill_shares_recipient", "recipient_user_id"),
    )

    id: Optional[int] = Field(default=None, primary_key=True)
    # skill 用 Gitea owner(org/个人 namespace) + 对外名(不含 skill-- 前缀)定位
    skill_org: str = Field(sa_column=sa.Column(sa.Text(), nullable=False))
    skill_name: str = Field(sa_column=sa.Column(sa.Text(), nullable=False))
    # BH user_id（稳定主键，不随用户名变化），来自 auth.users
    recipient_user_id: str = Field(sa_column=sa.Column(sa.Text(), nullable=False))
    sharer_user_id: str = Field(sa_column=sa.Column(sa.Text(), nullable=False))
    # 这条分享是否由本功能新建了 Gitea read 协作者。撤销时只移除「本功能建的」，
    # 不碰运维/外部手加的既有协作者（False = 分享前对方已是协作者，撤销不动 Gitea）。
    created_collaborator: bool = Field(
        default=True,
        # server_default 用 sa.true()（方言无关）：SQLite 渲染 1、PG 渲染 true。
        # 别用 sa.text("1")——PG 严格类型会拒 "boolean 列默认值是 integer"。
        sa_column=sa.Column(sa.Boolean(), nullable=False, server_default=sa.true()),
    )
    created_at: str = Field(
        default_factory=_utcnow_iso, sa_column=sa.Column(sa.Text(), nullable=False)
    )
