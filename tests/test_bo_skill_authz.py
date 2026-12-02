"""Hub management against the bo authorization HTTP contract."""

import base64
import json
from contextlib import asynccontextmanager
from types import SimpleNamespace

import httpx
import pytest
from blade_auth_client import Assignment
from fastapi import HTTPException, Request

from blade_hub import pool_featured, skill_archive, skill_authz
from blade_hub.auth import bo_authz, setup
from blade_hub.auth.bo_directory import Memberships
from blade_hub.config import settings
from blade_hub.gitea import access as access_api
from blade_hub.models import SkillDetail
from blade_hub.routers import featured, skill_sharing, skills

BASE = "http://bo.test/api/v1/internal/authorization"
COMPANY = "hub.company_skill"
POOL = "hub.pool_featured"
PLATFORM = "hub.platform"
GLOBAL_CONTEXT = {"type": "global"}
ORG_CONTEXT = {"type": "org", "pool_id": "p1", "org_id": "O28"}
POOL_CONTEXT = {"type": "pool", "pool_id": "p1"}


async def _unprojected_org(*_, **__):
    return None


def _access(*, org_admin=False, pool_admin=False, token="real-user-token"):
    return SimpleNamespace(
        user=SimpleNamespace(id="u1"),
        client=SimpleNamespace(get_org=_unprojected_org),
        tenant=SimpleNamespace(org_id="O28", pool_id="p1", is_org_admin=org_admin, is_pool_admin=pool_admin),
        user_token=token, token="gitea-pat", is_authenticated=True, can_write=True, is_admin=False,
    )


@pytest.fixture
async def bo(monkeypatch, respx_mock):
    monkeypatch.setattr(bo_authz, "_key_error_logged", False)
    monkeypatch.setattr(type(settings), "auth_enabled", lambda self: True)
    monkeypatch.setattr(settings, "license_service_token", "service-key")
    monkeypatch.setattr(settings, "gitea_admin_token", "ADMIN")
    monkeypatch.setenv("BLADE_SERVICE_OAUTH_URL", "http://bo.test")
    monkeypatch.setattr(setup, "get_auth", lambda: SimpleNamespace(config=SimpleNamespace(
        oauth=SimpleNamespace(mock=False, client_id="blade-hub-client"),
    )))
    monkeypatch.setattr(skill_authz, "get_user_db", lambda: SimpleNamespace(get_provider_sub=lambda _: "sub"))
    state = SimpleNamespace(
        allowed=set(), points={}, calls=[], definition_response=None, definition_responses={}, check_response=None,
        membership=Memberships("sub", "p1", "O28", "org", "active", (), (
            Assignment(role="pool_admin", scope_type="pool", scope_id="p1"),
            Assignment(role="org_admin", scope_type="org", scope_id="O28"),
        )),
    )

    async def membership(sub, *, force, stale_ok):
        return state.membership

    monkeypatch.setattr(skill_authz.bo_directory, "directory_enabled", lambda: True)
    monkeypatch.setattr(skill_authz.bo_directory, "get_memberships_checked", membership)

    def definitions(request):
        data = json.loads(request.content)
        state.calls.append(("define", data["key"], data["context_types"], data["actions"]))
        assert request.headers["X-API-Key"] == "service-key"
        return (
            state.definition_responses.get(data["key"]) or state.definition_response
            or httpx.Response(200, json={**data, "status": "active", "revision": 1})
        )

    def get_point(request):
        point = state.points.get(request.url.params["object_id"])
        return httpx.Response(200, json=point) if point else httpx.Response(404, json={"error": "not_found"})

    def publish(request):
        data = json.loads(request.content)
        state.calls.append(("publish", data["resource"], data["context"]))
        point = state.points[data["object_id"]] = {**data, "revision": 1}
        return httpx.Response(200, json=point)

    def check(request):
        data = json.loads(request.content)
        state.calls.append(("check", data["resource"]))
        assert request.headers["Authorization"] == "Bearer real-user-token"
        assert request.headers["X-API-Key"] == "service-key"
        if state.check_response is not None:
            return state.check_response
        point = state.points.get(data["object_id"])
        if point is None:
            return httpx.Response(404, json={"error": "not_found"})
        context = point["context"]
        if (data["action"], tuple(context.items())) not in state.allowed:
            return httpx.Response(403, json={"error": "permission_denied"})
        return httpx.Response(200, json={**point, "allowed": True, "object_revision": 1})

    respx_mock.put(f"{BASE}/resources").mock(side_effect=definitions)
    respx_mock.get(f"{BASE}/objects").mock(side_effect=get_point)
    respx_mock.put(f"{BASE}/objects").mock(side_effect=publish)
    respx_mock.post(f"{BASE}/check").mock(side_effect=check)
    respx_mock.assert_all_called = False
    yield state
    await bo_authz.close()


def _allow(bo, resource, context):
    bo.allowed.add((f"{resource}.manage", tuple(context.items())))


