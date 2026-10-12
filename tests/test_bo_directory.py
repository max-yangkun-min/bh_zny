"""bo 目录客户端：缓存、404 负缓存、不可达沿用旧值、未启用返回 None。"""

from __future__ import annotations

import httpx
import pytest

from blade_hub.auth import bo_directory
from blade_hub.config import settings

PAYLOAD = {
    "sub": "u1", "pool_id": "p1", "org_id": "o28", "user_type": "organization", "status": "active",
    "assignments": [{"role": "org_admin", "scope_type": "org", "scope_id": "o28"}],
    "teams": [{"id": "t-1", "kind": "team", "name": "课题组", "role": "owner"}, {"id": "t-2", "kind": "project", "name": "P", "role": "member"}],
}


@pytest.fixture
def directory(monkeypatch):
    monkeypatch.setattr(bo_directory, "optional_service_url", lambda name: "http://bo" if name == "oauth" else None)
    monkeypatch.setattr(settings, "license_service_token", "bk-test")
    monkeypatch.setattr(settings, "bo_directory_cache_ttl", 60.0)
    bo_directory.invalidate()
    calls: list[httpx.Request] = []
    state = {"status": 200, "payload": PAYLOAD, "raise": None, "keep_sub": False}

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if state["raise"]:
            raise state["raise"]
        payload = state["payload"]
        # 真 bo 会回请求的那个 sub；除非测试专门要制造串号（keep_sub），否则跟着 URL 走
        if isinstance(payload, dict) and "sub" in payload and payload["sub"] is not None and not state["keep_sub"]:
            payload = {**payload, "sub": request.url.path.rstrip("/").split("/")[-2]}
        return httpx.Response(state["status"], json=payload)

    monkeypatch.setattr(bo_directory, "_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    return calls, state


async def test_fetch_parses_and_caches(directory):
    calls, _ = directory
    m = await bo_directory.get_memberships("u1")
    assert m is not None and m.org_id == "o28" and m.team_ids == {"t-1", "t-2"}
    assert m.teams[0].role == "owner" and m.assignments[0].scope_id == "o28"
    assert calls[0].url.path == "/api/v1/internal/users/u1/memberships"
    assert calls[0].headers["authorization"] == "Bearer bk-test"

    await bo_directory.get_memberships("u1")
    assert len(calls) == 1  # 60 秒内不再打 bo

    bo_directory.invalidate("u1")
    await bo_directory.get_memberships("u1")
    assert len(calls) == 2


async def test_404_is_cached_as_none(directory):
    calls, state = directory
    state["status"] = 404
    assert await bo_directory.get_memberships("ghost") is None
    assert await bo_directory.get_memberships("ghost") is None
    assert len(calls) == 1


async def test_platform_role_uses_live_resolve_not_membership_cache(directory):
    calls, state = directory
    item = {"id": "u1", "role": "superadmin", "status": "active", "pool_id": "p1"}
    state["payload"] = {"items": [item]}
    assert await bo_directory.is_platform_admin("u1", "p1")
    state["payload"] = {"items": [{**item, "role": "user"}]}
    assert not await bo_directory.is_platform_admin("u1", "p1")
    assert len(calls) == 2
    assert calls[0].method == "POST" and calls[0].url.path.endswith("/users/resolve")
    assert calls[0].content == b'{"subs":["u1"]}'
    for change in ({"status": "disabled"}, {"pool_id": "p2"}, {"role": "admin"}):
        state["payload"] = {"items": [{**item, **change}]}
        assert not await bo_directory.is_platform_admin("u1", "p1")
    state["payload"] = {"items": []}
    assert not await bo_directory.is_platform_admin("u1", "p1")


@pytest.mark.parametrize("payload", [None, {}, {"items": "bad"}, {"items": [{}]},
                                     {"items": [{"id": "other"}]},
                                     {"items": [{"id": "u1", "role": True, "status": "active", "pool_id": "p1"}]}])
async def test_platform_role_rejects_malformed_or_unavailable_resolve(directory, payload):
    calls, state = directory
    state["payload"] = payload
    with pytest.raises(bo_directory.DirectoryUnavailable):
        await bo_directory.is_platform_admin("u1", "p1")
    state["status"] = 503
    with pytest.raises(bo_directory.DirectoryUnavailable):
        await bo_directory.is_platform_admin("u1", "p1")


async def test_unreachable_keeps_last_good_value(directory):
    calls, state = directory
    assert (await bo_directory.get_memberships("u1")).org_id == "o28"
    state["raise"] = httpx.ConnectError("down")
    assert (await bo_directory.get_memberships("u1", force=True)).org_id == "o28"
    state["raise"] = None
    state["status"] = 503
    assert (await bo_directory.get_memberships("u1", force=True)).org_id == "o28"
    # 从没成功过的人：不可达就是 None
    state["raise"] = httpx.ConnectError("down")
    assert await bo_directory.get_memberships("u2") is None


async def test_disabled_without_url_or_key(monkeypatch):
    monkeypatch.setattr(bo_directory, "optional_service_url", lambda name: None)
    monkeypatch.setattr(settings, "license_service_token", "bk-test")
    assert await bo_directory.get_memberships("u1") is None
    monkeypatch.setattr(bo_directory, "optional_service_url", lambda name: "http://bo")
    monkeypatch.setattr(settings, "license_service_token", "")
    assert await bo_directory.get_memberships("u1") is None
    assert not bo_directory.directory_enabled()


async def test_other_error_codes_keep_stale_not_parse_error_body(directory):
    calls, state = directory
    assert (await bo_directory.get_memberships("u1")).org_id == "o28"
    for code in (400, 408, 429):
        state["status"] = code
        state["payload"] = {"error": "rate_limited"}
        assert (await bo_directory.get_memberships("u1", force=True)).org_id == "o28"
    # 从没成功过的：None，且错误体不会被当成空归属缓存
    assert await bo_directory.get_memberships("u9", force=True) is None
    state["status"] = 200
    state["payload"] = PAYLOAD
    # 失败后有退避：普通查询这段时间内不打 bo；force 才立刻重试
    assert await bo_directory.get_memberships("u9") is None
    assert (await bo_directory.get_memberships("u9", force=True)).org_id == "o28"


async def test_invalidate_during_inflight_discards_stale_result(directory, monkeypatch):
    import asyncio

    calls, state = directory
    started = asyncio.Event()
    release = asyncio.Event()

    def slow_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=state["payload"])

    class SlowTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request):
            started.set()
            await release.wait()
            return slow_handler(request)

    monkeypatch.setattr(bo_directory, "_client", lambda: httpx.AsyncClient(transport=SlowTransport()))
    task = asyncio.create_task(bo_directory.get_memberships("u1"))
    await started.wait()
    bo_directory.invalidate("u1")  # Team 变了
    release.set()
    result = await task
    assert result is not None  # 本次调用照样拿到结果
    assert "u1" not in bo_directory._cache  # 但过期结果没有写回缓存


