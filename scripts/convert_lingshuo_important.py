#!/usr/bin/env python3
"""Convert agent groups with HTTP tools to skill format with real HTTP implementations.

Standalone script — no external dependencies beyond PyYAML.

Scans all agent groups under --source, finds groups whose tools are defined in
tools.db (or tools.yaml), and generates tools.py with real httpx HTTP calls.

Usage:
    python scripts/convert_shopping_rest.py \
        --source /path/to/agent_templates \
        --tools-db /path/to/agent_templates/tools.db \
        --target /path/to/converted_skills/ \
        [--dry-run] [--verbose]
"""

import yaml
import json
import re
import argparse
import sqlite3
import sys
from dataclasses import dataclass
from pathlib import Path


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------

@dataclass
class AgentDef:
    id: str
    name: str
    description: str
    role_description: str
    advanced_instructions: str
    sop_name: str
    sop_description: str
    sop_steps: list
    collaborators: list  # [{id, name, description}]
    tools: list          # [{id, name, description}]


@dataclass
class GroupDef:
    id: str
    name: str
    description: str
    version: str
    tags: list
    entry_point_id: str
    agents: dict  # agent_id -> AgentDef
    source_dir: Path


# ---------------------------------------------------------------------------
# Type mappings for tools.py code generation
# ---------------------------------------------------------------------------

TYPE_MAP = {
    "string": "str",
    "number": "float",
    "integer": "int",
    "boolean": "bool",
    "object": "dict",
    "array": "list",
}

DEFAULT_MAP = {
    "string": '""',
    "number": "0.0",
    "integer": "0",
    "boolean": "False",
    "object": "{}",
    "array": "[]",
}

