import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import HTTPException

from blade_hub import resource_a2a
from blade_hub.resource_models import Resource
from blade_hub.resource_schemas import A2AMessageRequest
from blade_hub.routers import resources


CARD_URL = httpx.URL("https://agent.example.test/.well-known/agent-card.json")
RPC_URL = "https://agent.example.test/rpc"


@pytest.mark.asyncio
async def test_legacy_agent_returns_direct_message():
    def respond(request):
        if request.method == "GET":
            assert request.url == CARD_URL
            return httpx.Response(200, json={"protocolVersion": "0.3.0", "url": RPC_URL})
        call = json.loads(request.content)
        assert str(request.url) == RPC_URL
        assert request.headers["Authorization"] == "Bearer example"
        assert request.headers["A2A-Version"] == "0.3"
        assert call["method"] == "message/send"
        assert call["params"]["message"]["role"] == "user"
        assert call["params"]["message"]["parts"][0]["kind"] == "text"
        assert call["params"]["message"]["parts"][0]["text"] == "测试输入"
        return httpx.Response(200, json={
            "jsonrpc": "2.0", "id": call["id"],
            "result": {"kind": "message", "role": "agent", "parts": [{"kind": "text", "text": "OK"}]},
        })

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(respond), headers={"Authorization": "Bearer example"},
    ) as client:
        assert await resource_a2a._send_message(client, CARD_URL, "测试输入") == ("ok", "已收到智能体回复", "OK")


@pytest.mark.asyncio
@pytest.mark.parametrize("state,level", [("COMPLETED", "ok"), ("INPUT_REQUIRED", "warn"), ("FAILED", "fail")])
async def test_a2a_1_polls_task_and_reports_final_state(state, level):
    methods = []

    def respond(request):
        if request.method == "GET":
            return httpx.Response(200, json={"supportedInterfaces": [
                {"protocolVersion": "1.0", "protocolBinding": "JSONRPC", "url": RPC_URL, "tenant": "test"},
            ]})
        call = json.loads(request.content)
        methods.append(call["method"])
        assert request.headers["A2A-Version"] == "1.0"
        assert call["params"]["tenant"] == "test"
        if call["method"] == "SendMessage":
            assert call["params"]["message"]["role"] == "ROLE_USER"
            result = {"task": {"id": "task-1", "status": {"state": "TASK_STATE_WORKING"}}}
        else:
            assert call["params"]["id"] == "task-1"
            result = {"id": "task-1", "status": {"state": f"TASK_STATE_{state}"}}
            if state == "COMPLETED":
                result["artifacts"] = [{"parts": [{"text": "OK"}]}]
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": call["id"], "result": result})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        outcome = await resource_a2a._send_message(client, CARD_URL, "测试输入")
        assert outcome[0] == level
        assert outcome[2] == ("OK" if state == "COMPLETED" else "")
    assert methods == ["SendMessage", "GetTask"]


@pytest.mark.asyncio
async def test_card_cannot_forward_token_to_another_origin():
    def respond(request):
        assert request.url == CARD_URL and request.method == "GET"
        return httpx.Response(200, json={"protocolVersion": "0.3.0", "url": "https://other.example.test/rpc"})

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(respond), headers={"Authorization": "Bearer example"},
    ) as client:
        with pytest.raises(ValueError, match="同源"):
            await resource_a2a._send_message(client, CARD_URL, "测试输入")


@pytest.mark.asyncio
async def test_business_call_uses_owner_config_without_writing_test_status(monkeypatch):
    monkeypatch.setattr(resources, "settings", SimpleNamespace(auth_enabled=lambda: True))
    invoke = AsyncMock(return_value={"ok": True, "reply": "OK"})
    monkeypatch.setattr(resource_a2a, "invoke", invoke)
    session = AsyncMock()
    resource = Resource(
        id=7, type="agent", subtype="a2a", name="测试助手", owner_user_id="alice",
        config_json=json.dumps({"agent_card_url": str(CARD_URL)}),
        secrets_json=json.dumps({"bearer_token": "example"}), last_test_msg="上次测试记录",
    )
    session.get.return_value = resource
    request = A2AMessageRequest(message="测试任务")

    with pytest.raises(HTTPException) as private_error:
        await resources.send_a2a_message_endpoint(7, request, session, "bob")
    assert private_error.value.status_code == 404
    resource.owner_user_id = None
    with pytest.raises(HTTPException) as shared_error:
        await resources.send_a2a_message_endpoint(7, request, session, "bob")
    assert shared_error.value.status_code == 403
    resource.owner_user_id = "alice"
    resource.subtype = "dify"
    with pytest.raises(HTTPException) as wrong_type:
        await resources.send_a2a_message_endpoint(7, request, session, "alice")
    assert wrong_type.value.status_code == 400
    invoke.assert_not_awaited()

    resource.subtype = "a2a"
    assert await resources.send_a2a_message_endpoint(7, request, session, "alice") == {"ok": True, "reply": "OK"}
    invoke.assert_awaited_once_with({"agent_card_url": str(CARD_URL), "bearer_token": "example"}, "测试任务")
    assert resource.last_test_msg == "上次测试记录"
    session.commit.assert_not_awaited()
