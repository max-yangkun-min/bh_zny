"""Skill 调用量统计表（按天分桶）。

口径：``GET /api/skills/{org}/{skill_name}``（getcontent，返回 SKILL.md 正文）每次
命中 +1，按 (skill_id, UTC 日期) 累加一行。带 ``category`` 快照（调用时的分类），
省得聚合时回 Gitea 查分类——分类偶尔变动导致的轻微漂移可接受。

一行/天/skill 而非一行/次：趋势图（近30天日序列）、环比、按分类构成、热门排行
全能从这张表纯 SQL 算出来，又不至于一次调用一行把表写爆。

Note: ``from __future__ import annotations`` 故意不开，与 resource_models /
skill_share_models 一致——SQLModel/SQLAlchemy 解析需要运行期注解。
"""

import sqlalchemy as sa
from sqlmodel import Field, SQLModel


class SkillCallDaily(SQLModel, table=True):
    __tablename__ = "skill_call_daily"
    __table_args__ = (
        # 趋势/环比/分类聚合都按 day 开窗，单列索引够用
        sa.Index("idx_skill_call_daily_day", "day"),
    )

    # skill_id = "owner/对外名"（同 SkillSummary.id），稳定标识
    skill_id: str = Field(sa_column=sa.Column(sa.Text(), primary_key=True))
    day: str = Field(sa_column=sa.Column(sa.Text(), primary_key=True))  # YYYY-MM-DD (UTC)
    category: str = Field(
        default="", sa_column=sa.Column(sa.Text(), nullable=False, server_default="")
    )
    count: int = Field(
        default=0,
        sa_column=sa.Column(sa.Integer(), nullable=False, server_default=sa.text("0")),
    )


class SkillUserRecent(SQLModel, table=True):
    """「最近使用」：每个用户每个 skill 一行，记最后一次取用时间（getcontent/download
    命中时 upsert）。display_name/org 反规范化存一份，列表查询无需再回 Gitea。"""

    __tablename__ = "skill_user_recent"
    __table_args__ = (sa.Index("idx_skill_user_recent_user_at", "user_id", "last_at"),)

    user_id: str = Field(sa_column=sa.Column(sa.Text(), primary_key=True))
    skill_id: str = Field(sa_column=sa.Column(sa.Text(), primary_key=True))
    display_name: str = Field(
        default="", sa_column=sa.Column(sa.Text(), nullable=False, server_default="")
    )
    org_display: str = Field(
        default="", sa_column=sa.Column(sa.Text(), nullable=False, server_default="")
    )
    last_at: str = Field(sa_column=sa.Column(sa.Text(), nullable=False))  # ISO8601 UTC