SKIP_DIRS = {
    '__pycache__', '_uploaded', 'generated', '__init__.py',
    'tools.db', 'tools.yaml',
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def strip_agent_suffix(name: str) -> str:
    return re.sub(r'智能体$', '', name).strip()


def agent_id_to_filename(agent_id: str) -> str:
    return agent_id.replace('_', '-') + '.md'


def tool_id_to_func_name(tool_id: str) -> str:
    name = re.sub(r'[^a-zA-Z0-9_\u4e00-\u9fff]', '_', tool_id)
    name = re.sub(r'_+', '_', name).strip('_')
    if not name or name[0].isdigit():
        name = 'tool_' + name
    return name


def format_tools_list(tools: list, tools_index: dict | None = None) -> str:
    """Format tools list for display. If tools_index is provided, include function signatures."""
    if not tools:
        return '无'
    names = [t.get('name') or t.get('id', '') for t in tools]
    return '、'.join(n for n in names if n) or '无'


def format_tool_detail(tool: dict, tools_index: dict) -> str:
    """Format a single tool entry for the '使用工具' section with signature."""
    tool_id = tool.get('id', '')
    tool_name = tool.get('name') or tool_id
    description = tool.get('description', '')
    sig = build_tool_signature(tool_id, tools_index) if tool_id else None
    if sig:
        return f'- **{tool_name}** (`{sig}`): {description}'
    return f'- **{tool_name}**: {description}'


def replace_references(text: str, name_to_file: dict) -> str:
    """Replace 【xxx】 collaborator references with [xxx](file.md) links."""
    def replacer(match):
        ref_name = match.group(1)
        filename = (name_to_file.get(ref_name)
                    or name_to_file.get(ref_name + '智能体')
                    or name_to_file.get(strip_agent_suffix(ref_name)))
        if filename:
            return f'[{ref_name}]({filename})'
        return f'【{ref_name}】'
    return re.sub(r'【(.+?)】', replacer, text)


def build_tool_signature(tool_id: str, tools_index: dict) -> str | None:
    """Build a function signature string like 'search_goods(query, user_id="")' from tools_index."""
    tdef = tools_index.get(tool_id)
    if not tdef:
        return None

    func_name = tool_id_to_func_name(tool_id)
    schema = tdef.get('request_schema', {})
    properties = schema.get('properties', {})
    required_fields = set(schema.get('required', []))
    for p in tdef.get('parameters', []):
        if p.get('required', False):
            required_fields.add(p['name'])

    required_parts = []
    optional_parts = []
    for pname, pschema in properties.items():
        yaml_type = pschema.get('type', 'string')
        default = DEFAULT_MAP.get(yaml_type, '""')
        if pname in required_fields:
            required_parts.append(pname)
        else:
            optional_parts.append(f'{pname}={default}')

    sig = ', '.join(required_parts + optional_parts)
    return f'{func_name}({sig})'


def replace_tool_references(text: str, tools_index: dict) -> str:
    """Replace <tool_id> references in SOP steps with `func_name(sig)` code spans."""
    def replacer(match):
        tool_id = match.group(1)
        sig = build_tool_signature(tool_id, tools_index)
        if sig:
            return f'`{sig}`'
        # tool not in index, keep original but use code span
        return f'`{tool_id}`'
    return re.sub(r'<(\w+)>', replacer, text)


def collect_tool_ids(group: GroupDef) -> list[str]:
    """Collect all unique tool IDs from all agents in the group."""
    seen = set()
    result = []
    for agent in group.agents.values():
        for t in agent.tools:
            tid = t.get('id', '')
            if tid and tid not in seen:
                seen.add(tid)
                result.append(tid)
    return result


# ---------------------------------------------------------------------------
# YAML / DB parsing
# ---------------------------------------------------------------------------

def parse_agent_yaml(filepath: Path) -> AgentDef | None:
    try:
        with open(filepath, 'r', encoding='utf-8') as f:
            data = yaml.safe_load(f)
    except Exception as e:
        print(f"  Warning: Failed to parse {filepath}: {e}", file=sys.stderr)
        return None

    if not data:
        return None

    agent_data = data.get('agent', {})
    sop = data.get('sop') or agent_data.get('sop') or {}
    if isinstance(sop, list):
        merged_steps = []
        merged_name = ''
        for s in sop:
            if isinstance(s, dict):
                merged_steps.extend(s.get('steps', []))
                if not merged_name:
                    merged_name = s.get('name', '')
        sop = {'name': merged_name, 'steps': merged_steps}

    collaborators = data.get('collaborators') or agent_data.get('collaborators') or []
    tools = data.get('tools') or agent_data.get('tools') or []
    metadata = data.get('metadata', {})

    return AgentDef(
        id=metadata.get('id', filepath.stem),
        name=agent_data.get('name', ''),
        description=agent_data.get('description', ''),
        role_description=(agent_data.get('role_description') or '').strip(),
        advanced_instructions=(agent_data.get('advanced_instructions') or '').strip(),
        sop_name=sop.get('name', ''),
        sop_description=(sop.get('description') or '').strip(),
        sop_steps=sop.get('steps') or [],
        collaborators=[{
            'id': c.get('id', ''),
            'name': c.get('name', ''),
            'description': (c.get('description') or '').strip(),
        } for c in collaborators],
        tools=[{
            'id': t.get('id', ''),
            'name': t.get('name', ''),
            'description': (t.get('description') or '').strip(),
        } for t in tools],
    )


def parse_group(source_dir: Path) -> GroupDef | None:
    meta_path = source_dir / 'meta.yaml'
    if not meta_path.exists():
        return None

    try:
        with open(meta_path, 'r', encoding='utf-8') as f:
            meta = yaml.safe_load(f)
    except Exception as e:
        print(f"  Warning: Failed to parse {meta_path}: {e}", file=sys.stderr)
        return None

    if not meta:
        return None

    agents_dir = source_dir / 'agents'
    agents = {}
    if agents_dir.exists():
        for pattern in ('*.yaml', '*.yml'):
            for yml_file in sorted(agents_dir.glob(pattern)):
                agent = parse_agent_yaml(yml_file)
                if agent:
                    agents[agent.id] = agent

    entry_point = meta.get('entry_point', {})

    return GroupDef(
        id=meta.get('id', source_dir.name),
        name=meta.get('name', source_dir.name),
        description=meta.get('description', ''),
        version=meta.get('version', '1.0.0'),
        tags=meta.get('tags', []),
        entry_point_id=entry_point.get('agent_id', 'root') if isinstance(entry_point, dict) else 'root',
        agents=agents,
        source_dir=source_dir,
    )


def load_tools_from_db(db_path: Path) -> dict:
    """Load tool definitions from tools.db (SQLite).

    The http_tools table stores parameters and request_schema as JSON strings.
    """
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            "SELECT id, name, description, method, url, path, "
            "content_type, server_id, parameters, request_schema, headers "
            "FROM http_tools"
        ).fetchall()
    finally:
        conn.close()

    index = {}
    for row in rows:
        tool = {
            'id': row['id'],
            'name': row['name'],
            'description': row['description'] or '',
            'method': row['method'],
            'url': row['url'],
            'path': row['path'],
            'content_type': row['content_type'] or 'application/json',
            'server_id': row['server_id'] or '',
        }
        params_raw = row['parameters']
        tool['parameters'] = json.loads(params_raw) if params_raw else []

        schema_raw = row['request_schema']
        tool['request_schema'] = json.loads(schema_raw) if schema_raw else {}

        headers_raw = row['headers']
        if headers_raw:
            tool['headers'] = json.loads(headers_raw)

        index[tool['id']] = tool
    return index