async def test_custom_company_admin_revoked_with_same_token_and_lock_recheck(bo, monkeypatch):
    bo.membership = Memberships("sub", "p1", "O28", "org", "active", (), ())
    _allow(bo, COMPANY, ORG_CONTEXT)
    access = _access()

    async def owner(*_):
        return "someone-else"

    monkeypatch.setattr(skill_authz.skill_owners, "owner_of", owner)
    repo = SimpleNamespace(id=12, owner_login="org-o28")
    grant = await skill_authz.require_company_owner(
        access, None, repo, fresh=True, to="转让", action="transfer", org_admin_too=True, recorded_only=True,
    )
    assert grant.on_behalf
    assert await skill_authz.admin_read_token(access, "org-o28") == "ADMIN"
    assert await skill_authz.admin_read_token(access, "org-other") is None
    bo.allowed.clear()
    assert await skill_authz.admin_read_token(access, "org-o28") is None
    with pytest.raises(HTTPException) as exc:
        await skill_authz.still_allowed(None, access, grant, repo)
    assert exc.value.status_code == 403


async def test_pool_action_only_allows_own_pool_and_does_not_grant_company(bo):
    _allow(bo, POOL, POOL_CONTEXT)
    assert await pool_featured.is_curator(_access(), "pool-p1", fresh=True)
    assert not await pool_featured.is_curator(_access(), "pool-p2", fresh=True)
    assert await skill_authz.admin_read_token(_access(pool_admin=True), "org-o28") is None
    assert ("check", COMPANY) in bo.calls
    bo.allowed.clear()
    assert await pool_featured.manageable_pools(_access(pool_admin=True)) == []


async def test_read_and_write_during_outage_then_recover(bo):
    bo.definition_response = httpx.Response(503)
    access = _access(org_admin=True, pool_admin=True)
    assert await skill_authz.admin_read_token(access, "org-o28") is None
    with pytest.raises(HTTPException) as exc:
        await pool_featured.require_curator(access)
    assert exc.value.status_code == 503
    bo.definition_response = None
    _allow(bo, COMPANY, ORG_CONTEXT)
    assert await skill_authz.admin_read_token(access, "org-o28") == "ADMIN"
    bo.check_response = httpx.Response(503)
    assert await skill_authz.admin_read_token(access, "org-o28") is None
    with pytest.raises(HTTPException) as exc:
        await skill_authz.admin_read_token(access, "org-o28", fresh=True)
    assert exc.value.status_code == 503


@pytest.mark.parametrize("missing_scope", ["authorization:publish:hub", "authorization:check"])
async def test_missing_key_scope_refuses_legacy_and_logs_once(bo, caplog, missing_scope):
    if missing_scope == "authorization:publish:hub":
        bo.definition_response = httpx.Response(403, json={"error": "permission_denied"})
    else:
        bo.check_response = httpx.Response(403, json={"error": "insufficient_scope", "required": missing_scope})
    access = _access(org_admin=True, pool_admin=True)
    assert await skill_authz.admin_read_token(access, "org-o28", fresh=True) is None
    assert not await pool_featured.is_curator(access, fresh=True)
    logs = [r for r in caplog.records if r.levelname == "ERROR" and missing_scope in r.message]
    assert len(logs) == 1


@pytest.mark.parametrize("body,expected_legacy", [
    ({"error": "not_found", "message": "not found"}, True),
    ("404 page not found", True),
    ({"error": "not_found"}, False),
])
async def test_definition_route_404_differs_from_missing_application(bo, body, expected_legacy):
    bo.definition_response = httpx.Response(404, **({"text": body} if isinstance(body, str) else {"json": body}))
    access = _access(org_admin=True, pool_admin=True)
    assert (await skill_authz.admin_read_token(access, "org-o28", fresh=True) == "ADMIN") is expected_legacy
    assert await pool_featured.is_curator(access, fresh=True) is expected_legacy


@pytest.mark.parametrize("has_route", [False, True])
async def test_old_frontend_requires_verified_missing_route(bo, respx_mock, has_route):
    bo.definition_response = httpx.Response(200, headers={"Content-Type": "text/html"}, text="<html></html>")
    paths = {"/api/v1/internal/licenses": {"get": {}}}
    if has_route:
        paths["/api/v1/internal/authorization/resources"] = {"put": {}}
    respx_mock.get("http://bo.test/api/openapi.json").respond(200, json={
        "info": {"title": "Blade OAuth (full: routes + rich annotations)"}, "paths": paths,
    })
    access = _access(org_admin=True)
    assert (await skill_authz.admin_read_token(access, "org-o28") == "ADMIN") is not has_route


async def test_route_loss_after_registration_started_does_not_enable_legacy(bo):
    bo.definition_response = httpx.Response(403, json={"error": "permission_denied"})
    access = _access(org_admin=True)
    assert await skill_authz.admin_read_token(access, "org-o28") is None
    bo.definition_response = httpx.Response(404, text="404 page not found")
    assert await skill_authz.admin_read_token(access, "org-o28") is None


async def test_point_deleted_after_registration_is_recreated_and_rechecked(bo):
    _allow(bo, COMPANY, ORG_CONTEXT)
    access = _access(org_admin=True)
    assert await skill_authz.admin_read_token(access, "org-o28", fresh=True) == "ADMIN"
    assert set(bo.points) == {
        "point-fe3f50fa518d5a20554247848b3dad3bce127b8b89100d7076118521a69c5533",
    }
    assert ("define", "hub.platform", ["global"], ["hub.platform.manage"]) in bo.calls
    bo.points.clear()
    bo.calls.clear()
    assert await skill_authz.admin_read_token(access, "org-o28", fresh=True) == "ADMIN"
    assert bo.calls == [("check", COMPANY), ("publish", COMPANY, ORG_CONTEXT), ("check", COMPANY)]


