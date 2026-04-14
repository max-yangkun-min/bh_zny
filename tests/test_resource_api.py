"""Tests for the unified /api/resources API and /api/templates endpoints."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncGenerator, Iterator

import pytest
from fastapi.testclient import TestClient

from skill_registry import database, main
import skill_registry.auth.deps as auth_deps
from skill_registry.database import get_session


class _DummyWatcher:
    def start(self) -> None:
        return None

    def stop(self) -> None:
        return None


class _DummyHealthChecker:
    def start(self) -> None:
        return None

    async def stop(self) -> None:
        return None


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    database.configure_database("sqlite:///:memory:")
    main.app.dependency_overrides.clear()

    async def override_get_session() -> AsyncGenerator:
        async with database.async_session_factory() as session:
            yield session

    main.app.dependency_overrides[get_session] = override_get_session
    monkeypatch.setattr(main.search_engine, "init_embedding", lambda: None)
    monkeypatch.setattr(main.registry, "scan_all", lambda: None)
    monkeypatch.setattr(main.registry, "on_change", lambda callback: None)
    monkeypatch.setattr(main, "SkillWatcher", _DummyWatcher)
    monkeypatch.setattr(main, "HealthChecker", _DummyHealthChecker)
    monkeypatch.setattr(auth_deps, "get_registered_providers", lambda: [])

    with TestClient(main.app) as test_client:
        yield test_client

    main.app.dependency_overrides.clear()
    asyncio.run(database.engine.dispose())


def _auth() -> dict[str, str]:
    return {}


# ---------------------------------------------------------------------------
# Datasource CRUD
# ---------------------------------------------------------------------------

def test_create_datasource(client: TestClient):
    resp = client.post("/api/resources", headers=_auth(), json={
        "type": "datasource",
        "subtype": "db",
        "driver": "mysql",
        "name": "Order MySQL",
        "description": "Order center main DB",
        "tags": ["order"],
        "config": {
            "host": "192.168.1.100",
            "port": 3306,
            "user": "readonly",
            "password": "secret123456",
            "database": "orders",
        },
    })
    assert resp.status_code == 200
    body = resp.json()
    assert body["type"] == "datasource"
    assert body["subtype"] == "db"
    assert body["driver"] == "mysql"
    assert body["name"] == "Order MySQL"
    # Password returned in plaintext (frontend handles masking display)
    assert body["config"]["password"] == "secret123456"
    assert body["status"] == "unknown"
    assert "test_connection" in body["capabilities"]


def test_create_knowledgebase(client: TestClient):
    resp = client.post("/api/resources", headers=_auth(), json={
        "type": "knowledgebase",
        "subtype": "dify",
        "name": "Product Docs",
        "config": {
            "baseurl": "https://dify.example.com",
            "apikey": "sk-secret-key",
            "kg_name": "docs",
        },
    })
    assert resp.status_code == 200
    body = resp.json()
    assert body["type"] == "knowledgebase"
    assert body["subtype"] == "dify"
    # apikey returned in plaintext (frontend handles masking display)
    assert body["config"]["apikey"] == "sk-secret-key"


def test_create_scenario(client: TestClient):
    resp = client.post("/api/resources", headers=_auth(), json={
        "type": "scenario",
        "subtype": "scenario",
        "name": "Test Scenario",
        "description": "A test scenario",
        "tags": ["demo"],
        "extra": {
            "examples": ["How to do X?", "Steps for Y?"],
            "skills": ["acme/skill-a"],
            "image": "https://example.com/icon.png",
        },
    })
    assert resp.status_code == 200
    body = resp.json()
    assert body["type"] == "scenario"
    assert body["subtype"] == "scenario"
    assert body["name"] == "Test Scenario"
    assert body["extra"]["examples"] == ["How to do X?", "Steps for Y?"]
    assert body["extra"]["skills"] == ["acme/skill-a"]


# ---------------------------------------------------------------------------
# List with type filter
# ---------------------------------------------------------------------------

def test_list_resources_with_type_filter(client: TestClient):
    # Create a datasource
    client.post("/api/resources", headers=_auth(), json={
        "type": "datasource",
        "subtype": "db",
        "driver": "mysql",
        "name": "DS 1",
        "config": {"host": "h", "port": 3306, "user": "u", "password": "p", "database": "d"},
    })
    # Create a scenario
    client.post("/api/resources", headers=_auth(), json={
        "type": "scenario",
        "subtype": "scenario",
        "name": "Scenario 1",
    })

    # List all
    resp = client.get("/api/resources")
    assert resp.status_code == 200
    assert resp.json()["total"] == 2

    # Filter by type
    resp = client.get("/api/resources", params={"type": "datasource"})
    assert resp.json()["total"] == 1
    assert resp.json()["items"][0]["type"] == "datasource"

    resp = client.get("/api/resources", params={"type": "scenario"})
    assert resp.json()["total"] == 1
    assert resp.json()["items"][0]["type"] == "scenario"

    resp = client.get("/api/resources", params={"type": "tool"})
    assert resp.json()["total"] == 0


# ---------------------------------------------------------------------------
# Get, Update, Delete
# ---------------------------------------------------------------------------

def test_get_resource_detail(client: TestClient):
    create_resp = client.post("/api/resources", headers=_auth(), json={
        "type": "scenario",
        "subtype": "scenario",
        "name": "Detail Test",
        "description": "Testing detail endpoint",
    })
    resource_id = create_resp.json()["id"]

    resp = client.get(f"/api/resources/{resource_id}")
    assert resp.status_code == 200
    body = resp.json()
    assert body["name"] == "Detail Test"
    assert "tools" in body
    assert "health_check_logs" in body


def test_get_resource_not_found(client: TestClient):
    resp = client.get("/api/resources/9999")
    assert resp.status_code == 404


def test_update_resource(client: TestClient):
    create_resp = client.post("/api/resources", headers=_auth(), json={
        "type": "scenario",
        "subtype": "scenario",
        "name": "Before Update",
        "description": "Original",
        "tags": ["v1"],
    })
    resource_id = create_resp.json()["id"]

    resp = client.put(f"/api/resources/{resource_id}", headers=_auth(), json={
        "name": "After Update",
        "description": "Updated desc",
        "tags": ["v2"],
    })
    assert resp.status_code == 200
    body = resp.json()
    assert body["name"] == "After Update"
    assert body["description"] == "Updated desc"
    assert body["tags"] == ["v2"]


def test_delete_resource(client: TestClient):
    create_resp = client.post("/api/resources", headers=_auth(), json={
        "type": "scenario",
        "subtype": "scenario",
        "name": "To Delete",
    })
    resource_id = create_resp.json()["id"]

    resp = client.delete(f"/api/resources/{resource_id}", headers=_auth())
    assert resp.status_code == 204

    # Confirm it's gone
    resp = client.get(f"/api/resources/{resource_id}")
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# Invalid handler returns 400
# ---------------------------------------------------------------------------

def test_invalid_handler_returns_400(client: TestClient):
    resp = client.post("/api/resources", headers=_auth(), json={
        "type": "datasource",
        "subtype": "db",
        "driver": "oracle",
        "name": "Bad DB",
        "config": {},
    })
    assert resp.status_code == 400
    assert "No handler" in resp.json()["detail"]


def test_missing_required_config_returns_400(client: TestClient):
    resp = client.post("/api/resources", headers=_auth(), json={
        "type": "datasource",
        "subtype": "db",
        "driver": "mysql",
        "name": "No Config",
        "config": {},
    })
    assert resp.status_code == 400
    assert "Missing required" in resp.json()["detail"]


# ---------------------------------------------------------------------------
# Duplicate name returns 400
# ---------------------------------------------------------------------------

def test_duplicate_name_returns_400(client: TestClient):
    client.post("/api/resources", headers=_auth(), json={
        "type": "scenario",
        "subtype": "scenario",
        "name": "Unique Name",
    })
    resp = client.post("/api/resources", headers=_auth(), json={
        "type": "scenario",
        "subtype": "scenario",
        "name": "Unique Name",
    })
    assert resp.status_code == 400
    assert "already exists" in resp.json()["detail"]


# ---------------------------------------------------------------------------
# Templates
# ---------------------------------------------------------------------------

def test_list_templates(client: TestClient):
    resp = client.get("/api/templates")
    assert resp.status_code == 200
    templates = resp.json()
    # Should have at least mysql, postgresql, mcp, http, dify, s3, scenario
    assert len(templates) >= 5
    # Check a specific template key exists
    assert "datasource:db:mysql" in templates
    mysql_tpl = templates["datasource:db:mysql"]
    assert mysql_tpl["type"] == "datasource"
    assert mysql_tpl["subtype"] == "db"
    assert mysql_tpl["driver"] == "mysql"
    assert "test_connection" in mysql_tpl["capabilities"]


def test_get_specific_template(client: TestClient):
    resp = client.get("/api/templates/datasource/db", params={"driver": "mysql"})
    assert resp.status_code == 200
    tpl = resp.json()
    assert tpl["type"] == "datasource"
    assert tpl["subtype"] == "db"
    assert tpl["driver"] == "mysql"
    assert tpl["defaults"]["port"] == 3306


def test_get_template_not_found(client: TestClient):
    resp = client.get("/api/templates/datasource/db", params={"driver": "oracle"})
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# Health endpoint
# ---------------------------------------------------------------------------

def test_health_endpoint(client: TestClient):
    resp = client.get("/api/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert "resource_counts" in body
    assert "total_resources" in body


# ---------------------------------------------------------------------------
# Auth required for write operations
# ---------------------------------------------------------------------------

def test_create_requires_auth(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    import skill_registry.auth.deps as deps_module

    monkeypatch.setattr(deps_module, "get_registered_providers", lambda: ["casdoor"])
    resp = client.post("/api/resources", json={
        "type": "scenario",
        "subtype": "scenario",
        "name": "No Auth",
    })
    assert resp.status_code == 401


def test_update_requires_auth(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    import skill_registry.auth.deps as deps_module

    create_resp = client.post("/api/resources", headers=_auth(), json={
        "type": "scenario",
        "subtype": "scenario",
        "name": "Auth Test",
    })
    resource_id = create_resp.json()["id"]
    monkeypatch.setattr(deps_module, "get_registered_providers", lambda: ["casdoor"])
    resp = client.put(f"/api/resources/{resource_id}", json={"name": "Hacked"})
    assert resp.status_code == 401


def test_delete_requires_auth(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    import skill_registry.auth.deps as deps_module

    create_resp = client.post("/api/resources", headers=_auth(), json={
        "type": "scenario",
        "subtype": "scenario",
        "name": "Auth Delete",
    })
    resource_id = create_resp.json()["id"]
    monkeypatch.setattr(deps_module, "get_registered_providers", lambda: ["casdoor"])
    resp = client.delete(f"/api/resources/{resource_id}")
    assert resp.status_code == 401
