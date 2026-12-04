"""客户增长技能列表和展示资料契约。"""
import base64
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI, HTTPException, Response

from blade_hub import database, skill_catalog, skill_stats
from blade_hub.gitea import service
from blade_hub.gitea.access import SkillsAccess
from blade_hub.gitea.models import GiteaContent, GiteaRepo
from blade_hub.routers import skills
from blade_hub.skill_catalog_models import SkillCatalogOrg


@pytest.fixture
async def session(tmp_path, monkeypatch):
    url, engine, factory = database.create_engine_and_session_factory(tmp_path / "skills.db")
    monkeypatch.setattr(database, "database_url", url)
    monkeypatch.setattr(database, "engine", engine)
    monkeypatch.setattr(database, "async_session_factory", factory)
    await database.init_db()
    async with factory() as db:
        yield db
    await engine.dispose()


def repo(name, days=0, installs=0):
    return GiteaRepo(id=ord(name), name=f"skill--{name}", full_name=f"featured/skill--{name}",
                     topics=[], stars_count=installs,
                     updated_at=datetime.now(timezone.utc) - timedelta(days=days))


@pytest.mark.parametrize("mode,expected", [("mix", "badc"), ("installs", "abcd"), ("calls", "cbad"), ("newest", "dbac")])
@pytest.mark.parametrize("indexed", [False, True])
async def test_sort_before_page_and_all_counts(monkeypatch, session, mode, expected, indexed):
    repos = [repo("a", 90, 100), repo("b", 10, 50), repo("c", 91), repo("d")]
    monkeypatch.setattr(skills, "fetch_repos_for_listing", AsyncMock(return_value=repos))
    monkeypatch.setattr(skills, "_skill_presets", lambda: ["featured"])
    monkeypatch.setattr(skill_catalog, "ready", AsyncMock(return_value=indexed))
    if indexed:
        session.add(SkillCatalogOrg(owner_key="featured", visibility="public"))
        for candidate in repos:
            session.add(await skill_catalog._entry(SimpleNamespace(), candidate, "TOKEN"))

    for sid, day, count in [("b", 0, 50), ("c", 8, 100)]:
        session.add(skill_stats.SkillCallDaily(skill_id=f"featured/{sid}", day=skill_stats._day_n_ago(day), count=count))
    await session.commit()
    aggregate = AsyncMock(wraps=skill_stats.list_call_counts)
    monkeypatch.setattr(skill_stats, "list_call_counts", aggregate)
    for offset, name in enumerate(expected):
        result = await skills.list_skills(Response(), offset=offset, limit=1, org="featured", tab=None,
                                         sort=mode, access=SkillsAccess(SimpleNamespace(), "TOKEN", None, None),
                                         session=session)
        assert result.total == 4
        assert result.skills[0].id == f"featured/{name}"
        assert result.skills[0].recent_call_count == (50 if name == "b" else 0)
    expected_count_ids = {f"featured/{expected[-1]}"} if indexed else {f"featured/{name}" for name in "abcd"}
    assert set(aggregate.call_args.args[1]) == expected_count_ids
    assert aggregate.await_count == 4



def file_bytes(raw, **kw):
    return GiteaContent(name="showcase.json", path="showcase/showcase.json", size=len(raw),
                        encoding="base64", content=base64.b64encode(raw).decode(), **kw)


@pytest.mark.parametrize("data,valid", [
    ({"tries": ["整理发票"], "cases": [{"title": "报销单", "prompt": "整理", "image": "showcase/a.png"}]}, True),
    ({"tries": "错误", "cases": []}, False),
    ({"tries": [1], "cases": []}, False),
    ({"tries": [], "cases": [{"title": "a"}]}, False),
    *[({"tries": [], "cases": [{"title": "a", "prompt": "b", "image": p}]}, False)
      for p in ["../a.png", "showcase/../a.png", "/showcase/a.png", "showcase\\a.png", "other/a.png", "showcase//a.png"]],
])
async def test_showcase_validation(data, valid):
    access = SkillsAccess(SimpleNamespace(get_file=AsyncMock(return_value=file_bytes(json.dumps(data).encode()))), "TOKEN", None, None)
    result = await skills._read_showcase(access, "featured", "skill--a", "main")
    assert (result is not None) == valid
    if valid:
        assert result.model_dump(exclude_none=True) == data


@pytest.mark.parametrize("file", [None, file_bytes(b"{"), file_bytes(b" " * (65536 + 1)), file_bytes(b"{}", type="symlink")])
async def test_showcase_missing_invalid_large(file, caplog):
    access = SkillsAccess(SimpleNamespace(get_file=AsyncMock(return_value=file)), "TOKEN", None, None)
    assert await skills._read_showcase(access, "featured", "skill--a", "main") is None
    if file is not None:
        assert "showcase" in caplog.text


async def test_counts_seven_days_and_single_query(session, monkeypatch):
    for day, count in [(0, 1), (6, 2), (7, 4), (-1, 8)]:
        session.add(skill_stats.SkillCallDaily(skill_id="featured/a", day=skill_stats._day_n_ago(day), count=count))
    await session.commit()
    execute = AsyncMock(wraps=session.execute)
    monkeypatch.setattr(session, "execute", execute)
    assert await skill_stats.list_call_counts(session, ["featured/a", "missing"]) == {"featured/a": (15, 3)}
    execute.assert_awaited_once()