@pytest.mark.parametrize("mock", [False, True], ids=["auth-disabled", "mock-auth"])
async def test_non_real_auth_keeps_legacy_behavior(bo, monkeypatch, mock):
    if mock:
        auth = setup.get_auth()
        auth.config.oauth.mock = True
        monkeypatch.setattr(setup, "get_auth", lambda: auth)
    else:
        monkeypatch.setattr(type(settings), "auth_enabled", lambda self: False)
    access = _access(org_admin=True, pool_admin=True, token=None)
    assert await skill_authz.admin_read_token(access, "org-o28") == "ADMIN"
    assert await pool_featured.is_curator(access, fresh=True)
    assert bo.calls == []


async def test_sidebar_and_membership_for_custom_company_admin(bo, monkeypatch):
    bo.membership = Memberships("sub", "p1", "O28", "org", "active", (), ())
    _allow(bo, COMPANY, ORG_CONTEXT)

    async def pending(*_):
        return [object()]

    monkeypatch.setattr(skill_sharing, "_live_pending", pending)
    result = await skill_sharing.admin_roles(access=_access(), session=None)
    assert (result.org_admin, result.pending) == (True, 1)
    detail = SkillDetail(id="org-o28/demo", name="demo", description="", content="")
    assert (await skills._limit_scope_panel(detail, _access())).can_transfer
    archive = SimpleNamespace(org="org-o28", owner_user_id="someone-else")
    assert await skill_archive.can_manage(None, _access(), archive, fresh=False)
    assert await skill_authz.admin_read_token(_access(token=None), "org-o28") is None

    bo.membership = Memberships("sub", "p1", "other-company", "org", "active", (), ())
    assert await skill_authz.admin_read_token(_access(), "org-o28", fresh=True) is None
    assert not (await skills._limit_scope_panel(detail, _access())).can_transfer
    assert not await skill_archive.can_manage(None, _access(), archive, fresh=True)


async def test_legacy_reprobes_after_upgrade(bo, monkeypatch):
    from time import monotonic

    now = monotonic()
    monkeypatch.setattr(bo_authz, "monotonic", lambda: now, raising=False)
    bo.definition_response = httpx.Response(404, text="404 page not found")
    access = _access(org_admin=True)
    assert await skill_authz.admin_read_token(access, "org-o28", fresh=True) == "ADMIN"
    bo.definition_response = None
    initial_calls = list(bo.calls)
    assert await skill_authz.admin_read_token(access, "org-o28", fresh=True) == "ADMIN"
    assert bo.calls == initial_calls
    now += 61
    assert await skill_authz.admin_read_token(access, "org-o28", fresh=True) is None
    assert ("check", COMPANY) in bo.calls


@pytest.mark.parametrize("resource", ["hub.platform", POOL, COMPANY])
@pytest.mark.parametrize("disabled", [False, True], ids=["conflict", "disabled"])
async def test_invalid_registration_only_denies_its_resource(bo, caplog, resource, disabled):
    bo.definition_responses[resource] = (
        httpx.Response(200, json={"key": resource, "status": "disabled"})
        if disabled else httpx.Response(409, json={"error": "authorization_revision_conflict"})
    )
    _allow(bo, COMPANY, ORG_CONTEXT)
    _allow(bo, POOL, POOL_CONTEXT)
    access = _access()
    for _ in range(2):
        assert (await skill_authz.admin_read_token(access, "org-o28", fresh=True) == "ADMIN") is (resource != COMPANY)
        assert await pool_featured.is_curator(access, fresh=True) is (resource != POOL)
    assert sum(record.levelname == "ERROR" and resource in record.message for record in caplog.records) == 1


@pytest.mark.parametrize("missing", ["url", "key"])
async def test_missing_internal_config_keeps_legacy(bo, monkeypatch, missing):
    if missing == "url":
        monkeypatch.delenv("BLADE_SERVICE_OAUTH_URL")
    else:
        monkeypatch.setattr(settings, "license_service_token", "")
    monkeypatch.setattr(skill_authz.bo_directory, "directory_enabled", lambda: False)
    access = _access(org_admin=True, pool_admin=True)
    assert await skill_authz.admin_read_token(access, "org-o28", fresh=True) == "ADMIN"
    assert await pool_featured.is_curator(access, fresh=True)
    assert bo.calls == []


@pytest.mark.parametrize("pool_id", ["p1", None])
async def test_platform_pool_listing_when_own_action_is_denied(bo, monkeypatch, pool_id):
    _allow(bo, PLATFORM, GLOBAL_CONTEXT)
    access = _access()
    access.tenant.pool_id = pool_id

    async def no_own_curator(*_, **__):
        return False

    monkeypatch.setattr(pool_featured, "is_curator", no_own_curator)

    async def projected(*_):
        return True

    async def list_orgs(**_):
        return [SimpleNamespace(username="pool-p2", visibility="private", full_name="Other")]

    access.client = SimpleNamespace(list_all_orgs_page=list_orgs)
    monkeypatch.setattr(pool_featured, "_owned_by_site_admins", projected)
    result = await featured.list_pools(access)
    assert result.can_switch
    assert [p.pool_org for p in result.pools] == ["pool-p2"]


