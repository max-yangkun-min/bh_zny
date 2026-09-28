"""skill owner 的读写。名字键一律小写（Gitea 解析 org / repo 名不分大小写）。"""

from __future__ import annotations

from collections.abc import Collection

from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from .skill_acl_models import SkillOwner


def key(org: str, skill_name: str) -> tuple[str, str]:
    return org.lower(), skill_name.lower()


async def record(
    session: AsyncSession, repo_id: int, org: str, skill_name: str, user_id: str, origin: str
) -> None:
    """登记 owner。同名的旧行（仓库删了重建）原地改成新仓库的。

    不走"先删后插"：同一次 flush 里 SQLAlchemy 先发 INSERT 再发 DELETE，会撞唯一约束。
    """
    o, n = key(org, skill_name)
    row = (
        await session.exec(select(SkillOwner).where(SkillOwner.skill_org == o, SkillOwner.skill_name == n))
    ).first()
    if row is None:
        row = SkillOwner(repo_id=repo_id, skill_org=o, skill_name=n, owner_user_id=user_id, origin=origin)
    else:
        row.repo_id, row.owner_user_id, row.origin = repo_id, user_id, origin
    session.add(row)
    await session.commit()


async def forget(session: AsyncSession, repo_id: int) -> None:
    """按仓库 id 清，不按名字：同名重建的新仓库有自己的登记，不能被旧仓库的清理带走。"""
    rows = (await session.exec(select(SkillOwner).where(SkillOwner.repo_id == repo_id))).all()
    for r in rows:
        await session.delete(r)
    if rows:
        await session.commit()


async def mine(session: AsyncSession, repo_ids: Collection[int], user_id: str) -> dict[int, bool]:
    """这些仓库里登记过 owner 的 → 是不是我的。没登记的不在返回里（调用方走兜底）。"""
    ids = list(repo_ids)
    out: dict[int, bool] = {}
    # 分批：整页筛选时一次能来几千个 id，别撞数据库的绑定参数上限
    for i in range(0, len(ids), 500):
        rows = (
            await session.exec(
                select(SkillOwner.repo_id, SkillOwner.owner_user_id).where(SkillOwner.repo_id.in_(ids[i : i + 500]))
            )
        ).all()
        out.update((rid, uid == user_id) for rid, uid in rows)
    return out


async def owner_of(session: AsyncSession, repo_id: int) -> str | None:
    """这个仓库登记的 owner（bh user_id）；没登记返回 None。"""
    return (
        await session.exec(select(SkillOwner.owner_user_id).where(SkillOwner.repo_id == repo_id))
    ).first()