def load_tools_from_yaml(path: Path) -> dict:
    """Load tool definitions from tools.yaml (fallback)."""
    with open(path, 'r', encoding='utf-8') as f:
        data = yaml.safe_load(f)
    return {t['id']: t for t in data.get('tools', [])}


# ---------------------------------------------------------------------------
# Markdown generation
# ---------------------------------------------------------------------------

def generate_root_skill_md(group: GroupDef, root: AgentDef, name_to_file: dict,
                           tools_index: dict) -> str:
    skill_name = strip_agent_suffix(root.name) or group.name
    description = root.description or group.description
    has_collabs = bool(root.collaborators)

    lines = [
        '---',
        f'name: {skill_name}',
        f'description: {description}',
        f'summary: {description}',
        '---',
        '',
        f'# {skill_name}',
        '',
    ]

    if has_collabs:
        lines += ['## 概述', '']
        if root.role_description:
            lines += [root.role_description, '']

        lines += [
            '## 子技能一览', '',
            '| # | 子技能 | 详细文件 | 使用工具 |',
            '|---|--------|----------|----------|',
        ]
        for i, c in enumerate(root.collaborators, 1):
            fname = agent_id_to_filename(c['id'])
            agent = group.agents.get(c['id'])
            tools_str = format_tools_list(agent.tools) if agent else '无'
            lines.append(f'| {i} | {c["name"]} | [{fname}]({fname}) | {tools_str} |')
        lines.append('')

        lines += ['## 执行流程', '', '### 标准执行步骤', '']
        if root.sop_steps:
            for i, step in enumerate(root.sop_steps, 1):
                step_text = replace_tool_references(replace_references(str(step), name_to_file), tools_index)
                lines += [f'{i}. {step_text}', '']
        elif root.sop_description:
            step_text = replace_tool_references(replace_references(root.sop_description, name_to_file), tools_index)
            lines += [step_text, '']
    else:
        lines += ['## 目的', '']
        if root.role_description:
            lines += [root.role_description, '']
        if root.sop_steps:
            lines += ['## 工作流步骤', '']
            for i, step in enumerate(root.sop_steps, 1):
                step_text = replace_tool_references(replace_references(str(step), name_to_file), tools_index)
                lines += [f'### 步骤 {i}: {step_text}', '']
        if root.tools:
            lines += ['## 使用工具', '']
            for t in root.tools:
                lines.append(format_tool_detail(t, tools_index))
            lines.append('')

    if root.advanced_instructions:
        lines += ['## 注意事项', '', root.advanced_instructions, '']

    return '\n'.join(lines)


def generate_sub_agent_md(agent: AgentDef, name_to_file: dict,
                          tools_index: dict) -> str:
    lines = [f'# {agent.name}', '', '## 目的', '']

    if agent.role_description:
        lines += [agent.role_description, '']

    if agent.sop_steps:
        lines += ['## 工作流步骤', '']
        for i, step in enumerate(agent.sop_steps, 1):
            step_text = replace_tool_references(replace_references(str(step), name_to_file), tools_index)
            lines += [f'### 步骤 {i}: {step_text}', '']

    if agent.collaborators:
        lines += ['## 子技能', '', '| # | 名称 | 说明 |', '|---|------|------|']
        for i, c in enumerate(agent.collaborators, 1):
            lines.append(f'| {i} | {c["name"]} | {c["description"]} |')
        lines.append('')

    if agent.tools:
        lines += ['## 使用工具', '']
        for t in agent.tools:
            lines.append(format_tool_detail(t, tools_index))
        lines.append('')

    if agent.advanced_instructions:
        lines += ['## 注意事项', '', agent.advanced_instructions, '']

    return '\n'.join(lines)


