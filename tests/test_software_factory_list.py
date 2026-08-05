"""软件工厂模板列表——并发拉取 / TTL 缓存 / 降级不缓存的回归。

每个断言都对着一条实现承诺：改回串行、去掉信号量、去掉 single-flight、
把读失败当空目录缓存，任意一条都会让这里挂掉。
"""

from __future__ import annotations

import asyncio
import base64
import json

import pytest

from blade_hub.config import settings
from blade_hub.gitea.errors import GiteaError
from blade_hub.gitea.models import GiteaContent, GiteaRepo
from blade_hub.software_factory import gitea_reader

REPO_COUNT = 12  # > _LIST_CONCURRENCY(8)，这样信号量上限才真的被压到


class FakeClient:
    """每次调用先 await 一下，给事件循环切换的机会——串行实现会在这里露馅。"""

    def __init__(self, count: int = REPO_COUNT, fail_manifest_for: str | None = None):
        self.repos = [
            GiteaRepo(id=i, name=f"template--t{i:02d}", full_name=f"software-factory/template--t{i:02d}")
            for i in range(count)
        ]
        self.fail_manifest_for = fail_manifest_for
        self.calls = 0
        self.scans = 0  # 完整扫描次数（列 repo 的次数）
        self.in_flight = 0
        self.peak_in_flight = 0

    async def _enter(self):
        self.calls += 1
        self.in_flight += 1
        self.peak_in_flight = max(self.peak_in_flight, self.in_flight)
        await asyncio.sleep(0.01)

    async def list_repos_in_org(self, org, *, token, page, limit):
        self.calls += 1
        if page == 1:
            self.scans += 1
            return self.repos
        return []

    async def get_file(self, org, repo, path, *, ref, token):
        await self._enter()
        try:
            if repo == self.fail_manifest_for:
                raise GiteaError(502, "boom")
            body = json.dumps({"title": f"模板 {repo}"}).encode()
            return GiteaContent(
                name=path, path=path, size=len(body), encoding="base64",
                content=base64.b64encode(body).decode(),
            )
        finally:
            self.in_flight -= 1

    async def get_tree(self, org, repo, ref, *, token):
        await self._enter()
        try:
            return [{"type": "blob", "path": "manifest.json"}]
        finally:
            self.in_flight -= 1


@pytest.fixture
def make_client(monkeypatch):
    def _make(**kw):
        client = FakeClient(**kw)
        monkeypatch.setattr(gitea_reader, "get_gitea_client", lambda: client)
        monkeypatch.setattr(settings, "gitea_admin_token", "t0k3n")
        gitea_reader.reset_list_cache()
        return client

    yield _make
    gitea_reader.reset_list_cache()


async def test_repos_fetched_concurrently_under_semaphore(make_client):
    client = make_client()
    items = await gitea_reader.list_templates()

    assert len(items) == REPO_COUNT
    assert [t.slug for t in items] == sorted(t.slug for t in items)
    # 串行实现峰值恒为 1；信号量没了则会飙到 2*REPO_COUNT。
    assert client.peak_in_flight > 1
    assert client.peak_in_flight <= 2 * gitea_reader._LIST_CONCURRENCY


async def test_second_call_hits_cache(make_client):
    client = make_client()
    await gitea_reader.list_templates()
    calls = client.calls

    await gitea_reader.list_templates()
    assert client.calls == calls  # 命中 TTL 缓存，一次 gitea 都不打


async def test_concurrent_cold_requests_scan_once(make_client):
    """single-flight：10 个请求同时撞冷缓存，只应有一次全量扫描。"""
    client = make_client()
    results = await asyncio.gather(*(gitea_reader.list_templates() for _ in range(10)))

    assert client.scans == 1
    assert all(len(r) == REPO_COUNT for r in results)


async def test_cache_expires(make_client, monkeypatch):
    client = make_client()
    await gitea_reader.list_templates()
    monkeypatch.setattr(gitea_reader, "_LIST_TTL_SECONDS", -1.0)

    await gitea_reader.list_templates()
    assert client.scans == 2


async def test_read_failure_is_not_cached(make_client):
    """一个 repo 读失败 → 结果不完整，不能当权威缓存 60s。"""
    client = make_client(fail_manifest_for="template--t03")
    first = await gitea_reader.list_templates()
    assert len(first) == REPO_COUNT - 1  # 失败的那个暂时不出现

    await gitea_reader.list_templates()
    assert client.scans == 2  # 没缓存，下次请求重新扫
