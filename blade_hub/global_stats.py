"""全局看板聚合（平台级，admin 看板用）。

跨所有 org 数 skill/solution（admin token 枚举全部 repo——站点管理员可见全部）、
资源直接数全表，外加「部门贡献榜」和「最新贡献」。低敏聚合，和 /stats/skills/*
一样不 gate 登录（前端按 platform_admin 决定显不显示入口）。

ponytail: 每次请求枚举全部 repo（分页），规模上千再加缓存；现在量小直接算。
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func
from sqlmodel import select

from .gitea import service as gitea_service
from .config import settings
from .gitea.runtime import get_gitea_client
from .resource_models import Resource
from .solutions import from_gitea_solution_repo, is_solution_repo

_MAX_PAGES = 60
_PAGE = 50


def _empty(res_total: int) -> dict[str, Any]:
    return {
        "skills_total": 0,
        "skills_new_this_month": 0,
        "solutions_total": 0,
        "solutions_new_this_month": 0,
        "resources_total": res_total,
        "depts_total": 0,
        "by_dept": [],
        "latest": [],
    }


async def overview(session) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    month_start = datetime(now.year, now.month, 1, tzinfo=timezone.utc)

    # 资源总数：全表计数（不分用户）
    res_total = int((await session.exec(select(func.count(Resource.id)))).one())

    client = get_gitea_client()
    token = settings.gitea_admin_token
    if client is None or not token:
        return _empty(res_total)

    # 枚举全部 repo（admin 可见全部）
    repos: list[Any] = []
    page = 1
    while page <= _MAX_PAGES:
        batch = await client.search_repos(token=token, page=page, limit=_PAGE)
        repos.extend(batch)
        if len(batch) < _PAGE:
            break
        page += 1

    # org slug -> 展示名（中文部门名），personal namespace 回退 login
    try:
        orgs = await client.list_orgs(token=token)
        display_by_slug = {o.username: (o.full_name or o.username) for o in orgs}
    except Exception:  # noqa: BLE001
        display_by_slug = {}

    skills_total = solutions_total = skills_new = solutions_new = 0
    by_dept: dict[str, int] = {}
    pubs: list[dict[str, Any]] = []
    # skill_id -> {name, dept}：给热门榜 join 中文名（top 端点只回 skill_id+调用量）
    skill_index: dict[str, dict[str, str]] = {}

    for r in repos:
        skill_slug = gitea_service.from_gitea_repo(r.name)
        is_skill = skill_slug is not None
        is_sol = is_solution_repo(r.name)
        if not (is_skill or is_sol):
            continue
        owner = r.owner_login
        by_dept[owner] = by_dept.get(owner, 0) + 1
        is_new = r.created_at is not None and r.created_at >= month_start
        if is_skill:
            skills_total += 1
            skills_new += 1 if is_new else 0
            name = gitea_service.split_repo_description(r.description, fallback=skill_slug)[0]
            slug = skill_slug
        else:
            sol_slug = from_gitea_solution_repo(r.name) or r.name
            solutions_total += 1
            solutions_new += 1 if is_new else 0
            name = gitea_service.split_repo_description(r.description, fallback=sol_slug)[0]
            slug = sol_slug
        full_id = f"{owner}/{slug}"
        owner_display = display_by_slug.get(owner, owner)
        if is_skill:
            skill_index[full_id] = {"name": name, "dept": owner_display}
        pubs.append(
            {
                "id": full_id,  # 前端拼详情链接：/skills/{id} 或 /solutions/{id}
                "owner": owner,
                "owner_display": owner_display,
                "name": name,
                "kind": "skill" if is_skill else "solution",
                "at": r.created_at.isoformat() if r.created_at else None,
            }
        )

    by_dept_list = [
        {"org": o, "display_name": display_by_slug.get(o, o), "count": c}
        for o, c in sorted(by_dept.items(), key=lambda kv: kv[1], reverse=True)[:6]
    ]
    latest = sorted((p for p in pubs if p["at"]), key=lambda p: p["at"], reverse=True)[:6]

    return {
        "skills_total": skills_total,
        "skills_new_this_month": skills_new,
        "solutions_total": solutions_total,
        "solutions_new_this_month": solutions_new,
        "resources_total": res_total,
        "depts_total": len(by_dept),  # 有产出的命名空间数（粗口径"服务部门"）
        "by_dept": by_dept_list,
        "latest": latest,
        "skill_index": skill_index,  # 热门榜 join 中文名用
    }
