from __future__ import annotations

import json
from dataclasses import dataclass

from ..models import SkillInfo
from ..tool_models import Tool, ToolProvider


@dataclass
class SearchDocument:
    id: str
    doc_type: str
    name: str
    description: str
    text: str
    health_status: str | None = None


def skill_document_id(skill_id: str) -> str:
    return f"skill:{skill_id}"


def tool_document_id(provider_id: int, tool_key: str) -> str:
    return f"tool:{provider_id}:{tool_key}"


def skill_to_document(skill: SkillInfo) -> SearchDocument:
    return SearchDocument(
        id=skill_document_id(skill.id),
        doc_type="skill",
        name=skill.name,
        description=skill.description,
        text=f"{skill.name} {skill.description} {skill.content[:200]}".strip(),
    )


def tool_to_document(tool: Tool, provider: ToolProvider) -> SearchDocument:
    schema_text = _json_text(tool.input_schema_json)
    extra_text = _json_text(tool.extra_json)
    text_parts = [tool.name, tool.description, schema_text, extra_text]
    return SearchDocument(
        id=tool_document_id(provider.id, tool.tool_key),
        doc_type=provider.provider_type,
        name=tool.name,
        description=tool.description,
        text=" ".join(part for part in text_parts if part).strip(),
        health_status=provider.health_status,
    )


def _json_text(value: str) -> str:
    if not value:
        return ""
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError:
        return value
    return json.dumps(parsed, ensure_ascii=False, sort_keys=True)