@pytest.mark.parametrize("operation", ["curate", "recurate", "preset", "delete", "platform-delete"])
@pytest.mark.parametrize("status", [403, 503])
async def test_waiting_for_name_lock_rechecks_permission(bo, monkeypatch, operation, status):
    _allow(bo, COMPANY, ORG_CONTEXT)
    _allow(bo, POOL, POOL_CONTEXT)
    if operation == "platform-delete":
        _allow(bo, PLATFORM, GLOBAL_CONTEXT)
        monkeypatch.setattr(skills, "_skill_presets", lambda: ["featured"])
    user = _access().user

    @asynccontextmanager
    async def revoked_while_waiting(*_):
        bo.allowed.clear()
        if status == 503:
            bo.check_response = httpx.Response(503)
        yield

    repo = SimpleNamespace(owner_login="pool-p1", name="skill--demo", id=2, description="demo")

    async def get_repo(*_, **__):
        return repo

    async def write(*_, **__):
        pytest.fail("operation reached a write after losing authorization")

    async def no_audit(*_, **__):
        pass

    async def projected(*_, **__):
        return "pool-p1"

    async def source(*_):
        return SimpleNamespace(owner_login="alice", name="skill--demo", id=1, description="demo")

    async def get_item(*_):
        return SimpleNamespace(source_org="alice", source_name="demo", source_repo_id=1)

    async def no_policy(*_):
        return None

    client = SimpleNamespace(get_repo=get_repo, create_repo_in_org=write, delete_repo=write)
    sample = access_api.SkillsAccess(client, "gitea-pat", user, "alice", tenant=access_api.Tenant(
        pool_id="p1", org_id="O28",
    ), user_token="real-user-token")
    session = SimpleNamespace(get=get_item)
    monkeypatch.setattr(featured.skill_scopes, "name_lock", revoked_while_waiting)
    monkeypatch.setattr(featured.skill_audit, "record", no_audit)
    monkeypatch.setattr(pool_featured, "projected_pool_org", projected)
    monkeypatch.setattr(featured, "_read_source", source)
    monkeypatch.setattr(featured, "_copy_content", write)
    monkeypatch.setattr(featured.company_presets, "policy", no_policy)
    monkeypatch.setattr(featured.company_presets, "validate_source", source)
    monkeypatch.setattr(featured.company_presets, "freeze", write)
    assert not skill_archive.enabled()
    with pytest.raises(HTTPException) as exc:
        if operation == "curate":
            await featured.curate(featured.CurateRequest(source_id="alice/demo"), sample, session)
        elif operation == "recurate":
            await featured.recurate("demo", sample, session)
        elif operation == "preset":
            await featured._edit_company_preset(sample, session, "org-o28/demo", True, featured.CompanyPresetBaseline())
        elif operation == "platform-delete":
            await skills.delete_skill("featured", "demo", sample, session)
        else:
            await skills.delete_skill("pool-p1", "demo", sample, session)
    assert exc.value.status_code == status


@pytest.mark.parametrize("view", ["archive", "overview"])
async def test_read_checks_are_shared_only_inside_request(bo, monkeypatch, view):
    _allow(bo, COMPANY, ORG_CONTEXT)
    user = _access().user

    async def resolve(request):
        request.state.blade_auth_claims = SimpleNamespace(org_id="O28", pool_id="p1")
        request.state.blade_auth_token = "real-user-token"
        return user

    async def repos(*_, **__):
        return []

    class Rows(list):
        def all(self):
            return self

    async def query(*_):
        if view == "archive":
            return Rows([SimpleNamespace(org="org-o28", owner_user_id="someone-else")] * 3)
        return Rows()

    async def team_names(*_):
        return {}

    client = SimpleNamespace(list_repos_in_org=repos)
    session = SimpleNamespace(exec=query)
    monkeypatch.setattr(access_api, "_resolve_current_user", resolve)
    monkeypatch.setattr(access_api, "get_gitea_client", lambda: client)
    monkeypatch.setattr(skill_sharing, "get_user_db", lambda: SimpleNamespace(usernames_by_ids=lambda _: {}))
    monkeypatch.setattr(skill_sharing.bo_directory, "team_names", team_names)

    request = Request({"type": "http"})
    access = await access_api.require_login(request)
    if view == "archive":
        assert len(await skill_archive.visible_to(session, access)) == 3
    else:
        assert not (await skill_sharing.company_overview(access, session)).entries
    assert bo.calls.count(("check", COMPANY)) == 1
    bo.allowed.clear()
    same_request = await access_api.require_login(request)
    assert await skill_authz.admin_read_token(same_request, "org-o28") == "ADMIN"
    assert await skill_authz.admin_read_token(access, "org-o28", fresh=True) is None
    next_access = await access_api.require_login(Request({"type": "http"}))
    assert await skill_authz.admin_read_token(next_access, "org-o28") is None
    assert bo.calls.count(("check", COMPANY)) == 3