async def test_cache_is_bounded(directory, monkeypatch):
    monkeypatch.setattr(bo_directory, "_CACHE_MAX", 3)
    for i in range(5):
        await bo_directory.get_memberships(f"u{i}")
    assert len(bo_directory._cache) == 3
    assert "u0" not in bo_directory._cache and "u4" in bo_directory._cache


async def test_auth_error_logged_with_time_throttle(directory, monkeypatch, caplog):
    calls, state = directory
    monkeypatch.setattr(bo_directory, "_auth_error_logged_at", None)
    state["status"] = 403
    with caplog.at_level("ERROR", logger="blade_hub.auth.bo_directory"):
        for sub in ("a", "b", "c"):
            assert await bo_directory.get_memberships(sub) is None
    assert sum("memberships:read" in r.message for r in caplog.records) == 1


async def test_non_object_json_is_a_parse_failure_not_a_crash(directory):
    calls, state = directory
    assert (await bo_directory.get_memberships("u1")).org_id == "o28"
    for body in (None, [], "str", 42):
        state["payload"] = body
        assert (await bo_directory.get_memberships("u1", force=True)).org_id == "o28"  # 沿用旧值
    state["payload"] = []
    assert await bo_directory.get_memberships("u-new") is None


async def test_invalidation_bookkeeping_is_bounded():
    for i in range(10_000):
        bo_directory.invalidate(f"u{i}")
    assert isinstance(bo_directory._gen, int)  # 单个计数器，不随用户数增长