def test_fork_source_from_native_parent():
    child = repo("b")
    child.fork = True
    child.parent = repo("a").model_copy(update={"description": "发票整理\n简介"})
    summary = service.repo_to_summary(child, topics=[], gitea_username=None, starred_repo_ids=None)
    assert summary.forked_from.model_dump() == {"id": "featured/a", "display_name": "发票整理"}
    assert service.repo_to_summary(repo("c"), topics=[], gitea_username=None, starred_repo_ids=None).forked_from is None


@pytest.fixture
def image_access(monkeypatch):
    monkeypatch.setattr(skills, "_skill_presets", lambda: ["featured"])
    client = SimpleNamespace(get_file=AsyncMock(return_value=file_bytes(b"\x89PNG\r\n\x1a\nimage")))
    monkeypatch.setattr(service, "resolve_owner_name", AsyncMock(return_value=repo("a")))
    return SkillsAccess(client, "USERPAT", SimpleNamespace(id="u1"), "alice")


@pytest.mark.parametrize("extension,mime", [("png", "image/png"), ("jpg", "image/jpeg"), ("jpeg", "image/jpeg"), ("webp", "image/webp"), ("gif", "image/gif")])
async def test_image_bytes_auth_cache(image_access, extension, mime):
    response = await skills.get_showcase_image("featured", "a", f"nested/image.{extension}", image_access)
    assert response.body.startswith(b"\x89PNG")
    assert response.media_type == mime
    assert response.headers["Cache-Control"] == "private, no-store"
    image_access.client.get_file.assert_awaited_once_with("featured", "skill--a", f"showcase/nested/image.{extension}", ref="main", token="USERPAT")
    anonymous = SkillsAccess(image_access.client, "ADMIN", None, None)
    response = await skills.get_showcase_image("featured", "a", "image.png", anonymous)
    assert response.headers["Cache-Control"] == "public, max-age=300"
    with pytest.raises(HTTPException) as exc:
        await skills.get_showcase_image("private", "a", "image.png", anonymous)
    assert exc.value.status_code == 404


@pytest.mark.parametrize("path", ["../image.png", "/image.png", "nested/../../image.png", "nested\\image.png", "a//b.png", "image.svg"])
async def test_image_reject_paths(image_access, path):
    with pytest.raises(HTTPException) as exc:
        await skills.get_showcase_image("featured", "a", path, image_access)
    assert exc.value.status_code == 400
    image_access.client.get_file.assert_not_awaited()


@pytest.mark.parametrize("file,code", [(None, 404), (file_bytes(b"x", type="symlink"), 404),
    (file_bytes(b"x").model_copy(update={"size": 5 * 1024 * 1024 + 1}), 413),
    (file_bytes(b"x" * (5 * 1024 * 1024 + 1)).model_copy(update={"size": 1}), 413)])
async def test_image_reject_missing_large(image_access, file, code):
    image_access.client.get_file.return_value = file
    with pytest.raises(HTTPException) as exc:
        await skills.get_showcase_image("featured", "a", "image.png", image_access)
    assert exc.value.status_code == code


async def test_stats_failure_falls_back(monkeypatch):
    monkeypatch.setattr(skills, "_skill_presets", lambda: ["featured"])
    monkeypatch.setattr(skills, "fetch_repos_for_listing", AsyncMock(return_value=[repo("a")]))
    monkeypatch.setattr(skill_stats, "list_call_counts", AsyncMock(side_effect=RuntimeError("db down")))
    session = SimpleNamespace(rollback=AsyncMock())
    result = await skills.list_skills(Response(), offset=0, limit=100, org="featured", tab=None, sort="mix",
                                      access=SkillsAccess(SimpleNamespace(), "TOKEN", None, None), session=session)
    assert result.skills[0].call_count == result.skills[0].recent_call_count == 0
    session.rollback.assert_awaited_once()


def test_newest_fallback_and_zero_scores():
    from blade_hub.models import SkillSummary
    rows = [SkillSummary(id="old", name="old", description="", created_at="2000-01-01T00:00:00Z"),
            SkillSummary(id="new", name="new", description="", created_at="2026-01-01T00:00:00Z")]
    skills._sort_summaries(rows, "newest")
    assert [s.id for s in rows] == ["new", "old"]
    skills._sort_summaries(rows, "mix")
    assert all(s.call_count == s.recent_call_count == 0 for s in rows)