async def test_check_route_loss_after_upgrade_is_unavailable(bo):
    _allow(bo, COMPANY, ORG_CONTEXT)
    access = _access(org_admin=True)
    assert await skill_authz.admin_read_token(access, "org-o28", fresh=True) == "ADMIN"
    bo.check_response = httpx.Response(404, text="404 page not found")
    with pytest.raises(HTTPException) as exc:
        await skill_authz.admin_read_token(access, "org-o28", fresh=True)
    assert exc.value.status_code == 503


@pytest.mark.parametrize("claim", [False, True])
async def test_platform_dashboard_and_kb_review_follow_live_bo(bo, monkeypatch, tmp_path, claim):
    from fastapi import FastAPI
    from blade_hub.auth import deps
    from blade_hub.database import get_session
    from blade_hub.kb import router as kb
    from blade_hub.routers import skill_stats_router

    async def resolve(request):
        user = _access().user
        deps._set_request_state(request, user=user, token="real-user-token", claims=SimpleNamespace(is_admin=claim))
        return user

    async def empty(*_):
        return []

    monkeypatch.setattr(deps, "get_auth", setup.get_auth)
    monkeypatch.setattr(deps, "_resolve_current_user", resolve)
    monkeypatch.setattr(skill_stats_router.skill_stats, "top_skills", empty)
    monkeypatch.setattr(settings, "kb_files_dir", str(tmp_path))
    monkeypatch.setattr(settings, "kb_user_quota_mb", 1)
    monkeypatch.setattr(settings, "kb_admin_quota_mb", 3)
    store = SimpleNamespace(
        get_collection=lambda kb_id: {"visibility": "pending" if kb_id == 1 else "private"},
        set_visibility=lambda *_, **__: True,
        visible_kb_ids=lambda _user, *, admin: {1, 2} if admin else {2},
        status_counts=lambda _: {},
        can_edit=lambda *_: True,
        owner_total_bytes=lambda _: 0,
        get_or_create_source=lambda *_: {},
    )

    async def quota_before_writing(*args):
        user_id, is_admin = args[-2:]
        assert await kb._quota_left(user_id, is_admin) == (1 if claim else 3) * 1024 * 1024
        return []

    monkeypatch.setattr(kb, "_upload_locked", quota_before_writing)
    monkeypatch.setattr(kb, "get_store", lambda: store)
    app = FastAPI()
    app.include_router(skill_stats_router.router)
    app.include_router(kb.router)
    app.dependency_overrides[get_session] = lambda: None
    if not claim:
        _allow(bo, PLATFORM, GLOBAL_CONTEXT)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://hub.test",
        headers={"Authorization": "Bearer real-user-token"},
    ) as client:
        expected = 403 if claim else 200
        assert (await client.get("/stats/skills/top")).status_code == expected
        assert (await client.post("/kb/admin/1/approve")).status_code == (403 if claim else 204)
        assert (await client.get("/kb/1/status")).status_code == (404 if claim else 200)
        files = {"files": ("demo.txt", b"demo")}
        assert (await client.post("/kb/2/upload", files=files)).status_code == 202
        bo.allowed.clear()
        assert (await client.get("/stats/skills/top")).status_code == 403
        bo.check_response = httpx.Response(503)
        assert (await client.get("/stats/skills/top")).status_code == 403
        assert (await client.post("/kb/admin/1/approve")).status_code == 503
        assert (await client.get("/kb/1/status")).status_code == 404
        assert (await client.post("/kb/2/upload", files=files)).status_code == 503


async def test_platform_featured_uses_live_permission_and_keeps_read_reuse(bo, monkeypatch):
    from dataclasses import replace

    async def projected(_, org=None):
        return org

    monkeypatch.setattr(pool_featured, "projected_pool_org", projected)
    monkeypatch.setattr(skills, "_skill_presets", lambda: ["featured"])
    access = access_api.SkillsAccess(
        None, "gitea-pat", _access().user, "alice", tenant=access_api.Tenant(pool_id="p1"),
        user_token="real-user-token", authz_read_checks={},
    )
    _allow(bo, PLATFORM, GLOBAL_CONTEXT)
    assert (await skills._elevate_featured(access, "featured")).token == "ADMIN"
    assert (await skills._elevate_featured(access, "pool-p2")).token == "ADMIN"
    assert await pool_featured.admin_read_token(access, "pool-p2") == "ADMIN"
    assert await pool_featured.admin_read_token(access, "pool-p3") == "ADMIN"
    assert bo.calls.count(("check", PLATFORM)) == 3
    assert ("publish", PLATFORM, GLOBAL_CONTEXT) in bo.calls
    bo.allowed.clear()
    stale = replace(access, is_admin=True, authz_read_checks={})
    assert await skills._elevate_featured(stale, "featured") is stale
    assert await skills._elevate_featured(stale, "pool-p2") is stale
    assert await pool_featured.admin_read_token(stale, "pool-p2") is None
    bo.check_response = httpx.Response(503)
    assert await pool_featured.admin_read_token(replace(stale, authz_read_checks={}), "pool-p2") is None
    with pytest.raises(HTTPException) as exc:
        await skills._elevate_featured(stale, "featured")
    assert exc.value.status_code == 503


