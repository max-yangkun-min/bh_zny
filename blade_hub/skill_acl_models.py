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
    permission: str = Field(sa_column=sa.Column(sa.Text(), nullable=False))  # read / write（write = 再加进 bo 的写团队 -rw）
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


class PoolFeaturedItem(SQLModel, table=True):
    """渠道精选里一个 skill 的来历：谁收录的、从哪收录的（设计稿 §7）。

    收录 = 复制一份进 ``pool-<渠道>``，原件不动、不自动同步；「重新收录」照这里记的来源再拉一次。
    渠道管理员直接在精选里新建的没有来源（source_* 为空）。从平台精选灌进来的副本不在这张表里，
    展示时按 Gitea 的 fork 来源补。按仓库 id 记：同名删了重建是新仓库，旧行自然失效。
    """

    __tablename__ = "pool_featured_items"

    repo_id: int = Field(sa_column=sa.Column(sa.BigInteger(), primary_key=True, autoincrement=False))
    pool_org: str = Field(sa_column=sa.Column(sa.Text(), nullable=False, index=True))  # 小写
    skill_name: str = Field(sa_column=sa.Column(sa.Text(), nullable=False))  # 小写，对外名
    source_org: Optional[str] = Field(default=None, sa_column=sa.Column(sa.Text(), nullable=True))
    source_name: Optional[str] = Field(default=None, sa_column=sa.Column(sa.Text(), nullable=True))  # 对外名
    source_repo_id: Optional[int] = Field(default=None, sa_column=sa.Column(sa.BigInteger(), nullable=True))
    curated_by: str = Field(sa_column=sa.Column(sa.Text(), nullable=False))  # bh user_id
    curated_at: str = Field(default_factory=_utcnow_iso, sa_column=sa.Column(sa.Text(), nullable=False))
    recurated_at: Optional[str] = Field(default=None, sa_column=sa.Column(sa.Text(), nullable=True))


class CompanyPresetPolicy(SQLModel, table=True):
    """有记录即已由公司接管最终清单；空清单也不能退回渠道默认。"""
    __tablename__ = "company_preset_policies"
    company_org: str = Field(primary_key=True)
    revision: int = Field(default=1)
    updated_by: str
    updated_at: str = Field(default_factory=_utcnow_iso)


class CompanyPreset(SQLModel, table=True):
    """公司预装：组织管理员给本公司全员设的预装（设计稿 §7 第二层）。

    来源可以是本渠道精选，也可以是本公司已分享到全公司的 skill。渠道预装仍是渠道精选仓库上的
    ``preset`` topic——精选仓库本来就只属于这一个渠道，topic 就是那张表；公司这层的来源可能是
    整个渠道共用的精选仓库，不能往仓库上打标记，所以单独一张表。未定制时继承渠道并合并历史额外项；首次定制后此表保存公司的最终清单。
    旧处理记录仍按「用户 × 仓库 id」（preset_installs），来源明确的新安装另记 skill_install_intents。
    """

    __tablename__ = "company_presets"
    __table_args__ = (sa.UniqueConstraint("company_org", "repo_id", name="uq_company_presets_repo"),)

    id: Optional[int] = Field(default=None, primary_key=True)
    company_org: str = Field(sa_column=sa.Column(sa.Text(), nullable=False, index=True))  # 小写，org-<id>
    repo_id: int = Field(sa_column=sa.Column(sa.BigInteger(), nullable=False))
    skill_org: str = Field(sa_column=sa.Column(sa.Text(), nullable=False))  # 小写
    skill_name: str = Field(sa_column=sa.Column(sa.Text(), nullable=False))  # 小写，对外名
    set_by: str = Field(sa_column=sa.Column(sa.Text(), nullable=False))  # bh user_id
    created_at: str = Field(default_factory=_utcnow_iso, sa_column=sa.Column(sa.Text(), nullable=False))


