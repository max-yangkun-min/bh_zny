"""Capability mixins for resource handlers.

Each mixin contributes a group of actions via a ``_<group>_actions()``
classmethod.  The base class ``ResourceHandler.list_actions()`` auto-collects
all such methods from the MRO.
"""

from __future__ import annotations

from .base import ActionDef, ActionResult


# ---------------------------------------------------------------------------
# ConnectionMixin – test_connection
# ---------------------------------------------------------------------------

class ConnectionMixin:
    """Adds ``test_connection`` action."""

    @classmethod
    def _connection_actions(cls) -> list[ActionDef]:
        return [
            ActionDef(
                key="test_connection",
                label="测试连接",
                group="connection",
                description="测试与资源的连接是否正常",
                effects={"update_status": True},
            ),
        ]

    async def test_connection(self, config: dict, secrets: dict) -> ActionResult:
        raise NotImplementedError


# ---------------------------------------------------------------------------
# DiscoveryMixin – discover
# ---------------------------------------------------------------------------

class DiscoveryMixin:
    """Adds ``discover`` action for tool providers."""

    @classmethod
    def _discovery_actions(cls) -> list[ActionDef]:
        return [
            ActionDef(
                key="discover",
                label="发现工具",
                group="discovery",
                description="扫描并同步可用工具列表",
                effects={"update_status": True, "sync_tools": True},
            ),
        ]

    async def discover(self, config: dict, secrets: dict, extra: dict) -> list[dict]:
        """Discover child items. Return list of dicts."""
        raise NotImplementedError


# ---------------------------------------------------------------------------
# QueryMixin – query, get_schema
# ---------------------------------------------------------------------------

class QueryMixin:
    """Adds ``query`` and ``get_schema`` actions for databases."""

    @classmethod
    def _query_actions(cls) -> list[ActionDef]:
        return [
            ActionDef(
                key="query",
                label="执行查询",
                group="query",
                description="执行 SQL 查询",
                params_schema={
                    "type": "object",
                    "properties": {
                        "sql": {"type": "string", "description": "SQL 语句"},
                    },
                    "required": ["sql"],
                },
            ),
            ActionDef(
                key="get_schema",
                label="获取表结构",
                group="query",
                description="获取数据库表列表和结构信息",
            ),
        ]

    async def query(self, config: dict, secrets: dict, params: dict) -> ActionResult:
        raise NotImplementedError

    async def get_schema(self, config: dict, secrets: dict) -> ActionResult:
        raise NotImplementedError


# ---------------------------------------------------------------------------
# EndpointMixin – endpoint_test
# ---------------------------------------------------------------------------

class EndpointMixin:
    """Adds ``endpoint_test`` action for HTTP tool handlers."""

    @classmethod
    def _endpoint_actions(cls) -> list[ActionDef]:
        return [
            ActionDef(
                key="endpoint_test",
                label="接口测试",
                group="endpoint",
                description="测试单个 HTTP 接口",
                params_schema={
                    "type": "object",
                    "properties": {
                        "method": {"type": "string", "description": "HTTP 方法"},
                        "path": {"type": "string", "description": "请求路径"},
                        "query": {"type": "object", "description": "Query 参数"},
                        "body": {"description": "请求体"},
                        "headers": {"type": "object", "description": "自定义请求头"},
                    },
                    "required": ["method", "path"],
                },
            ),
        ]

    async def endpoint_test(self, config: dict, extra: dict, params: dict) -> ActionResult:
        raise NotImplementedError


# ---------------------------------------------------------------------------
# SpecMixin – upload_spec, get_spec
# ---------------------------------------------------------------------------

class SpecMixin:
    """Adds ``upload_spec`` and ``get_spec`` actions for OpenAPI handlers."""

    @classmethod
    def _spec_actions(cls) -> list[ActionDef]:
        return [
            ActionDef(
                key="upload_spec",
                label="上传规范",
                group="spec",
                description="上传 OpenAPI 规范文件",
                params_schema={
                    "type": "object",
                    "properties": {
                        "content": {"type": "string", "description": "OpenAPI 规范内容 (JSON/YAML)"},
                    },
                    "required": ["content"],
                },
                effects={"update_status": True, "sync_tools": True, "update_extra": True, "update_config": True},
            ),
            ActionDef(
                key="get_spec",
                label="查看规范",
                group="spec",
                description="获取已缓存的 OpenAPI 规范",
            ),
        ]

    async def upload_spec(self, config: dict, secrets: dict, extra: dict, params: dict) -> ActionResult:
        raise NotImplementedError

    async def get_spec(self, config: dict, secrets: dict, extra: dict, params: dict) -> ActionResult:
        raise NotImplementedError


# ---------------------------------------------------------------------------
# FileMixin – list_files
# ---------------------------------------------------------------------------

class FileMixin:
    """Adds ``list_files`` action for file-type datasources."""

    @classmethod
    def _file_actions(cls) -> list[ActionDef]:
        return [
            ActionDef(
                key="list_files",
                label="列出文件",
                group="file",
                description="列出存储中的文件",
            ),
        ]

    async def list_files(self, config: dict, secrets: dict, params: dict) -> ActionResult:
        raise NotImplementedError


# ---------------------------------------------------------------------------
# ChatMixin – chat
# ---------------------------------------------------------------------------

class ChatMixin:
    """Adds ``chat`` action for conversational agents."""

    @classmethod
    def _chat_actions(cls) -> list[ActionDef]:
        return [
            ActionDef(
                key="chat",
                label="对话",
                group="chat",
                description="向智能体发送消息并获取回复",
                params_schema={
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "用户消息"},
                        "conversation_id": {"type": "string", "description": "会话 ID（可选，用于多轮对话）"},
                    },
                    "required": ["query"],
                },
            ),
        ]

    async def chat(self, config: dict, secrets: dict, params: dict) -> ActionResult:
        raise NotImplementedError
