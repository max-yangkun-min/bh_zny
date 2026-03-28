from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from skill_registry.models import SkillInfo
from skill_registry.routers import skills as skills_router_module
from skill_registry.routers.skills import router as skills_router
from skill_registry.search.document import SearchDocument
from skill_registry.search.engine import SearchEngine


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


def _tool(
    provider_id: int,
    tool_key: str,
    doc_type: str,
    name: str,
    description: str,
    health_status: str,
) -> SearchDocument:
    return SearchDocument(
        id=f"tool:{provider_id}:{tool_key}",
        doc_type=doc_type,
        name=name,
        description=description,
        text=f"{name} {description}",
        health_status=health_status,
    )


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


def test_tool_documents_are_indexed_with_type_and_health_status():
    engine = SearchEngine()
    engine.update_tools([
        _tool(
            provider_id=1,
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
        _tool(
            provider_id=1,
            tool_key="weather",
            doc_type="mcp",
            name="Weather MCP Tool",
            description="Weather forecasts",
            health_status="healthy",
        ),
        _tool(
            provider_id=2,
            tool_key="calendar",
            doc_type="openapi",
            name="Calendar API",
            description="Calendar events",
            health_status="unhealthy",
        ),
    ])

    mixed_results = engine.search("Weather", top_k=10)
    assert {result.type for result in mixed_results} == {"skill", "mcp"}

    skill_results = engine.search("Weather", top_k=10, doc_type="skill")
    assert [result.id for result in skill_results] == ["acme/weather-skill"]
    assert all(result.type == "skill" for result in skill_results)

    mcp_results = engine.search("Weather", top_k=10, doc_type="mcp")
    assert [result.id for result in mcp_results] == ["tool:1:weather"]
    assert mcp_results[0].health_status == "healthy"

    openapi_results = engine.search("Calendar", top_k=10, doc_type="openapi")
    assert [result.id for result in openapi_results] == ["tool:2:calendar"]
    assert openapi_results[0].type == "openapi"
    assert openapi_results[0].health_status == "unhealthy"

    tool_results = engine.search("Weather", top_k=10, doc_type="tool")
    assert [result.id for result in tool_results] == ["tool:1:weather"]
    assert tool_results[0].type == "mcp"

    all_results = engine.search("Weather", top_k=10, doc_type="all")
    assert {result.id for result in all_results} == {"acme/weather-skill", "tool:1:weather"}


def test_update_tools_replaces_existing_provider_documents_even_when_empty():
    engine = SearchEngine()
    engine.update_tools(
        [
            _tool(
                provider_id=1,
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

    engine.update_tools([], provider_id=1)

    assert engine.search("Weather", top_k=10) == []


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
        _tool(
            provider_id=1,
            tool_key="weather",
            doc_type="mcp",
            name="Weather MCP Tool",
            description="Weather forecasts",
            health_status="healthy",
        )
    ])

    monkeypatch.setattr(skills_router_module, "search_engine", engine)
    app = FastAPI()
    app.include_router(skills_router)

    with TestClient(app) as client:
        response = client.get("/skills/search", params={"q": "Weather", "type": "mcp"})

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 1
    assert body["results"][0]["id"] == "tool:1:weather"
    assert body["results"][0]["type"] == "mcp"
    assert body["results"][0]["health_status"] == "healthy"

    with TestClient(app) as client:
        response = client.get("/skills/search", params={"q": "Weather", "type": "tool"})

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 1
    assert body["results"][0]["id"] == "tool:1:weather"

    with TestClient(app) as client:
        response = client.get("/skills/search", params={"q": "Weather", "type": "all"})

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 2