async def test_platform_solution_deploy_and_teardown_revoke_with_same_token(bo, monkeypatch):
    from fastapi import BackgroundTasks
    from blade_hub.solutions.routers import solutions

    calls = []

    async def deployment(*_):
        return {"id": "deployed", "kind": "deployment"}

    async def teardown(deployment_id):
        calls.append(("teardown", deployment_id))

    async def repo(*_, **__):
        return SimpleNamespace(default_branch="main", description="Demo", permissions=None)

    async def read_manifest(*_):
        return "solution_type: custom"

    async def deploy(*_, **__):
        calls.append(("deploy", "demo"))
        return {"status": "deploying"}

    async def deploy_meta(_):
        return SimpleNamespace(install_required=True)

    monkeypatch.setattr(type(settings), "blade_os_enabled", lambda self: True)
    monkeypatch.setattr(solutions.blade_os, "find_deployment", deployment)
    monkeypatch.setattr(solutions.blade_os, "teardown", teardown)
    monkeypatch.setattr(solutions.blade_os, "deploy", deploy)
    monkeypatch.setattr(solutions.SolutionReader, "get_text", read_manifest)
    monkeypatch.setattr(solutions, "parse_deploy_meta", deploy_meta)
    monkeypatch.setattr(solutions, "_registry_base", lambda: "http://hub.test")
    access = _access()
    access.client = SimpleNamespace(get_repo=repo)
    request = Request({"type": "http"})
    _allow(bo, PLATFORM, GLOBAL_CONTEXT)
    assert (await solutions.deploy_solution("alice", "demo", request, BackgroundTasks(), access)).status == "deploying"
    result = await solutions.teardown_solution_deployment("alice", "demo", BackgroundTasks(), access)
    assert result.status_code == 202
    bo.allowed.clear()
    access.is_admin = True
    with pytest.raises(HTTPException) as exc:
        await solutions.teardown_solution_deployment("alice", "demo", BackgroundTasks(), access)
    assert exc.value.status_code == 403
    with pytest.raises(HTTPException) as exc:
        await solutions.deploy_solution("alice", "demo", request, BackgroundTasks(), access)
    assert exc.value.status_code == 403
    bo.check_response = httpx.Response(503)
    with pytest.raises(HTTPException) as exc:
        await solutions.deploy_solution("alice", "demo", request, BackgroundTasks(), access)
    assert exc.value.status_code == 503
    assert calls == [("deploy", "demo"), ("teardown", "deployed")]


@pytest.mark.parametrize("legacy", [False, True])
async def test_platform_admin_roles_follows_global_permission_with_legacy_fallback(bo, legacy):
    if legacy:
        bo.definition_response = httpx.Response(404, text="404 page not found")
    _allow(bo, PLATFORM, GLOBAL_CONTEXT)
    access = _access()
    access.tenant.org_id = None
    assert (await skill_sharing.admin_roles(access=access, session=None)).platform_admin is not legacy
    bo.allowed.clear()
    access.is_admin = True
    assert (await skill_sharing.admin_roles(access=access, session=None)).platform_admin is legacy


@pytest.mark.parametrize("mock", [True, False], ids=["mock-auth", "auth-disabled"])
async def test_platform_capability_for_development_modes(bo, monkeypatch, mock):
    request = Request({"type": "http"})
    if mock:
        auth = setup.get_auth()
        auth.config.oauth.mock = True
        monkeypatch.setattr(setup, "get_auth", lambda: auth)
        request.state.blade_auth_user = _access().user
    else:
        monkeypatch.setattr(type(settings), "auth_enabled", lambda self: False)
    assert await bo_authz.is_platform_admin(request, fresh=True)
    assert bo.calls == []


@pytest.mark.parametrize("fresh", [False, True])
async def test_platform_archive_requires_projection_even_for_token_pool(bo, monkeypatch, fresh):
    async def unprojected(*_):
        return None

    monkeypatch.setattr(pool_featured, "projected_pool_org", unprojected)
    _allow(bo, PLATFORM, GLOBAL_CONTEXT)
    row = SimpleNamespace(org="pool-p1", archived_by="u1")
    access = _access()
    async def rows(_):
        return SimpleNamespace(all=lambda: [row])

    session = SimpleNamespace(exec=rows)
    assert not await skill_archive.can_manage(session, access, row, fresh=fresh)
    if not fresh:
        assert not await skill_archive.visible_to(session, access)
    _allow(bo, POOL, POOL_CONTEXT)
    assert await skill_archive.can_manage(session, access, row, fresh=fresh)
    if not fresh:
        assert await skill_archive.visible_to(session, access) == [row]


@pytest.mark.parametrize("directory_down", [False, True])
async def test_own_pool_platform_grant_is_independent_of_directory(bo, monkeypatch, directory_down):
    async def projected(*_):
        return "pool-p1"

    async def directory(*_, **__):
        if directory_down:
            raise pool_featured.bo_directory.DirectoryUnavailable
        return Memberships("sub", "p2", "O28", "org", "active", (), ())

    monkeypatch.setattr(pool_featured, "projected_pool_org", projected)
    monkeypatch.setattr(pool_featured.bo_directory, "get_memberships_checked", directory)
    _allow(bo, PLATFORM, GLOBAL_CONTEXT)
    _allow(bo, POOL, POOL_CONTEXT)
    assert await pool_featured.is_curator(_access(), "pool-p1", fresh=True)


