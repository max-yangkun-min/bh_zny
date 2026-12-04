"""PG 可移植性冒烟——把手动验证过的 PG 路径固化进 CI。

默认跳过（本地/普通 CI 走 SQLite）；设 ``BLADE_HUB_TEST_PG_URL`` 指向一个 postgres
才运行。CI 的 ci-pg job 起 postgres service 并设该 env，只跑这个文件——其余测试仍在
SQLite 上跑，形成 SQLite + PG 双库矩阵。

覆盖三处方言敏感点：Alembic 建表（含布尔默认 sa.true()、partial index 的
postgresql_where）、resources 的 UPSERT dialect 分支、auth provisioning + gitea
用户名 partial-unique 冲突。
"""

from __future__ import annotations

import asyncio
import os

import pytest

PG_URL = os.environ.get("BLADE_HUB_TEST_PG_URL", "")

pytestmark = pytest.mark.skipif(
    not PG_URL.startswith(("postgresql", "postgres")),
    reason="设 BLADE_HUB_TEST_PG_URL 指向 postgres 才跑 PG 可移植性测试",
)


def test_pg_portability(monkeypatch) -> None:
    from unittest.mock import AsyncMock
    from blade_hub import skill_catalog
    from blade_hub.gitea.access import SkillsAccess
    from blade_hub.gitea.client import GiteaClient
    from blade_hub.gitea.models import GiteaOrg, GiteaRepo
    from blade_hub.skill_catalog_queries import catalog_access
    from blade_hub.config import settings

    monkeypatch.setattr(settings, "database_url", PG_URL)

    import blade_hub.database as db
    from blade_hub import skill_stats

    # 1) Alembic 在 PG 上建全量 schema（resources + auth）。
    db._run_alembic_upgrade()

    # 2) resources：UPSERT dialect 分支在 PG 上走 pg_insert.on_conflict。
    async def _resources() -> None:
        db.configure_database(settings.resources_db_url_or_path())
        async with db.async_session_factory() as s:
            await skill_stats.record_call(s, "org/skill")
            await skill_stats.record_call(s, "org/skill")  # 同键 → +1
            assert await skill_stats.call_counts(s, ["org/skill"]) == {"org/skill": 2}

        monkeypatch.setattr(settings, "gitea_admin_token", "admin")
        client = AsyncMock(spec=GiteaClient)
        entry = GiteaRepo(id=101, name="skill--pg", full_name="preset/skill--pg", topics=[])
        client.list_catalog_repos.side_effect = lambda *, token, page: [entry] if page == 1 else []
        preset = GiteaOrg(id=1, username="preset")
        client.list_all_orgs_page.side_effect = lambda *, token, page: [preset] if page == 1 else []
        client.catalog_org_members.return_value = []
        client.catalog_org_teams.return_value = []
        client.list_collaborators.return_value = []
        assert await skill_catalog.reconcile(client, token="admin")
        async with db.async_session_factory() as s:
            assert await skill_catalog.ready(s)
            view = await catalog_access(s, SkillsAccess(client, "admin", None, None), ["preset"])
            assert await view.query(tab="featured").count(s) == 1
            # Every sort mode pages through ranked(), whose epoch arithmetic has a PG-only branch.
            for sort in ("mix", "installs", "calls", "newest"):
                repos, total, _owners, _sources = await view.page(s, view.query(), offset=0, limit=1, sort=sort)
                assert [r.full_name for r in repos] == ["preset/skill--pg"] and total == 1

    asyncio.run(_resources())

    # 3) auth：provisioning 幂等 + gitea 用户名 partial-unique 跨用户互斥。
    from blade_hub.auth.db import configure_user_db

    udb = configure_user_db()
    alice = udb.ensure_casdoor_user("sub-alice", "alice", None)
    assert udb.ensure_casdoor_user("sub-alice", "alice", None).id == alice.id  # 幂等
    assert udb.set_gitea_identity(alice.id, "gitea-alice", "pat", 1) is True
    bob = udb.ensure_casdoor_user("sub-bob", "bob", None)
    # bob 抢 alice 已占用户名 → partial unique 拦下 → False（不抛）。
    assert udb.set_gitea_identity(bob.id, "gitea-alice", "pat2", 1) is False
    assert udb.get_gitea_credentials(alice.id) == ("gitea-alice", "pat")