async def test_failure_backs_off_before_hitting_bo_again(directory, monkeypatch):
    calls, state = directory
    assert (await bo_directory.get_memberships("u1")).org_id == "o28"
    monkeypatch.setattr(settings, "bo_directory_cache_ttl", 0.0)  # 条目立刻过期
    state["raise"] = httpx.ConnectError("down")
    assert (await bo_directory.get_memberships("u1")).org_id == "o28"
    n = len(calls)
    for _ in range(5):  # 退避期内不再打 bo
        assert (await bo_directory.get_memberships("u1")).org_id == "o28"
    assert len(calls) == n
    # 从没成功过的人：失败后同样退避，返回 None 但不打 bo
    assert await bo_directory.get_memberships("u7") is None
    n = len(calls)
    assert await bo_directory.get_memberships("u7") is None
    assert len(calls) == n
    # 退避过后恢复（把退避设为 0 再失败一次，让条目立刻可刷新）
    monkeypatch.setattr(bo_directory, "_FAIL_BACKOFF", 0.0)
    assert await bo_directory.get_memberships("u7", force=True) is None
    state["raise"] = None
    assert (await bo_directory.get_memberships("u7")).org_id == "o28"


async def test_invalidate_during_inflight_failure_does_not_restore_stale(directory, monkeypatch):
    import asyncio

    calls, state = directory
    assert (await bo_directory.get_memberships("u1")).org_id == "o28"
    monkeypatch.setattr(settings, "bo_directory_cache_ttl", 0.0)
    started, release = asyncio.Event(), asyncio.Event()

    class HangThenFail(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request):
            started.set()
            await release.wait()
            raise httpx.ConnectError("down")

    monkeypatch.setattr(bo_directory, "_client", lambda: httpx.AsyncClient(transport=HangThenFail()))
    task = asyncio.create_task(bo_directory.get_memberships("u1"))
    await started.wait()
    bo_directory.invalidate("u1")
    release.set()
    await task
    assert "u1" not in bo_directory._cache  # 失败回退也不能把失效前的值写回


async def test_non_list_teams_or_assignments_is_a_parse_failure(directory):
    calls, state = directory
    assert (await bo_directory.get_memberships("u1")).team_ids == {"t-1", "t-2"}
    for bad in ({"teams": {"id": "t-1"}}, {"teams": "t-1"}, {"assignments": "x"}, {"teams": ["t-1"]}, {"teams": [{"name": "no id"}]}, {"assignments": ["x"]}, {"assignments": [{"role": "org_admin"}]}):
        state["payload"] = {**PAYLOAD, **bad}
        m = await bo_directory.get_memberships("u1", force=True)
        assert m.team_ids == {"t-1", "t-2"} and m.assignments[0].scope_id == "o28"  # 沿用旧值
    state["payload"] = {**PAYLOAD, "teams": None}  # 缺省/null 可以：就是没有 Team
    assert (await bo_directory.get_memberships("u1", force=True)).team_ids == set()


async def test_concurrent_lookups_share_one_request(directory, monkeypatch):
    import asyncio

    calls, _ = directory
    gate = asyncio.Event()

    class Slow(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request):
            calls.append(request)
            await gate.wait()
            return httpx.Response(200, json=PAYLOAD)

    monkeypatch.setattr(bo_directory, "_client", lambda: httpx.AsyncClient(transport=Slow()))
    tasks = [asyncio.create_task(bo_directory.get_memberships("u1")) for _ in range(5)]
    await asyncio.sleep(0.01)
    gate.set()
    results = await asyncio.gather(*tasks)
    assert all(r is not None and r.org_id == "o28" for r in results)
    assert len(calls) == 1  # 五个并发只打了一次 bo
    assert "u1" not in bo_directory._inflight  # 结束后清理


async def test_sub_mismatch_is_a_parse_failure(directory):
    calls, state = directory
    assert (await bo_directory.get_memberships("u1")).org_id == "o28"
    state["keep_sub"] = True
    state["payload"] = {**PAYLOAD, "sub": "someone-else", "org_id": "o15"}
    assert (await bo_directory.get_memberships("u1", force=True)).org_id == "o28"  # 沿用旧值
    state["payload"] = {**PAYLOAD, "sub": None}  # 没带 sub 的响应仍接受
    assert (await bo_directory.get_memberships("u1", force=True)).org_id == "o28"


async def test_lookup_after_invalidate_does_not_join_pre_invalidation_refresh(directory, monkeypatch):
    import asyncio

    calls, _ = directory
    gate = asyncio.Event()

    class Slow(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request):
            calls.append(request)
            await gate.wait()
            return httpx.Response(200, json={**PAYLOAD, "sub": "u1", "org_id": "old"})

    monkeypatch.setattr(bo_directory, "_client", lambda: httpx.AsyncClient(transport=Slow()))
    old = asyncio.create_task(bo_directory.get_memberships("u1"))
    await asyncio.sleep(0.01)
    bo_directory.invalidate("u1")  # Team 变了
    # 失效后到达的查询必须自己发一次新请求，不能搭失效前那趟的便车
    new = asyncio.create_task(bo_directory.get_memberships("u1"))
    await asyncio.sleep(0.01)
    assert len(calls) == 2
    gate.set()
    await old
    assert (await new) is not None