async def test_archiver_loses_access_to_global_preset_when_revoked(bo, monkeypatch):
    from blade_hub.gitea import service

    monkeypatch.setattr(service, "preset_org_names", lambda _: ["featured"])
    access = _access()
    access.gitea_username = "alice"
    row = SimpleNamespace(org="Featured", archived_by="u1")
    _allow(bo, PLATFORM, GLOBAL_CONTEXT)
    assert await skill_archive.can_manage(None, access, row, fresh=True)
    bo.allowed.clear()
    assert not await skill_archive.can_manage(None, access, row, fresh=True)
    assert not await skill_archive.can_manage(None, access, row, fresh=False)
    row.org = "legacy"
    assert await skill_archive.can_manage(None, access, row, fresh=True)


@pytest.mark.parametrize("legacy", [False, True])
async def test_cross_pool_manage_get_outage_preserves_only_legacy_503(bo, monkeypatch, legacy):
    async def unavailable(*_):
        raise pool_featured.bo_directory.DirectoryUnavailable

    monkeypatch.setattr(pool_featured.bo_directory, "is_platform_admin", unavailable)
    access = _access()
    access.is_admin = True
    if legacy:
        bo.definition_response = httpx.Response(404, text="404 page not found")
    else:
        bo.check_response = httpx.Response(503)
    with pytest.raises(HTTPException) as exc:
        await featured.list_featured(access, None, pool_org="pool-p2")
    assert exc.value.status_code == (503 if legacy else 403)


@pytest.mark.parametrize("legacy", [False, True])
async def test_platform_capabilities_endpoint_does_not_request_gitea_credentials(bo, monkeypatch, legacy):
    from fastapi import FastAPI
    from blade_hub.auth import deps, routes

    async def resolve(request):
        if not request.headers.get("Authorization"):
            return None
        user = _access().user
        deps._set_request_state(request, user=user, token="real-user-token", claims=SimpleNamespace(is_admin=legacy))
        return user

    def no_gitea():
        pytest.fail("platform capability must be available independently of Gitea")

    monkeypatch.setattr(deps, "_resolve_current_user", resolve)
    monkeypatch.setattr(access_api, "get_gitea_client", no_gitea)
    monkeypatch.setattr(routes, "get_auth", lambda: None)
    if legacy:
        bo.definition_response = httpx.Response(404, text="404 page not found")
    _allow(bo, PLATFORM, GLOBAL_CONTEXT)
    app = FastAPI()
    app.include_router(routes.build_auth_router())
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://hub.test") as client:
        assert (await client.get("/api/auth/capabilities")).status_code == 401
        headers = {"Authorization": "Bearer real-user-token"}
        response = await client.get("/api/auth/capabilities", headers=headers)
        if not legacy:
            bo.check_response = httpx.Response(503)
            assert (await client.get("/api/auth/capabilities", headers=headers)).json() == {"platform_admin": False}
    assert response.status_code == 200
    assert response.json() == {"platform_admin": True}


