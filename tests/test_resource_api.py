from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncGenerator, Iterator

import pytest
from fastapi.testclient import TestClient

from skill_registry import database, main
from skill_registry.database import get_session


class _DummyWatcher:
    def start(self) -> None:
        return None

    def stop(self) -> None:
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
    monkeypatch.setattr(main.settings, "api_key", "test-api-key")

    with TestClient(main.app) as test_client:
        yield test_client

    main.app.dependency_overrides.clear()
    asyncio.run(database.engine.dispose())


def _auth() -> dict[str, str]:
    return {"Authorization": "Bearer test-api-key"}


# --- Data Sources ---

def test_data_source_crud(client: TestClient):
    # Create
    resp = client.post("/data-sources", headers=_auth(), json={
        "name": "订单MySQL",
        "description": "订单中心主库",
        "tags": ["order"],
        "subtype": "db",
        "driver": "mysql",
        "config": {"host": "192.168.1.100", "port": 3306, "user": "readonly", "password": "secret123456"},
    })
    assert resp.status_code == 200
    body = resp.json()
    assert body["name"] == "订单MySQL"
    assert body["subtype"] == "db"
    assert body["driver"] == "mysql"
    assert body["type"] == "datasource"
    assert "secret123456" not in json.dumps(body["config"])  # password masked
    assert "****" in body["config"]["password"]
    ds_id = body["id"]

    # List
    resp = client.get("/data-sources")
    assert resp.status_code == 200
    assert resp.json()["total"] == 1

    # Get
    resp = client.get(f"/data-sources/{ds_id}")
    assert resp.status_code == 200
    assert resp.json()["name"] == "订单MySQL"

    # Update
    resp = client.put(f"/data-sources/{ds_id}", headers=_auth(), json={"name": "订单MySQL v2"})
    assert resp.status_code == 200
    assert resp.json()["name"] == "订单MySQL v2"

    # Delete
    resp = client.delete(f"/data-sources/{ds_id}", headers=_auth())
    assert resp.status_code == 204

    resp = client.get("/data-sources")
    assert resp.json()["total"] == 0


def test_data_source_invalid_driver(client: TestClient):
    resp = client.post("/data-sources", headers=_auth(), json={
        "name": "Bad",
        "subtype": "db",
        "driver": "sqlite",
        "config": {},
    })
    assert resp.status_code == 400
    assert "Invalid driver" in resp.json()["detail"]


def test_data_source_template(client: TestClient):
    resp = client.get("/data-sources/templates/db/mysql")
    assert resp.status_code == 200
    tpl = resp.json()
    assert tpl["port"] == 3306
    assert tpl["charset"] == "utf8mb4"

    resp = client.get("/data-sources/templates/db/oracle")
    assert resp.status_code == 404


# --- Knowledge Bases ---

def test_knowledge_base_crud(client: TestClient):
    resp = client.post("/knowledge-bases", headers=_auth(), json={
        "name": "产品文档",
        "subtype": "dify",
        "config": {"baseurl": "https://dify.example.com", "apikey": "sk-secret", "kg_name": "docs"},
    })
    assert resp.status_code == 200
    body = resp.json()
    assert body["subtype"] == "dify"
    assert body["type"] == "knowledgebase"
    assert "sk-secret" not in json.dumps(body["config"])
    kb_id = body["id"]

    resp = client.delete(f"/knowledge-bases/{kb_id}", headers=_auth())
    assert resp.status_code == 204


# --- Agents ---

def test_agent_crud(client: TestClient):
    resp = client.post("/agents", headers=_auth(), json={
        "name": "代码助手",
        "subtype": "mcp",
        "config": {"server_url": "https://mcp.example.com", "transport": "streamable_http"},
    })
    assert resp.status_code == 200
    body = resp.json()
    assert body["subtype"] == "mcp"
    agent_id = body["id"]

    resp = client.delete(f"/agents/{agent_id}", headers=_auth())
    assert resp.status_code == 204


# --- Scenarios ---

def test_scenario_crud(client: TestClient):
    resp = client.post("/scenarios", headers=_auth(), json={
        "name": "美盟军机处置",
        "description": "处置流程",
        "examples": ["如何处置？", "需要什么步骤？"],
        "skills": ["ships/军机处置"],
        "image": "https://example.com/icon.png",
    })
    assert resp.status_code == 200
    body = resp.json()
    assert body["name"] == "美盟军机处置"
    assert body["examples"] == ["如何处置？", "需要什么步骤？"]
    assert body["skills"] == ["ships/军机处置"]
    scenario_id = body["id"]

    # Update
    resp = client.put(f"/scenarios/{scenario_id}", headers=_auth(), json={
        "examples": ["更新后的问题"],
    })
    assert resp.status_code == 200
    assert resp.json()["examples"] == ["更新后的问题"]

    # List
    resp = client.get("/scenarios")
    assert resp.json()["total"] == 1

    # Delete
    resp = client.delete(f"/scenarios/{scenario_id}", headers=_auth())
    assert resp.status_code == 204


# --- Health ---

def test_health_includes_resource_counts(client: TestClient):
    resp = client.get("/health")
    body = resp.json()
    assert body["data_source_count"] == 0
    assert body["knowledge_base_count"] == 0
    assert body["agent_count"] == 0
    assert body["scenario_count"] == 0