# ---------------------------------------------------------------------------
# tools.py generation (real HTTP calls)
# ---------------------------------------------------------------------------

def _gen_headers_literal(content_type: str, custom_headers: dict | None) -> str:
    """Build a Python dict literal string for headers.

    Merges custom headers (from tool definition) with Content-Type,
    matching tools_builder.py behavior.
    """
    merged = {}
    if custom_headers:
        merged = {k: v for k, v in custom_headers.items() if k and v}
    merged['Content-Type'] = content_type
    items = ', '.join(f'"{k}": "{v}"' for k, v in merged.items())
    return '{' + items + '}'


def generate_tools_py(group: GroupDef, tools_index: dict) -> str | None:
    """Generate tools.py with real httpx HTTP calls from tools.db definitions.

    Mirrors the runtime behavior of tools_builder.py:
    - timeout 1800s
    - custom headers merged with Content-Type
    - hack_json_str_preprocess for POST JSON
    - error handling via response.is_success + response.text
    - response_description appended to docstring
    - args_schema passed to @tool
    """
    tool_ids = collect_tool_ids(group)
    if not tool_ids:
        return None

    # Resolve full definitions — only keep tools found in the index
    tool_defs = []
    for tid in tool_ids:
        if tid in tools_index:
            tool_defs.append(tools_index[tid])

    if not tool_defs:
        return None

    # Check if any tool uses hack_json_str_preprocess (POST + JSON)
    needs_json_str_hack = any(
        t.get('method', 'POST').upper() == 'POST'
        and t.get('content_type', 'application/json') == 'application/json'
        for t in tool_defs
    )

    # Check if all tools share one base URL
    urls = {t['url'] for t in tool_defs}
    use_base_url = len(urls) == 1
    base_url = urls.pop() if use_base_url else None

    lines = ['import json', 'import httpx', 'from langchain.tools import tool', '']
    if use_base_url:
        lines.append(f'BASE_URL = "{base_url}"')
        lines.append('')

    # hack_json_str_preprocess — same as tools_builder.py
    if needs_json_str_hack:
        lines.append('')
        lines.append('def _hack_json_str_preprocess(req_body: dict) -> dict:')
        lines.append('    """允许用户直接传 JSON 字符串，平台隐式转换成 dict。"""')
        lines.append('    for key in ("$json_str", "json_str"):')
        lines.append('        if key in req_body:')
        lines.append('            return json.loads(req_body[key])')
        lines.append('    return req_body')

    lines.append('')
    lines.append('')

    for tdef in tool_defs:
        func_name = tool_id_to_func_name(tdef['id'])
        description = tdef.get('description', tdef.get('name', tdef['id']))
        response_desc = tdef.get('response_description', '')
        method = tdef.get('method', 'POST').upper()
        path = tdef.get('path', '/')
        content_type = tdef.get('content_type', 'application/json')
        url = tdef.get('url', '')
        custom_headers = tdef.get('headers') or {}
        args_schema = tdef.get('request_schema', {})

        # Gather required field names from both parameters and request_schema
        schema = tdef.get('request_schema', {})
        properties = schema.get('properties', {})
        required_fields = set(schema.get('required', []))
        for p in tdef.get('parameters', []):
            if p.get('required', False):
                required_fields.add(p['name'])

        # Build typed parameter list from schema properties
        required_params = []
        optional_params = []
        for pname, pschema in properties.items():
            yaml_type = pschema.get('type', 'string')
            py_type = TYPE_MAP.get(yaml_type, 'str')
            pdesc = pschema.get('description', pname)
            if pname in required_fields:
                required_params.append((pname, py_type, pdesc))
            else:
                default = DEFAULT_MAP.get(yaml_type, '""')
                optional_params.append((pname, py_type, pdesc, default))

        # Function signature
        sig_parts = [f'{n}: {t}' for n, t, _ in required_params]
        sig_parts += [f'{n}: {t} = {d}' for n, t, _, d in optional_params]
        sig = ', '.join(sig_parts)

        # @tool with args_schema
        if args_schema and args_schema.get('properties'):
            lines.append(f'@tool(args_schema={json.dumps(args_schema, ensure_ascii=False)})')
        else:
            lines.append('@tool')
        lines.append(f'async def {func_name}({sig}) -> dict:')

        # Docstring: description + response_description (same as tools_builder.py)
        docstring = description
        if response_desc:
            docstring += f'\n\n    {response_desc}'
        lines.append(f'    """{docstring}')
        lines.append('')
        lines.append('    Args:')
        for n, _, desc in required_params:
            lines.append(f'        {n}: {desc}')
        for n, _, desc, _ in optional_params:
            lines.append(f'        {n}: {desc}')
        lines.append('    """')

        # Request body
        all_names = [n for n, _, _ in required_params] + [n for n, _, _, _ in optional_params]
        body_items = ', '.join(f'"{n}": {n}' for n in all_names)

        url_expr = f'f"{{BASE_URL}}{path}"' if use_base_url else f'"{url}{path}"'
        headers_literal = _gen_headers_literal(content_type, custom_headers if custom_headers else None)

        # timeout=1800.0 to match tools_builder.py
        lines.append('    async with httpx.AsyncClient(timeout=1800.0) as client:')

        if method == 'GET':
            lines.append(f'        response = await client.get(')
            lines.append(f'            {url_expr},')
            lines.append(f'            params={{{body_items}}},')
            lines.append(f'            headers={headers_literal},')
            lines.append(f'        )')
        elif method == 'POST':
            if content_type == 'application/json':
                lines.append(f'        request_data = _hack_json_str_preprocess({{{body_items}}})')
                lines.append(f'        response = await client.post(')
                lines.append(f'            {url_expr},')
                lines.append(f'            json=request_data,')
                lines.append(f'            headers={headers_literal},')
                lines.append(f'        )')
            elif content_type in ('application/x-www-form-urlencoded', 'multipart/form-data'):
                lines.append(f'        response = await client.post(')
                lines.append(f'            {url_expr},')
                lines.append(f'            data={{{body_items}}},')
                lines.append(f'            headers={headers_literal},')
                lines.append(f'        )')
            else:
                lines.append(f'        raise ValueError("Unsupported Content-Type: {content_type}")')
        else:
            lines.append(f'        raise ValueError("Unsupported HTTP method: {method}")')

        # Error handling: match tools_builder.py — is_success check with response.text
        lines.append('        if not response.is_success:')
        lines.append('            raise ValueError(f"HTTP Error: {response.text}")')
        lines.append('        return response.json()')
        lines.append('')
        lines.append('')

    return '\n'.join(lines)


