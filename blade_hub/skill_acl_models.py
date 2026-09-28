"""Skill 权限相关的表：owner（本文件）、之后的范围 / 别名也放这。

owner 由 bh 自己记，不从 Gitea 反推：公司 org 里的仓库归 org，创建者只是 admin 协作者，
而管理员代行、转让之后 admin 位不再等于"我建的"。Gitea 协作者是这张表的镜像。

Note: ``from __future__ import annotations`` 故意不开，与 skill_share_models 一致。
"""

from typing import Optional

import sqlalchemy as sa
from sqlmodel import Field, SQLModel

from .skill_share_models import _utcnow_iso


class SkillOwner(SQLModel, table=True):
    __tablename__ = "skill_owners"
    __table_args__ = (
        sa.UniqueConstraint("skill_org", "skill_name", name="uq_skill_owners_skill"),
        sa.Index("idx_skill_owners_owner", "owner_user_id"),
        sa.Index("idx_skill_owners_repo", "repo_id"),
    )

    id: Optional[int] = Field(default=None, primary_key=True)
    # Gitea 仓库 id。判 owner 按它对，不按名字：仓库在 bh 之外被删了重建（同名、新 id），
    # 旧行就自然失效，不会把新仓库算到旧 owner 头上。
    repo_id: int = Field(sa_column=sa.Column(sa.BigInteger(), nullable=False))
    # 一律存小写：Gitea 解析 org / repo 名不分大小写，查的时候也先转小写
    skill_org: str = Field(sa_column=sa.Column(sa.Text(), nullable=False))
    skill_name: str = Field(sa_column=sa.Column(sa.Text(), nullable=False))  # 对外名，不含 skill-- 前缀
    owner_user_id: str = Field(sa_column=sa.Column(sa.Text(), nullable=False))  # bh user_id
    # personal | org：最初建在哪。现在只有 org（公司 org 里新建的）；个人 skill 首次分享
    # 迁入公司时才会写 personal。个人空间里的不登记——仓库在谁名下就是谁的。
    origin: str = Field(sa_column=sa.Column(sa.Text(), nullable=False))
    created_at: str = Field(
        default_factory=_utcnow_iso, sa_column=sa.Column(sa.Text(), nullable=False)
    )
