from __future__ import annotations

import json
from dataclasses import dataclass

from ..models import SkillInfo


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


def tool_document_id(resource_id: int, tool_key: str) -> str:
    return f"tool:{resource_id}:{tool_key}"


def skill_to_document(skill: SkillInfo) -> SearchDocument:
    return SearchDocument(
        id=skill_document_id(skill.id),
        doc_type="skill",
        name=skill.name,
        description=skill.description,
        text=f"{skill.name} {skill.description} {skill.content[:200]}".strip(),
    )


def discovered_tool_to_document(tool, resource) -> SearchDocument:
    """Build a SearchDocument from a DiscoveredTool + its parent Resource."""
    schema_text = _json_text(tool.input_schema_json)
    extra_text = _json_text(tool.extra_json)
    text_parts = [tool.name, tool.description, schema_text, extra_text]
    return SearchDocument(
        id=tool_document_id(resource.id, tool.tool_key),
        doc_type=resource.subtype,
        name=tool.name,
        description=tool.description,
        text=" ".join(part for part in text_parts if part).strip(),
        health_status=resource.status,
    )


# Legacy alias (used by old code that may still reference it)
def tool_to_document(tool, provider) -> SearchDocument:
    """Legacy wrapper. `provider` is treated the same as `resource`."""
    return discovered_tool_to_document(tool, provider)


def _json_text(value: str) -> str:
    if not value:
        return ""
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError:
        return value
    return json.dumps(parsed, ensure_ascii=False, sort_keys=True)