@pytest.mark.parametrize("installed,stars_error", [(False, False), (True, False), (False, True)])
async def test_detail_showcase_preserves_installed_only(monkeypatch, installed, stars_error):
    r = repo("a")
    r.fork = True
    r.parent = repo("b")
    view = service.SkillView(r, [], None, "# 正文", "main", False)
    monkeypatch.setattr(skills, "_skill_presets", lambda: ["featured"])
    monkeypatch.setattr(service, "fetch_skill_view", AsyncMock(return_value=view))
    monkeypatch.setattr(skills, "_maybe_starred_ids", AsyncMock(return_value=skills._STARS_ERROR if stars_error else ({r.id} if installed else set())))
    monkeypatch.setattr(skill_stats, "record_call", AsyncMock())
    monkeypatch.setattr(skill_stats, "call_counts", AsyncMock(return_value={}))
    client = SimpleNamespace(get_file=AsyncMock(return_value=file_bytes(b'{"tries":[],"cases":[]}')))
    detail = await skills.get_skill("featured", "a", True, SkillsAccess(client, "TOKEN", None, None), SimpleNamespace())
    assert detail.forked_from.id == "featured/b"
    if installed or stars_error:
        assert detail.showcase is not None
        skill_stats.record_call.assert_awaited_once()
    else:
        assert detail.showcase is None
        assert "尚未安装" in detail.content
        client.get_file.assert_not_awaited()
        skill_stats.record_call.assert_not_awaited()


@pytest.mark.parametrize("meta_only", [None, False, True])
@pytest.mark.parametrize("installed_only", [False, True])
@pytest.mark.parametrize("state", ["installed", "uninstalled", "stars_error", "anonymous"])
async def test_detail_metadata_http_contract(monkeypatch, meta_only, installed_only, state):

    r = repo("a", installs=12)
    r.fork = True
    r.parent = repo("b")
    view = service.SkillView(r, [], None, "# 正文", "main", False)
    monkeypatch.setattr(skills, "_skill_presets", lambda: ["featured"])
    monkeypatch.setattr(service, "fetch_skill_view", AsyncMock(return_value=view))
    starred_ids = {
        "installed": {r.id}, "uninstalled": set(),
        "stars_error": skills._STARS_ERROR, "anonymous": None,
    }[state]
    monkeypatch.setattr(skills, "_maybe_starred_ids", AsyncMock(return_value=starred_ids))
    record_call = AsyncMock()
    record_recent = AsyncMock()
    monkeypatch.setattr(skill_stats, "record_call", record_call)
    monkeypatch.setattr(skill_stats, "record_recent", record_recent)
    monkeypatch.setattr(skill_stats, "call_counts", AsyncMock(return_value={"featured/a": 7}))
    showcase = {"tries": ["整理发票"], "cases": []}
    upstream = SimpleNamespace(get_file=AsyncMock(return_value=file_bytes(json.dumps(showcase).encode())))
    user = None if state == "anonymous" else SimpleNamespace(id="u1")
    access = SkillsAccess(upstream, "TOKEN", user, "alice" if user else None)
    app = FastAPI()
    app.include_router(skills.router, prefix="/api")
    app.dependency_overrides[skills.get_skills_access] = lambda: access
    app.dependency_overrides[skills.get_session] = lambda: SimpleNamespace()
    params = {"installed_only": str(installed_only).lower()}
    if meta_only is not None:
        params["meta_only"] = str(meta_only).lower()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/api/skills/featured/a", params=params)
    assert response.status_code == 200
    detail = response.json()
    assert detail["forked_from"]["id"] == "featured/b"
    assert detail["install_count"] == 12
    assert detail["call_count"] == 7
    assert detail["is_installed"] == (None if state == "anonymous" else state == "installed")
    placeholder = installed_only and state in {"uninstalled", "anonymous"}
    if meta_only:
        assert detail["content"] == ""
    elif placeholder:
        assert "尚未安装" in detail["content"]
    else:
        assert detail["content"] == "# 正文"
    if meta_only or not placeholder:
        assert detail["showcase"] == showcase
        upstream.get_file.assert_awaited_once()
    else:
        assert detail["showcase"] is None
        upstream.get_file.assert_not_awaited()
    if meta_only or placeholder:
        record_call.assert_not_awaited()
        record_recent.assert_not_awaited()
    else:
        record_call.assert_awaited_once()
        assert record_recent.await_count == (1 if user else 0)


async def test_image_missing_repo_and_permission(image_access, monkeypatch):
    monkeypatch.setattr(service, "resolve_owner_name", AsyncMock(return_value=None))
    monkeypatch.setattr(skills, "_admin_read_token", AsyncMock(return_value=None))
    with pytest.raises(HTTPException) as exc:
        await skills.get_showcase_image("featured", "a", "image.png", image_access)
    assert exc.value.status_code == 404
    image_access.client.get_file.assert_not_awaited()


async def test_http_contract_query_validation_and_decoded_traversal(image_access):
    app = FastAPI()
    app.include_router(skills.router, prefix="/api")
    app.dependency_overrides[skills.get_skills_access] = lambda: image_access
    app.dependency_overrides[skills.get_session] = lambda: SimpleNamespace()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/api/skills?sort=wrong")
        assert response.status_code == 422
        response = await client.get("/api/skills/featured/a/showcase/%2E%2E/image.png")
        assert response.status_code == 400
        response = await client.get("/api/skills/featured/a/showcase/image.png")
        assert response.status_code == 200
        assert response.headers["content-type"] == "image/png"
        assert response.content.startswith(b"\x89PNG")
