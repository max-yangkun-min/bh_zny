"""Tests for search integration with the new Resource / DiscoveredTool models."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from skill_registry.models import SkillInfo
from skill_registry.resource_models import DiscoveredTool, Resource
from skill_registry.routers import skills as skills_router_module
from skill_registry.routers.skills import router as skills_router
from skill_registry.search.document import (
    SearchDocument,
    discovered_tool_to_document,
    tool_document_id,
)
from skill_registry.search.engine import SearchEngine


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _skill(
    skill_id: str,
    name: str,
    description: str,
    content: str,
) -> SkillInfo:
    return SkillInfo(
        id=skill_id,
        name=name,
        description=description,
        content=content,
        path=Path("/tmp") / skill_id.replace("/", "_"),
    )


def _tool_doc(
    resource_id: int,
    tool_key: str,
    doc_type: str,
    name: str,
    description: str,
    health_status: str,
) -> SearchDocument:
    return SearchDocument(
        id=tool_document_id(resource_id, tool_key),
        doc_type=doc_type,
        name=name,
        description=description,
        text=f"{name} {description}",
        health_status=health_status,
    )


# ---------------------------------------------------------------------------
# discovered_tool_to_document
# ---------------------------------------------------------------------------

def test_discovered_tool_to_document_builds_correct_search_doc():
    resource = Resource(
        id=42,
        type="tool",
        subtype="mcp",
        name="Echo Provider",
        status="healthy",
    )
    tool = DiscoveredTool(
        id=1,
        resource_id=42,
        tool_key="echo",
        name="echo",
        description="Echoes input",
        input_schema_json='{"type":"object"}',
        extra_json="{}",
    )

    doc = discovered_tool_to_document(tool, resource)

    assert doc.id == "tool:42:echo"
    assert doc.doc_type == "mcp"
    assert doc.name == "echo"
    assert doc.description == "Echoes input"
    assert "echo" in doc.text
    assert doc.health_status == "healthy"


def test_tool_document_id_format():
    assert tool_document_id(7, "get:/users") == "tool:7:get:/users"


# ---------------------------------------------------------------------------
# Skill search remains backward compatible
# ---------------------------------------------------------------------------

def test_skill_search_remains_backward_compatible():
    engine = SearchEngine()
    skill = _skill(
        "acme/weather-skill",
        "Weather Skill",
        "Forecast lookup",
        "Weather forecasts and weekly outlooks",
    )

    engine.rebuild({skill.id: skill})

    results = engine.search("Weather", candidates={"acme/weather-skill"})

    assert len(results) == 1
    assert results[0].id == "acme/weather-skill"
    assert results[0].type == "skill"
    assert results[0].health_status is None


# ---------------------------------------------------------------------------
# Tool documents indexed with type and health status
# ---------------------------------------------------------------------------

def test_tool_documents_are_indexed_with_type_and_health_status():
    engine = SearchEngine()
    engine.update_tools([
        _tool_doc(
            resource_id=1,
            tool_key="echo",
            doc_type="mcp",
            name="Echo Tool",
            description="Echo input text",
            health_status="healthy",
        )
    ])

    results = engine.search("Echo")

    assert len(results) == 1
    assert results[0].id == "tool:1:echo"
    assert results[0].type == "mcp"
    assert results[0].health_status == "healthy"


# ---------------------------------------------------------------------------
# Mixed skill + tool search with type filtering
# ---------------------------------------------------------------------------

def test_mixed_skill_and_tool_search_supports_type_filtering():
    engine = SearchEngine()
    skill = _skill(
        "acme/weather-skill",
        "Weather Skill",
        "Weather forecasts",
        "Skill for weather forecasts",
    )
    engine.rebuild({skill.id: skill})
    engine.update_tools([
        _tool_doc(
            resource_id=1,
            tool_key="weather",
            doc_type="mcp",
            name="Weather MCP Tool",
            description="Weather forecasts",
            health_status="healthy",
        ),
        _tool_doc(
            resource_id=2,
            tool_key="calendar",
            doc_type="http",
            name="Calendar API",
            description="Calendar events",
            health_status="unhealthy",
        ),
    ])

    # Mixed search
    mixed_results = engine.search("Weather", top_k=10)
    assert {result.type for result in mixed_results} == {"skill", "mcp"}

    # Filter by skill only
    skill_results = engine.search("Weather", top_k=10, doc_type="skill")
    assert [result.id for result in skill_results] == ["acme/weather-skill"]

    # Filter by mcp
    mcp_results = engine.search("Weather", top_k=10, doc_type="mcp")
    assert [result.id for result in mcp_results] == ["tool:1:weather"]
    assert mcp_results[0].health_status == "healthy"

    # Filter by http
    http_results = engine.search("Calendar", top_k=10, doc_type="http")
    assert [result.id for result in http_results] == ["tool:2:calendar"]
    assert http_results[0].health_status == "unhealthy"

    # Filter by generic "tool" includes both mcp and http
    tool_results = engine.search("Weather", top_k=10, doc_type="tool")
    assert [result.id for result in tool_results] == ["tool:1:weather"]

    # "all" returns everything
    all_results = engine.search("Weather", top_k=10, doc_type="all")
    assert {result.id for result in all_results} == {"acme/weather-skill", "tool:1:weather"}


# ---------------------------------------------------------------------------
# update_tools replaces existing provider documents
# ---------------------------------------------------------------------------

def test_update_tools_replaces_existing_provider_documents_even_when_empty():
    engine = SearchEngine()
    engine.update_tools(
        [
            _tool_doc(
                resource_id=1,
                tool_key="weather",
                doc_type="mcp",
                name="Weather MCP Tool",
                description="Weather forecasts",
                health_status="healthy",
            )
        ],
        provider_id=1,
    )

    assert [result.id for result in engine.search("Weather", top_k=10)] == ["tool:1:weather"]

    # Replace with empty list
    engine.update_tools([], provider_id=1)

    assert engine.search("Weather", top_k=10) == []


# ---------------------------------------------------------------------------
# Search API passes type filter
# ---------------------------------------------------------------------------

def test_search_api_passes_type_filter(monkeypatch: pytest.MonkeyPatch):
    engine = SearchEngine()
    skill = _skill(
        "acme/weather-skill",
        "Weather Skill",
        "Weather forecasts",
        "Skill for weather forecasts",
    )
    engine.rebuild({skill.id: skill})
    engine.update_tools([
        _tool_doc(
            resource_id=1,
            tool_key="weather",
            doc_type="mcp",
            name="Weather MCP Tool",
            description="Weather forecasts",
            health_status="healthy",
        )
    ])

    # Keep registry in sync with search engine so visibility filter doesn't
    # drop the skill.
    from skill_registry.registry import registry
    monkeypatch.setattr(registry, "_skills", {skill.id: skill})
    monkeypatch.setattr(registry, "_org_map", {"acme": Path("/tmp/fake/acme/skills")})
    monkeypatch.setattr(registry, "_user_orgs", set())

    monkeypatch.setattr(skills_router_module, "search_engine", engine)
    app = FastAPI()
    app.include_router(skills_router)

    with TestClient(app) as test_client:
        response = test_client.get("/skills/search", params={"q": "Weather", "type": "mcp"})

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 1
    assert body["results"][0]["id"] == "tool:1:weather"
    assert body["results"][0]["type"] == "mcp"
    assert body["results"][0]["health_status"] == "healthy"

    with TestClient(app) as test_client:
        response = test_client.get("/skills/search", params={"q": "Weather", "type": "tool"})

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 1
    assert body["results"][0]["id"] == "tool:1:weather"

    with TestClient(app) as test_client:
        response = test_client.get("/skills/search", params={"q": "Weather", "type": "all"})

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 2


def test_search_installed_only_narrows_to_user_skills(monkeypatch: pytest.MonkeyPatch):
    """installed_only=true limits search results to skills the user has installed."""
    import sqlite3
    from skill_registry.auth.deps import optional_user_id
    from skill_registry.auth.db import UserDB

    engine = SearchEngine()
    installed_skill = _skill("acme/installed", "Installed Skill", "My skill", "My installed skill")
    other_skill = _skill("acme/other", "Other Skill", "Other skill", "Some other skill")
    engine.rebuild({s.id: s for s in [installed_skill, other_skill]})

    from skill_registry.registry import registry
    monkeypatch.setattr(registry, "_skills", {s.id: s for s in [installed_skill, other_skill]})
    monkeypatch.setattr(registry, "_org_map", {"acme": Path("/tmp/fake/acme/skills")})
    monkeypatch.setattr(registry, "_user_orgs", set())

    monkeypatch.setattr(skills_router_module, "search_engine", engine)

    app = FastAPI()
    app.include_router(skills_router)

    conn = sqlite3.connect(":memory:", check_same_thread=False)
    user_db = UserDB(Path("/tmp/unused"), conn=conn)
    user_db.install_skill("test-user", "acme", "installed")
    monkeypatch.setattr(skills_router_module, "get_user_db", lambda: user_db)

    async def _fake_user_id():
        return "test-user"

    app.dependency_overrides[optional_user_id] = _fake_user_id

    with TestClient(app) as tc:
        resp = tc.get("/skills/search", params={"q": "skill", "installed_only": "true"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 1
    assert body["results"][0]["id"] == "acme/installed"

    with TestClient(app) as tc:
        resp = tc.get("/skills/search", params={"q": "skill", "installed_only": "false"})
    assert resp.status_code == 200
    assert resp.json()["total"] == 2

    app.dependency_overrides.clear()
    conn.close()


def test_search_installed_only_without_auth_returns_all(monkeypatch: pytest.MonkeyPatch):
    """installed_only=true without a logged-in user falls back to full search."""
    from skill_registry.auth.deps import optional_user_id

    engine = SearchEngine()
    s1 = _skill("acme/a", "Weather Forecast", "weather forecasts", "weather forecasts for cities")
    s2 = _skill("acme/b", "Weather Alert", "weather alerts", "weather alerts for storms")
    engine.rebuild({s.id: s for s in [s1, s2]})

    from skill_registry.registry import registry
    monkeypatch.setattr(registry, "_skills", {s.id: s for s in [s1, s2]})
    monkeypatch.setattr(registry, "_org_map", {"acme": Path("/tmp/fake/acme/skills")})
    monkeypatch.setattr(registry, "_user_orgs", set())

    monkeypatch.setattr(skills_router_module, "search_engine", engine)

    app = FastAPI()
    app.include_router(skills_router)

    async def _no_user():
        return None

    app.dependency_overrides[optional_user_id] = _no_user

    with TestClient(app) as tc:
        resp = tc.get("/skills/search", params={"q": "weather", "installed_only": "true"})
    assert resp.status_code == 200
    assert resp.json()["total"] == 2

    app.dependency_overrides.clear()