@pytest.mark.parametrize("admin_token,legacy", [("ADMIN", False), ("", False), ("ADMIN", True), ("", True)])
async def test_platform_solution_reads_use_live_grant_and_preserve_personal_visibility(bo, monkeypatch, admin_token, legacy):
    from fastapi import BackgroundTasks
    from blade_hub.solutions.models import SolutionInfo
    from blade_hub.solutions.routers import solutions

    private = SimpleNamespace(
        id=1, name="solution--private", owner_login="bob", owner_display_name=None,
        default_branch="main", description="Demo", stars_count=0, permissions=SimpleNamespace(admin=True),
    )
    personal = SimpleNamespace(
        id=2, name="solution--mine", owner_login="alice", owner_display_name=None,
        default_branch="main", description="Demo", stars_count=0, permissions=SimpleNamespace(admin=True),
    )

    async def search_repos(*, token, **_):
        assert token == admin_token == "ADMIN"
        return [private]

    async def list_my_repos(*, token, **_):
        assert token == "gitea-pat"
        return [personal]

    async def get_repo(org, name, *, token):
        if name == private.name:
            return private if token == "ADMIN" else None
        return personal

    async def read_summary(reader, *, org, solution_id):
        if solution_id == "private" and reader.token != "ADMIN":
            return None
        return SolutionInfo(id=f"{org}/{solution_id}", name=solution_id, description="Demo")

    async def read_manifest(reader, _):
        assert reader.token == "ADMIN"
        return "solution_type: custom"

    async def deploy_meta(_):
        return SimpleNamespace(install_required=True)

    async def deploy(*_, **__):
        return {"status": "deploying"}

    async def empty(*_, **__):
        return []

    monkeypatch.setattr(settings, "gitea_admin_token", admin_token)
    monkeypatch.setattr(type(settings), "blade_os_enabled", lambda self: True)
    monkeypatch.setattr(solutions.gitea_service, "preset_org_names", lambda _: [])
    monkeypatch.setattr(solutions, "parse_summary_only", read_summary)
    monkeypatch.setattr(solutions, "parse_solution", read_summary)
    monkeypatch.setattr(solutions.SolutionReader, "get_text", read_manifest)
    monkeypatch.setattr(solutions, "parse_deploy_meta", deploy_meta)
    monkeypatch.setattr(solutions, "starred_solution_full_ids", empty)
    monkeypatch.setattr(solutions.blade_os, "list_services", empty)
    monkeypatch.setattr(solutions.blade_os, "find_deployment", _unprojected_org)
    monkeypatch.setattr(solutions.blade_os, "deploy", deploy)
    monkeypatch.setattr(solutions, "_registry_base", lambda: "http://hub.test")
    access = _access()
    access.gitea_username = "alice"
    access.is_admin = legacy
    access.client = SimpleNamespace(search_repos=search_repos, list_my_repos=list_my_repos, get_repo=get_repo)
    _allow(bo, PLATFORM, GLOBAL_CONTEXT)
    if legacy:
        bo.definition_response = httpx.Response(404, text="404 page not found")
    listing = await solutions.list_solutions(org=None, offset=0, limit=10, access=access)
    expected = ([] if legacy else ["bob/private"]) if admin_token else ["alice/mine"]
    assert [row.id for row in listing.solutions] == expected
    if legacy or not admin_token:
        with pytest.raises(HTTPException) as exc:
            await solutions.get_solution("bob", "private", access)
        assert exc.value.status_code == 404
        return

    detail = await solutions.get_solution("bob", "private", access)
    assert not detail.is_owner
    assert (await solutions.get_solution_deployment("bob", "private", access)).status == "draft"
    assert (await solutions.get_solution("alice", "mine", access)).is_owner
    request = Request({"type": "http"})
    assert (await solutions.deploy_solution("bob", "private", request, BackgroundTasks(), access)).status == "deploying"
    bo.allowed.clear()
    bo.check_response = httpx.Response(503)
    with pytest.raises(HTTPException) as exc:
        await solutions.deploy_solution("bob", "private", request, BackgroundTasks(), access)
    assert exc.value.status_code == 503


@pytest.mark.parametrize("permission", ["granted", "denied", "unavailable", "legacy", "no-admin-token"])
@pytest.mark.parametrize("preview", ["files", "files/README.md", "files/roles/demo/AGENTS.md.j2", "logo"])
async def test_platform_solution_previews_use_read_grant(bo, monkeypatch, permission, preview):
    from fastapi import FastAPI
    from blade_hub.solutions.routers import solutions

    files = {
        "README.md": b"# Demo",
        "roles/demo/AGENTS.md.j2": b"Role prompt",
        "solution.yaml": b"logo: assets/brand.svg",
        "assets/brand.svg": b"<svg/>",
        ".env": b"SECRET=example",
    }
    expected_token = "ADMIN" if permission == "granted" else "gitea-pat"

    async def get_repo(org, name, *, token):
        assert (org, name) == ("bob", "solution--private")
        return SimpleNamespace(default_branch="preview") if token == "ADMIN" else None

    async def get_tree(org, name, ref, *, token):
        assert (org, name, ref, token) == ("bob", "solution--private", "preview", expected_token)
        return [{"path": path, "size": len(content), "type": "blob"} for path, content in files.items()]

    async def get_file(org, name, path, *, ref, token):
        assert (org, name, ref, token) == ("bob", "solution--private", "preview", expected_token)
        assert path != ".env"
        content = files[path]
        return SimpleNamespace(encoding="base64", content=base64.b64encode(content), size=len(content))

    access = _access()
    access.is_admin = permission != "granted"
    access.client = SimpleNamespace(get_repo=get_repo, get_tree=get_tree, get_file=get_file)
    if permission != "denied":
        _allow(bo, PLATFORM, GLOBAL_CONTEXT)
    if permission == "unavailable":
        bo.check_response = httpx.Response(503)
    if permission == "legacy":
        bo.definition_response = httpx.Response(404, text="404 page not found")
    if permission == "no-admin-token":
        monkeypatch.setattr(settings, "gitea_admin_token", "")

    app = FastAPI()
    app.include_router(solutions.router)
    app.dependency_overrides[solutions.get_skills_access] = lambda: access
    base = "/solutions/bob/private"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://hub.test") as client:
        response = await client.get(f"{base}/{preview}")
        if permission != "granted":
            assert response.status_code == 404
            if permission == "no-admin-token":
                assert bo.calls == []
            return

        assert response.status_code == 200
        assert ("check", PLATFORM) in bo.calls
        if preview == "files":
            assert {entry["path"] for entry in response.json()["files"]} == files.keys() - {".env"}
            assert (await client.get(f"{base}/files/.env")).status_code == 404
            assert (await client.get(f"{base}/files/roles/%2e%2e/README.md")).status_code == 400
        elif preview == "logo":
            assert response.content == files["assets/brand.svg"]
            assert response.headers["content-type"] == "image/svg+xml"
        else:
            assert response.json()["content"] == files[preview.removeprefix("files/")].decode()