# ---------------------------------------------------------------------------
# Single group conversion
# ---------------------------------------------------------------------------

def convert_group(group: GroupDef, tools_index: dict, target_dir: Path,
                  dry_run: bool, verbose: bool) -> bool:
    """Convert a single group. Returns True on success."""
    root = group.agents.get(group.entry_point_id)
    if not root:
        print(f"  Warning: Entry point '{group.entry_point_id}' not found, skipping",
              file=sys.stderr)
        return False

    # Reference map for 【xxx】 → [xxx](file.md)
    sub_agents = {aid: a for aid, a in group.agents.items() if aid != group.entry_point_id}
    name_to_file = {}
    for aid, a in sub_agents.items():
        fname = agent_id_to_filename(aid)
        name_to_file[a.name] = fname
        stripped = strip_agent_suffix(a.name)
        if stripped != a.name:
            name_to_file[stripped] = fname

    # Generate all content
    skill_md = generate_root_skill_md(group, root, name_to_file, tools_index)
    sub_files = {agent_id_to_filename(aid): generate_sub_agent_md(a, name_to_file, tools_index)
                 for aid, a in sub_agents.items()}
    tools_py = generate_tools_py(group, tools_index)

    # Flat output: target/group_name/
    skill_dir = target_dir / group.name

    if dry_run:
        print(f"  [DRY-RUN] Would create: {skill_dir}/")
        print(f"    SKILL.md" +
              (", tools.py" if tools_py else "") +
              f", {len(sub_files)} sub-agent .md files")
        if verbose and tools_py:
            print(f"\n--- tools.py ---\n{tools_py}--- end ---\n")
        return True

    # Write
    skill_dir.mkdir(parents=True, exist_ok=True)

    with open(skill_dir / 'SKILL.md', 'w', encoding='utf-8') as f:
        f.write(skill_md)

    if tools_py:
        with open(skill_dir / 'tools.py', 'w', encoding='utf-8') as f:
            f.write(tools_py)

    for fname, content in sub_files.items():
        with open(skill_dir / fname, 'w', encoding='utf-8') as f:
            f.write(content)

    n = 1 + len(sub_files) + (1 if tools_py else 0)
    print(f"  Created {n} files in {skill_dir}")
    return True