async def test_refresh_uses_generation_captured_with_snapshot(directory, monkeypatch):
    calls, state = directory
    assert (await bo_directory.get_memberships("u1")).org_id == "o28"
    snapshot = bo_directory._cache["u1"]
    gen_at_snapshot = bo_directory._gen
    bo_directory.invalidate("u1")  # task 排上了但还没跑：期间发生失效
    state["raise"] = httpx.ConnectError("down")
    value, ok = await bo_directory._refresh("u1", snapshot, gen_at_snapshot)
    assert value.org_id == "o28" and ok is False  # 这次调用照样返回旧值，并标明不是 bo 的答复
    assert "u1" not in bo_directory._cache  # 但旧快照没有被写回缓存


async def test_subject_is_percent_encoded_in_path(directory):
    calls, state = directory
    state["keep_sub"] = True
    state["payload"] = {**PAYLOAD, "sub": "alice#legacy/x?y"}
    m = await bo_directory.get_memberships("alice#legacy/x?y")
    assert m is not None and m.org_id == "o28"
    assert calls[-1].url.raw_path.decode() == "/api/v1/internal/users/alice%23legacy%2Fx%3Fy/memberships"


# ---- get_memberships_checked / fresh：分清"bo 说没有这个人"和"bo 答不上来" ----


async def test_checked_cold_cache_and_bo_refuses(directory):
    # 226 上的实况：服务密钥没有 memberships:read，bo 一律 403，从没成功过
    _, state = directory
    state["status"] = 403
    for force in (False, True):
        with pytest.raises(bo_directory.DirectoryUnavailable):
            await bo_directory.get_memberships_checked("u1", force=force)
    assert await bo_directory.get_memberships("u1") is None  # 老接口分不清，所以才有 checked


async def test_checked_404_is_an_answer_not_an_outage(directory):
    _, state = directory
    state["status"] = 404
    assert await bo_directory.get_memberships_checked("ghost") is None
    assert await bo_directory.get_memberships_fresh("ghost") is None


async def test_checked_uses_stale_value_for_reads_but_never_for_forced_lookups(directory, monkeypatch):
    calls, state = directory
    assert (await bo_directory.get_memberships_checked("u1")).org_id == "o28"
    assert (await bo_directory.get_memberships_checked("u1")).org_id == "o28" and len(calls) == 1  # 好缓存

    monkeypatch.setattr(settings, "bo_directory_cache_ttl", 0.0)  # 过期了，而 bo 挂了
    state["raise"] = httpx.ConnectError("down")
    assert (await bo_directory.get_memberships_checked("u1")).org_id == "o28"  # 只读：沿用旧值
    assert (await bo_directory.get_memberships_checked("u1")).org_id == "o28"  # 退避窗口内同样
    with pytest.raises(bo_directory.DirectoryUnavailable):  # 授权判断：不沿用
        await bo_directory.get_memberships_fresh("u1")
    with pytest.raises(bo_directory.DirectoryUnavailable):  # 提权读：也不沿用
        await bo_directory.get_memberships_checked("u1", stale_ok=False)

    state["raise"] = None
    assert (await bo_directory.get_memberships_fresh("u1")).org_id == "o28"  # bo 恢复


async def test_forced_lookup_failing_after_invalidate_is_not_mistaken_for_an_answer(directory, monkeypatch):
    import asyncio

    _, state = directory
    assert (await bo_directory.get_memberships("u1")).org_id == "o28"
    assert (await bo_directory.get_memberships("u2")).org_id == "o28"
    started, release = asyncio.Event(), asyncio.Event()

    class HangThenFail(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request):
            started.set()
            await release.wait()
            raise httpx.ConnectError("down")

    monkeypatch.setattr(bo_directory, "_client", lambda: httpx.AsyncClient(transport=HangThenFail()))
    # 飞行期间被 invalidate（自己的，或别人的）：失败回退的旧值不进缓存，但也绝不能当成 bo 的答复
    for victim in ("u1", "u2"):
        started.clear()
        release.clear()
        task = asyncio.create_task(bo_directory.get_memberships_fresh("u1"))
        await started.wait()
        bo_directory.invalidate(victim)
        release.set()
        with pytest.raises(bo_directory.DirectoryUnavailable):
            await task
        monkeypatch.undo()
        monkeypatch.setattr(bo_directory, "optional_service_url", lambda name: "http://bo" if name == "oauth" else None)
        monkeypatch.setattr(settings, "license_service_token", "bk-test")
        monkeypatch.setattr(
            bo_directory, "_client",
            lambda: httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={**PAYLOAD, "sub": r.url.path.rstrip("/").split("/")[-2]}))),
        )
        assert (await bo_directory.get_memberships("u1", force=True)).org_id == "o28"
        monkeypatch.setattr(bo_directory, "_client", lambda: httpx.AsyncClient(transport=HangThenFail()))