class SkillDeparture(SQLModel, table=True):
    """owner 离开公司时分享过的 skill：原件留在公司、标「待处理」，给他复制一份带走（设计稿 §9.2）。

    一行 = 一个原件。owner 登记同时改成 ``departed:<他的 user_id>``，谁都不再是它的 owner，
    组织管理员代行转让 / 删除（转让后登记换成接手的人，这里就不再算待处理）。
    copy_name：给他的副本在他个人名下叫什么；copied=False 表示副本还没送到，下次接着做。
    """

    __tablename__ = "skill_departures"

    repo_id: int = Field(sa_column=sa.Column(sa.BigInteger(), primary_key=True, autoincrement=False))
    company_org: str = Field(sa_column=sa.Column(sa.Text(), nullable=False, index=True))  # 小写
    skill_name: str = Field(sa_column=sa.Column(sa.Text(), nullable=False))  # 小写，对外名
    former_owner_user_id: str = Field(sa_column=sa.Column(sa.Text(), nullable=False))
    copy_name: Optional[str] = Field(default=None, sa_column=sa.Column(sa.Text(), nullable=True))  # Gitea 仓库名
    # 送副本过程中用的临时仓库名（先 fork 进公司、transfer 给他、再改成 copy_name）；被占了就换
    copy_temp: Optional[str] = Field(default=None, sa_column=sa.Column(sa.Text(), nullable=True))
    copied: bool = Field(default=False, sa_column=sa.Column(sa.Boolean(), nullable=False, server_default=sa.false()))
    # 副本送不了的原因（如 ``no_gitea_account``）：仍算没送到，条件满足后下一轮接着送
    copy_error: Optional[str] = Field(default=None, sa_column=sa.Column(sa.Text(), nullable=True))
    created_at: str = Field(default_factory=_utcnow_iso, sa_column=sa.Column(sa.Text(), nullable=False))


class SkillArchive(SQLModel, table=True):
    """删除进归档区（设计稿 §16）：仓库改名 ``archived-<id>`` 转进 bh 的私有归档 org，谁都读不到；
    owner / 组织管理员 / 渠道管理员在期限内能恢复，过期由定时任务真删。

    一行 = 一个被删的仓库。owner 登记、分享范围、精选来历、公司预装、待处理、调用量、star
    归档期间都原样留着（star 跟着仓库 id 走），恢复时把仓库搬回原名、按快照加回直接协作者、按分享
    范围重新加进团队；彻底删除时才清。state：archiving / archived / restoring——每一步按仓库 id
    找到它现在在哪接着做，中途断掉由定时任务续完。
    """

    __tablename__ = "skill_archives"

    repo_id: int = Field(sa_column=sa.Column(sa.BigInteger(), primary_key=True, autoincrement=False))
    org: str = Field(sa_column=sa.Column(sa.Text(), nullable=False, index=True))  # 原来的 owner（org 或用户），原样大小写
    # 原 owner 在 Gitea 里的 id：期间那个用户 / org 被删、名字被别人重新注册了，恢复时据此拒绝，不能把私有内容转给新主人
    owner_gitea_id: Optional[int] = Field(default=None, sa_column=sa.Column(sa.BigInteger(), nullable=True))
    skill_name: str = Field(sa_column=sa.Column(sa.Text(), nullable=False))  # 对外名
    repo_name: str = Field(sa_column=sa.Column(sa.Text(), nullable=False))  # 原 Gitea 仓库名
    state: str = Field(default="archiving", sa_column=sa.Column(sa.Text(), nullable=False))
    # 删除时的直接协作者快照：[{"login":..,"permission":..}]，恢复时加回
    collaborators: str = Field(default="[]", sa_column=sa.Column(sa.Text(), nullable=False))
    owner_user_id: Optional[str] = Field(default=None, sa_column=sa.Column(sa.Text(), nullable=True))  # 删除时的 owner 登记
    # owner 登记按名字唯一，同名新建会把它改成新仓库的；看 / 恢复归档只认这里的快照，恢复时按它重登
    owner_origin: Optional[str] = Field(default=None, sa_column=sa.Column(sa.Text(), nullable=True))
    display_name: Optional[str] = Field(default=None, sa_column=sa.Column(sa.Text(), nullable=True))  # 删除时的展示名
    archived_by: str = Field(sa_column=sa.Column(sa.Text(), nullable=False))  # bh user_id
    archived_at: str = Field(default_factory=_utcnow_iso, sa_column=sa.Column(sa.Text(), nullable=False))