# ---------------------------------------------------------------------------
# Main: scan all groups
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        description='Convert agent groups with HTTP tools to skill format')
    parser.add_argument('--source', required=True,
                        help='Path to agent_templates parent directory')
    parser.add_argument('--tools-db', default=None,
                        help='Path to tools.db (SQLite, primary tool source)')
    parser.add_argument('--tools-yaml', default=None,
                        help='Path to tools.yaml (fallback if --tools-db not given)')
    parser.add_argument('--target', required=True,
                        help='Path to output directory for converted skills')
    parser.add_argument('--dry-run', action='store_true', help='Preview without writing')
    parser.add_argument('--verbose', action='store_true', help='Show detailed output')
    args = parser.parse_args()

    source_dir = Path(args.source).resolve()
    target_dir = Path(args.target).resolve()

    if not source_dir.exists():
        print(f"Error: Source directory not found: {source_dir}", file=sys.stderr)
        sys.exit(1)

    # Load tools index
    if args.tools_db:
        tools_db_path = Path(args.tools_db).resolve()
        if not tools_db_path.exists():
            print(f"Error: tools.db not found: {tools_db_path}", file=sys.stderr)
            sys.exit(1)
        tools_index = load_tools_from_db(tools_db_path)
        print(f"Loaded {len(tools_index)} tools from {tools_db_path}")
    elif args.tools_yaml:
        tools_yaml_path = Path(args.tools_yaml).resolve()
        if not tools_yaml_path.exists():
            print(f"Error: tools.yaml not found: {tools_yaml_path}", file=sys.stderr)
            sys.exit(1)
        tools_index = load_tools_from_yaml(tools_yaml_path)
        print(f"Loaded {len(tools_index)} tools from {tools_yaml_path}")
    else:
        print("Error: Must provide --tools-db or --tools-yaml", file=sys.stderr)
        sys.exit(1)

    if not args.dry_run:
        target_dir.mkdir(parents=True, exist_ok=True)

    db_tool_ids = set(tools_index.keys())

    # Scan all subdirectories
    success_count = 0
    skip_count = 0
    fail_count = 0

    for entry in sorted(source_dir.iterdir()):
        if not entry.is_dir():
            continue
        if entry.name in SKIP_DIRS or entry.name.startswith('.'):
            continue
        if not (entry / 'meta.yaml').exists():
            continue

        group = parse_group(entry)
        if not group or not group.agents:
            continue

        # Check if this group has any tools that exist in the tools index
        group_tool_ids = set(collect_tool_ids(group))
        matched = group_tool_ids & db_tool_ids
        if not matched:
            if args.verbose:
                print(f"Skipping {entry.name}: no tools matched in tools source")
            skip_count += 1
            continue

        # Check: all tools must be in the index (partial match = warning)
        missing = group_tool_ids - db_tool_ids
        if missing:
            print(f"Processing: {entry.name} ({len(matched)} matched, "
                  f"{len(missing)} missing: {missing})")
        else:
            print(f"Processing: {entry.name} ({len(matched)} tools)")

        if convert_group(group, tools_index, target_dir, args.dry_run, args.verbose):
            success_count += 1
        else:
            fail_count += 1

    print(f"\nDone: {success_count} converted, {skip_count} skipped, {fail_count} failed")


if __name__ == '__main__':
    main()