async def test_checked_when_directory_is_disabled(monkeypatch):
    monkeypatch.setattr(bo_directory, "optional_service_url", lambda name: None)
    with pytest.raises(bo_directory.DirectoryUnavailable):
        await bo_directory.get_memberships_checked("u1")


async def test_checked_without_stale_still_uses_a_good_cache(directory):
    # stale_ok=False 只拒故障期间沿用的旧值；TTL 内的有效答复照用，不多打 bo
    calls, _ = directory
    assert (await bo_directory.get_memberships_checked("u1", stale_ok=False)).org_id == "o28"
    assert (await bo_directory.get_memberships_checked("u1", stale_ok=False)).org_id == "o28" and len(calls) == 1


async def test_display_and_team_names_tolerate_malformed_directory_payloads(monkeypatch):
    """bo 返回合法 JSON 但形状不对（顶层数组、items 不是列表、项不是对象）：按取不到处理，不抛。"""
    for payload in ([{"id": "x"}], {"items": 5}, {"items": ["bad", {"id": "s1", "display_name": "甲"}]}, None):
        async def _fake(method, path, **kw):
            return payload

        monkeypatch.setattr(bo_directory, "_get_json", _fake)
        names = await bo_directory.display_names(["s1"])
        ok = isinstance(payload, dict) and isinstance(payload.get("items"), list)
        assert names == ({"s1": "甲"} if ok else {})
    for payload in ([1], {"team": 5}, {"team": {"name": 7}}, None):
        async def _fake_team(method, path, **kw):
            return payload

        monkeypatch.setattr(bo_directory, "_get_json", _fake_team)
        assert await bo_directory.team_names(["t1"]) == {}


async def test_team_names_looks_up_only_the_given_ids(monkeypatch):
    """只查给定的 Team（去重、不区分大小写），不拉整个公司的列表——Team 再多也不会漏名字。"""
    asked: list[str] = []

    async def _fake(method, path, **kw):
        asked.append(path)
        return {"team": {"id": path.rsplit("/", 1)[-1], "name": "名-" + path.rsplit("/", 1)[-1]}}

    monkeypatch.setattr(bo_directory, "_get_json", _fake)
    got = await bo_directory.team_names(["T-1", "t-1", "t-2", ""])
    assert got == {"t-1": "名-t-1", "t-2": "名-t-2"} and sorted(asked) == ["/teams/t-1", "/teams/t-2"]


async def test_team_names_caps_concurrent_lookups(monkeypatch):
    """一页里很多不同的 Team：同时在飞的 bo 请求不超过上限。"""
    import asyncio

    inflight = peak = 0

    async def _fake(method, path, **kw):
        nonlocal inflight, peak
        inflight += 1
        peak = max(peak, inflight)
        await asyncio.sleep(0.01)
        inflight -= 1
        return {"team": {"name": "n"}}

    monkeypatch.setattr(bo_directory, "_get_json", _fake)
    got = await bo_directory.team_names([f"t{i}" for i in range(30)])
    assert len(got) == 30 and peak <= bo_directory._TEAM_LOOKUP_CONCURRENCY


async def test_team_names_gives_up_after_budget(monkeypatch):
    """bo 卡住：到时间就返回已查到的，没查到的不在结果里（调用方退回 id），不把审计页拖住。"""
    import asyncio

    async def _fake(method, path, **kw):
        if path.endswith("slow"):
            await asyncio.sleep(10)
        return {"team": {"name": "n"}}

    monkeypatch.setattr(bo_directory, "_get_json", _fake)
    monkeypatch.setattr(bo_directory, "_TEAM_LOOKUP_BUDGET", 0.2)
    assert await bo_directory.team_names(["fast", "slow"]) == {"fast": "n"}
