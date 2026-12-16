"""目录读取负载、身份隔离、缓存一致性。"""

import asyncio
from dataclasses import replace
from types import SimpleNamespace

import httpx
import pytest
import respx

from blade_hub.gitea import catalog_reads, service
from blade_hub.gitea.access import SkillsAccess, Tenant, display_starred_ids, fetch_repos_for_listing
from blade_hub.gitea.client import GiteaClient
from blade_hub.gitea.errors import GiteaError

BASE = "https://catalog.invalid/api/v1"
pytestmark = pytest.mark.asyncio


@pytest.fixture
async def access():
    client = GiteaClient("https://catalog.invalid")
    try:
        yield SkillsAccess(client, "a", SimpleNamespace(id="alice"), "alice")
    finally:
        await client.close()


def repo(i):
    return {"id": i, "name": f"skill--s{i}", "full_name": f"org/skill--s{i}", "topics": []}


@respx.mock
async def test_cold_then_warm_and_live_reads(access, monkeypatch):
    calls = 0

    async def slow(request):
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.01)
        return httpx.Response(200, json=[repo(calls)])

    respx.get(BASE + "/user/starred").mock(side_effect=slow)
    results = await asyncio.gather(*(display_starred_ids(access) for _ in range(8)))
    assert calls == 1 and all(r == {1} for r in results)
    results[0].clear()
    assert await display_starred_ids(access) == {1}
    assert await service.starred_repo_ids(access.client, token="a") == {2}
    for other in (replace(access, token="b"), replace(access, user=SimpleNamespace(id="bob")),
                  replace(access, tenant=Tenant(pool_id="p")), replace(access, tenant=Tenant(org_id="o"))):
        assert await display_starred_ids(other) != {1}
    assert calls == 6
    monkeypatch.setattr(catalog_reads, "_DISPLAY_SECONDS", 0)
    assert await display_starred_ids(replace(access, token="new")) == {7}
    assert await display_starred_ids(replace(access, token="new")) == {8}


@respx.mock
async def test_install_uninstall_invalidate_even_during_fetch(access):
    started, finish = asyncio.Event(), asyncio.Event()

    async def before_write(request):
        started.set()
        await finish.wait()
        return httpx.Response(200, json=[])

    respx.get(BASE + "/user/starred").mock(side_effect=[
        before_write, httpx.Response(200, json=[repo(1)]), httpx.Response(200, json=[]),
    ])
    respx.put(BASE + "/user/starred/org/skill--s1").respond(204)
    respx.delete(BASE + "/user/starred/org/skill--s1").respond(204)
    old = asyncio.create_task(display_starred_ids(access))
    await asyncio.wait_for(started.wait(), 2)
    await access.client.star_repo("org", "skill--s1", token="a")
    assert await display_starred_ids(access) == {1}
    finish.set()
    assert await old == set()
    assert await display_starred_ids(access) == {1}
    await access.client.unstar_repo("org", "skill--s1", token="admin", sudo="alice")
    assert await display_starred_ids(access) == set()


@respx.mock
async def test_error_not_cached_or_published_as_partial(access):
    full = [repo(i) for i in range(50)]
    route = respx.get(BASE + "/user/starred").mock(side_effect=[
        httpx.Response(200, json=full), httpx.Response(503),
        httpx.Response(200, json=full), httpx.Response(200, json=[repo(50)]),
    ])
    with pytest.raises(GiteaError):
        await display_starred_ids(access)
    assert await display_starred_ids(access) == set(range(51))
    assert await display_starred_ids(access) == set(range(51))
    assert route.call_count == 4


@respx.mock
async def test_organization_pages_shared_only_in_flight_or_same_request(access):
    async def slow(request):
        await asyncio.sleep(0.005)
        start = (int(request.url.params["page"]) - 1) * 50
        return httpx.Response(200, json=[repo(i) for i in range(start, min(start + 50, 601))])

    route = respx.get(BASE + "/orgs/org/repos").mock(side_effect=slow)

    async def scan():
        return await fetch_repos_for_listing(access, org="org", preset_orgs=[])

    with catalog_reads.reuse_org_pages():
        rows = await asyncio.gather(*(scan() for _ in range(8)))
        assert all([r.id for r in page] == list(range(601)) for page in rows)
        assert route.call_count == 13
        assert len(await scan()) == 601 and route.call_count == 13
        await access.client.list_repos_in_org("org", token="b")
        assert route.call_count == 14
    await scan()
    assert route.call_count == 27


@respx.mock
async def test_cancel_one_reader_and_recheck_permissions(access):
    started, finish = asyncio.Event(), asyncio.Event()

    async def slow(request):
        started.set()
        await finish.wait()
        return httpx.Response(200, json=[repo(1)])

    route = respx.get(BASE + "/user/repos").mock(side_effect=[slow, httpx.Response(403)])
    first = asyncio.create_task(access.client.list_my_repos(token="a"))
    await asyncio.wait_for(started.wait(), 2)
    second = asyncio.create_task(access.client.list_my_repos(token="a"))
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    finish.set()
    assert [r.id for r in await second] == [1]
    assert route.call_count == 1
    with pytest.raises(GiteaError):
        await access.client.list_my_repos(token="a")


@respx.mock
async def test_short_filtered_page_can_have_more_stars(access):
    route = respx.get(BASE + "/user/starred").mock(side_effect=[
        httpx.Response(200, headers={"X-Total-Count": "51"}, json=[repo(3)]),
        httpx.Response(200, headers={"X-Total-Count": "51"}, json=[repo(51)]),
    ])
    assert await display_starred_ids(access) == {3, 51}
    assert route.call_count == 2


@respx.mock
async def test_fallback_overlaps_independent_reads(access, monkeypatch):
    from unittest.mock import AsyncMock
    from fastapi import Response
    from blade_hub.routers import skills

    started = set()
    both = asyncio.Event()

    async def wait_for_both(request):
        started.add(request.url.path)
        if len(started) == 2:
            both.set()
        await asyncio.wait_for(both.wait(), 2)
        return httpx.Response(200, json=[repo(7)])

    monkeypatch.setattr(skills, "_skill_presets_for", AsyncMock(return_value=["org"]))
    monkeypatch.setattr(skills, "_list_counts", AsyncMock(return_value={}))
    monkeypatch.setattr(skills, "_owners_for", AsyncMock(return_value={}))
    monkeypatch.setattr(skills, "_share_sources", AsyncMock(return_value={}))
    monkeypatch.setattr(skills.company_presets, "apply_company_locks", AsyncMock())
    org = respx.get(BASE + "/orgs/org/repos").mock(side_effect=wait_for_both)
    stars = respx.get(BASE + "/user/starred").mock(side_effect=wait_for_both)
    for _ in range(2):
        result = await skills.list_skills(
            Response(), offset=0, limit=9, org="org", tab=None, access=access, session=None,
        )
        assert result.total == 1 and result.skills[0].is_installed
    assert org.call_count == 2 and stars.call_count == 1
