"""Skill 权限相关的表：owner、分享范围、审计；之后的别名也放这。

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


class SkillScope(SQLModel, table=True):
    """skill 分享到了哪：某个 Team，或整个公司。Team 与公司平级，不是包含关系。

    一行 = 一个授权。实际的读权限在 Gitea：仓库被加进 bo 投影的对应团队
    （Team → ``t-<id>``，公司 → ``all``）。这张表是 bh 的账，用来列范围、撤回、
    以及 Team 解散 / 人离开公司时知道该清什么。
    """

    __tablename__ = "skill_scopes"
    __table_args__ = (
        sa.UniqueConstraint("repo_id", "scope_type", "scope_id", name="uq_skill_scopes_target"),
        sa.Index("idx_skill_scopes_scope", "scope_type", "scope_id"),
    )

    id: Optional[int] = Field(default=None, primary_key=True)
    repo_id: int = Field(sa_column=sa.Column(sa.BigInteger(), nullable=False))
    skill_org: str = Field(sa_column=sa.Column(sa.Text(), nullable=False))  # 小写
    skill_name: str = Field(sa_column=sa.Column(sa.Text(), nullable=False))  # 小写，对外名
    scope_type: str = Field(sa_column=sa.Column(sa.Text(), nullable=False))  # team | org
    scope_id: str = Field(sa_column=sa.Column(sa.Text(), nullable=False))  # bo 的 team id / org id
    permission: str = Field(sa_column=sa.Column(sa.Text(), nullable=False))  # read（write 待 bo 写团队）
    granted_by: str = Field(sa_column=sa.Column(sa.Text(), nullable=False))  # bh user_id
    created_at: str = Field(
        default_factory=_utcnow_iso, sa_column=sa.Column(sa.Text(), nullable=False)
    )


class PoolFeaturedSeed(SQLModel, table=True):
    """某个渠道精选库已经从平台精选灌过一次的标记。

    灌只做一次：之后渠道管理员删掉的精选不会在下次启动时复活。
    """

    __tablename__ = "pool_featured_seeds"

    pool_org: str = Field(sa_column=sa.Column(sa.Text(), primary_key=True))  # 小写的 Gitea org 名
    copied: int = Field(sa_column=sa.Column(sa.Integer(), nullable=False))
    seeded_at: str = Field(
        default_factory=_utcnow_iso, sa_column=sa.Column(sa.Text(), nullable=False)
    )


class PoolFeaturedSeedItem(SQLModel, table=True):
    """灌到一半的副本：fork 之前记上，展示名 / 分类 / 标记都写完才删。

    留着的行 = 这个副本是我们灌的、还没做完，下次接着补。渠道管理员自己从平台精选 fork 来的
    同名 skill 没有这行，哪怕它故意去掉了预装标记，也不会被当成半成品重写。
    """

    __tablename__ = "pool_featured_seed_items"

    pool_org: str = Field(sa_column=sa.Column(sa.Text(), primary_key=True))  # 小写
    repo_name: str = Field(sa_column=sa.Column(sa.Text(), primary_key=True))  # 小写的 Gitea 仓库名


class SkillAudit(SQLModel, table=True):
    """谁在什么时候对哪个 skill 做了什么。只追加，不改不删。

    记三类事：改变了"谁能看 / 谁拥有"的动作（新建、分享、撤回、删除、转让），
    管理员代行 owner 做的事（on_behalf），以及被拒绝的尝试。
    分享行撤回即删、仓库删了就没了，事后要查"当时是谁放出去的"只能靠这张表。
    """

    __tablename__ = "skill_audit"
    __table_args__ = (
        sa.Index("idx_skill_audit_org_id", "skill_org", "id"),  # 查询页按公司筛、按 id 倒序翻页
        sa.Index("idx_skill_audit_repo", "repo_id"),
    )

    id: Optional[int] = Field(default=None, primary_key=True)
    at: str = Field(default_factory=_utcnow_iso, sa_column=sa.Column(sa.Text(), nullable=False))
    actor_user_id: str = Field(sa_column=sa.Column(sa.Text(), nullable=False))  # bh user_id
    action: str = Field(sa_column=sa.Column(sa.Text(), nullable=False))  # skill.create / skill.scope.grant / …
    result: str = Field(sa_column=sa.Column(sa.Text(), nullable=False))  # ok | denied | failed
    # 不是 owner、以组织管理员身份代行
    on_behalf: bool = Field(
        default=False, sa_column=sa.Column(sa.Boolean(), nullable=False, server_default=sa.false())
    )
    repo_id: Optional[int] = Field(default=None, sa_column=sa.Column(sa.BigInteger(), nullable=True))
    skill_org: str = Field(sa_column=sa.Column(sa.Text(), nullable=False))  # 小写
    skill_name: str = Field(sa_column=sa.Column(sa.Text(), nullable=False))  # 小写，对外名
    detail: str = Field(default="", sa_column=sa.Column(sa.Text(), nullable=False, server_default=""))  # JSON


class SkillAlias(SQLModel, table=True):
    """skill 换过名下之后的旧路径 → 新路径对照（个人 skill 迁入公司、离开公司搬回）。永久保留：
    ba / 收藏里存的是旧 id，经它转发。"""

    __tablename__ = "skill_aliases"

    old_org: str = Field(sa_column=sa.Column(sa.Text(), primary_key=True))  # 小写
    old_name: str = Field(sa_column=sa.Column(sa.Text(), primary_key=True))  # 小写，对外名（不含 skill-- 前缀）
    new_org: str = Field(sa_column=sa.Column(sa.Text(), nullable=False))
    new_name: str = Field(sa_column=sa.Column(sa.Text(), nullable=False))
    # 转发的目标是哪个仓库：新路径下住的不是它了（删了又建了别的）就不转发
    target_repo_id: Optional[int] = Field(default=None, sa_column=sa.Column(sa.BigInteger(), nullable=True))
    created_at: str = Field(default_factory=_utcnow_iso, sa_column=sa.Column(sa.Text(), nullable=False))
