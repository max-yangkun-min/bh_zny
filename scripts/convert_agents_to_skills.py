#!/usr/bin/env python3
"""Convert agent_templates groups to skill_registry format.

Usage:
    python scripts/convert_agents_to_skills.py \
        --source /path/to/agent_templates/ \
        --target /path/to/data/skills/ \
        [--dry-run] [--skip-existing] [--verbose]
"""

import yaml
import json
import os
import re
import argparse
import shutil
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path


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
    tools: list  # [{id, name, description}]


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


# Directories to skip (not actual agent groups)
SKIP_DIRS = {
    '__pycache__', '_uploaded', 'generated', '__init__.py',
    'tools.db', 'tools.yaml',
}


def sanitize_dirname(name: str) -> str:
    """Convert agent group name/id to a valid directory name."""
    # Use the Chinese name directly (matching existing skill registry convention)
    return name.strip()


def agent_id_to_filename(agent_id: str) -> str:
    """Convert agent_id like 'find_agent' to filename 'find-agent.md'."""
    return agent_id.replace('_', '-') + '.md'


def strip_agent_suffix(name: str) -> str:
    """Remove '智能体' suffix from agent name."""
    return re.sub(r'智能体$', '', name).strip()


def build_collaborator_map(agents: dict) -> dict:
    """Build mapping: collaborator name -> filename for reference replacement."""
    name_to_file = {}
    for agent_id, agent in agents.items():
        if agent_id == 'root':
            continue
        # Map the agent's name (with and without 智能体 suffix) to its filename
        filename = agent_id_to_filename(agent_id)
        name_to_file[agent.name] = filename
        stripped = strip_agent_suffix(agent.name)
        if stripped != agent.name:
            name_to_file[stripped] = filename
    return name_to_file


def replace_references(text: str, name_to_file: dict) -> str:
    """Replace 【xxx智能体】 or 【xxx】 references with [xxx](filename.md) links."""
    def replacer(match):
        ref_name = match.group(1)
        # Try exact match first, then with 智能体 suffix
        filename = name_to_file.get(ref_name)
        if not filename:
            filename = name_to_file.get(ref_name + '智能体')
        if not filename:
            filename = name_to_file.get(strip_agent_suffix(ref_name))
        if filename:
            return f'[{ref_name}]({filename})'
        # Not a collaborator reference, keep original brackets
        return f'【{ref_name}】'

    return re.sub(r'【(.+?)】', replacer, text)


def format_tools_list(tools: list) -> str:
    """Format tools list for display."""
    if not tools:
        return '无'
    names = [t.get('name') or t.get('id') or '' for t in tools]
    names = [n for n in names if n]
    return '、'.join(names) if names else '无'


def format_tools_summary(tools: list) -> str:
    """Format tools for summary field in frontmatter."""
    if not tools:
        return ''
    names = [t.get('name', t.get('id', '')) for t in tools]
    if len(names) <= 3:
        return '/'.join(names)
    return '/'.join(names[:3]) + '等'


def parse_agent_yaml(filepath: Path) -> AgentDef | None:
    """Parse a single agent YAML file."""
    try:
        with open(filepath, 'r', encoding='utf-8') as f:
            data = yaml.safe_load(f)
    except Exception as e:
        print(f"  Warning: Failed to parse {filepath}: {e}", file=sys.stderr)
        return None

    if not data:
        return None

    agent_data = data.get('agent', {})
    metadata = data.get('metadata', {})
    sop = data.get('sop') or agent_data.get('sop') or {}
    # Handle case where sop is a list of SOPs - merge them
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
    """Parse an entire agent group directory."""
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

    # Parse all agent YAML files
    agents_dir = source_dir / 'agents'
    agents = {}
    if agents_dir.exists():
        for yml_file in sorted(agents_dir.glob('*.yaml')):
            agent = parse_agent_yaml(yml_file)
            if agent:
                agents[agent.id] = agent
        for yml_file in sorted(agents_dir.glob('*.yml')):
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


def generate_metadata(version: str) -> dict:
    """Generate metadata.json content."""
    return {
        "latest": version,
        "release": None,
        "versions": [
            {
                "version": version,
                "created_at": datetime.now(timezone.utc).isoformat(),
            }
        ]
    }


def generate_root_skill_md(group: GroupDef, root_agent: AgentDef, name_to_file: dict) -> str:
    """Generate SKILL.md content for the root agent."""
    skill_name = strip_agent_suffix(root_agent.name) or group.name
    description = root_agent.description or group.description
    tools_summary = format_tools_summary(root_agent.tools)
    summary_suffix = f'({tools_summary})' if tools_summary else ''

    # Collect all sub-agents (collaborators referenced in root)
    has_collaborators = bool(root_agent.collaborators)

    lines = []
    # Frontmatter
    lines.append('---')
    lines.append(f'name: {skill_name}')
    lines.append(f'description: {description}')
    lines.append(f'summary: {description}{summary_suffix}')
    lines.append('---')
    lines.append('')
    lines.append(f'# {skill_name}')
    lines.append('')

    if has_collaborators:
        # Composite skill: overview + sub-skill table + execution flow
        lines.append('## 概述')
        lines.append('')
        if root_agent.role_description:
            lines.append(root_agent.role_description)
            lines.append('')

        # Sub-skill table
        lines.append('## 子技能一览')
        lines.append('')
        lines.append('| # | 子技能 | 详细文件 | 使用工具 |')
        lines.append('|---|--------|----------|----------|')
        for i, collab in enumerate(root_agent.collaborators, 1):
            collab_name = collab['name']
            collab_id = collab['id']
            filename = agent_id_to_filename(collab_id)
            # Get tools from the actual agent definition if available
            collab_agent = group.agents.get(collab_id)
            if collab_agent:
                tools_str = format_tools_list(collab_agent.tools)
            else:
                tools_str = '无'
            lines.append(f'| {i} | {collab_name} | [{filename}]({filename}) | {tools_str} |')
        lines.append('')

        # Execution flow
        lines.append('## 执行流程')
        lines.append('')
        lines.append('### 标准执行步骤')
        lines.append('')
        if root_agent.sop_steps:
            for i, step in enumerate(root_agent.sop_steps, 1):
                step_text = replace_references(str(step), name_to_file)
                lines.append(f'{i}. {step_text}')
                lines.append('')
        elif root_agent.sop_description:
            lines.append(replace_references(root_agent.sop_description, name_to_file))
            lines.append('')
    else:
        # Leaf / standalone skill
        lines.append('## 目的')
        lines.append('')
        if root_agent.role_description:
            lines.append(root_agent.role_description)
            lines.append('')

        # Workflow steps
        if root_agent.sop_steps:
            lines.append('## 工作流步骤')
            lines.append('')
            for i, step in enumerate(root_agent.sop_steps, 1):
                step_text = replace_references(str(step), name_to_file)
                lines.append(f'### 步骤 {i}: {step_text}')
                lines.append('')

        # Tools
        if root_agent.tools:
            lines.append('## 使用工具')
            lines.append('')
            for tool in root_agent.tools:
                lines.append(f'- **{tool["name"]}**: {tool["description"]}')
            lines.append('')

    # Advanced instructions (both composite and leaf)
    if root_agent.advanced_instructions:
        lines.append('## 注意事项')
        lines.append('')
        lines.append(root_agent.advanced_instructions)
        lines.append('')

    return '\n'.join(lines)


def generate_sub_agent_md(agent: AgentDef, name_to_file: dict) -> str:
    """Generate .md content for a sub-agent (collaborator)."""
    lines = []

    lines.append(f'# {agent.name}')
    lines.append('')

    lines.append('## 目的')
    lines.append('')
    if agent.role_description:
        lines.append(agent.role_description)
        lines.append('')

    # Workflow steps
    if agent.sop_steps:
        lines.append('## 工作流步骤')
        lines.append('')
        for i, step in enumerate(agent.sop_steps, 1):
            step_text = replace_references(str(step), name_to_file)
            lines.append(f'### 步骤 {i}: {step_text}')
            lines.append('')

    # Sub-collaborators table (if this agent also has collaborators)
    if agent.collaborators:
        lines.append('## 子技能')
        lines.append('')
        lines.append('| # | 名称 | 说明 |')
        lines.append('|---|------|------|')
        for i, collab in enumerate(agent.collaborators, 1):
            lines.append(f'| {i} | {collab["name"]} | {collab["description"]} |')
        lines.append('')

    # Tools
    if agent.tools:
        lines.append('## 使用工具')
        lines.append('')
        for tool in agent.tools:
            lines.append(f'- **{tool["name"]}**: {tool["description"]}')
        lines.append('')

    # Advanced instructions
    if agent.advanced_instructions:
        lines.append('## 注意事项')
        lines.append('')
        lines.append(agent.advanced_instructions)
        lines.append('')

    return '\n'.join(lines)


def tool_id_to_func_name(tool_id: str) -> str:
    """Convert tool id to a valid Python function name."""
    # Replace hyphens and spaces with underscores, strip non-alphanumeric
    name = re.sub(r'[^a-zA-Z0-9_\u4e00-\u9fff]', '_', tool_id)
    name = re.sub(r'_+', '_', name).strip('_')
    if not name or name[0].isdigit():
        name = 'tool_' + name
    return name


def copy_source_tools(group: GroupDef, version_dir: Path, dry_run: bool, verbose: bool) -> bool:
    """Copy tools/ directory from source group to version_dir.

    Returns True if source tools were found and copied, False otherwise.
    """
    source_tools = group.source_dir / 'tools'
    if not source_tools.is_dir():
        return False

    py_files = list(source_tools.glob('*.py'))
    if not py_files:
        return False

    target_tools = version_dir / 'tools'

    if dry_run:
        print(f"    tools/ (copied {len(py_files)} .py files from source)")
        if verbose:
            for f in sorted(py_files, key=lambda p: p.name):
                print(f"      {f.name} ({f.stat().st_size} bytes)")
        return True

    target_tools.mkdir(parents=True, exist_ok=True)
    for f in py_files:
        shutil.copy2(f, target_tools / f.name)

    if verbose:
        print(f"  Copied tools/ ({len(py_files)} .py files)")

    return True


def generate_tools_py(group: GroupDef) -> str | None:
    """Generate tools.py with stub implementations for all tools in the group.

    Collects tools from ALL agents (root + sub), deduplicates by id.
    Returns None if no tools exist.
    """
    # Collect all tools, deduplicate by id
    seen_ids = set()
    all_tools = []
    for agent in group.agents.values():
        for tool in agent.tools:
            tid = tool.get('id', '')
            if tid and tid not in seen_ids:
                seen_ids.add(tid)
                all_tools.append(tool)

    if not all_tools:
        return None

    lines = []
    lines.append('import json')
    lines.append('from langchain.tools import tool')
    lines.append('')
    lines.append('')

    for t in all_tools:
        func_name = tool_id_to_func_name(t['id'])
        tool_name = t.get('name') or t['id']
        description = t.get('description') or tool_name

        lines.append('@tool')
        lines.append(f'async def {func_name}(input_data: str) -> dict:')
        lines.append(f'    """{description}')
        lines.append('')
        lines.append('    Args:')
        lines.append(f'        input_data: 输入数据 JSON 字符串')
        lines.append('    """')
        lines.append(f'    # TODO: 实现 {tool_name}')
        lines.append('    data = json.loads(input_data) if isinstance(input_data, str) else input_data')
        lines.append(f'    return {{"status": "not_implemented", "tool": "{tool_name}"}}')
        lines.append('')
        lines.append('')

    return '\n'.join(lines)


def collect_all_non_root_agents(group: GroupDef) -> dict:
    """Collect all agents that should become separate .md files.

    This includes direct collaborators of root AND any agents referenced
    by those collaborators (recursively), i.e. all non-root agents.
    """
    return {aid: agent for aid, agent in group.agents.items() if aid != group.entry_point_id}


def convert_group(group: GroupDef, target_dir: Path, dry_run: bool, verbose: bool) -> bool:
    """Convert a single agent group to skill format. Returns True on success."""
    # Use group name as directory name (matching existing convention)
    skill_dir_name = group.name
    skill_dir = target_dir / skill_dir_name
    version_dir = skill_dir / 'versions' / group.version

    root_agent = group.agents.get(group.entry_point_id)
    if not root_agent:
        print(f"  Warning: Entry point agent '{group.entry_point_id}' not found in {group.source_dir}")
        return False

    # Build reference map from ALL non-root agents
    all_sub_agents = collect_all_non_root_agents(group)
    name_to_file = {}
    for agent_id, agent in all_sub_agents.items():
        filename = agent_id_to_filename(agent_id)
        name_to_file[agent.name] = filename
        stripped = strip_agent_suffix(agent.name)
        if stripped != agent.name:
            name_to_file[stripped] = filename

    # Generate content
    metadata = generate_metadata(group.version)
    skill_md = generate_root_skill_md(group, root_agent, name_to_file)

    sub_files = {}
    for agent_id, agent in all_sub_agents.items():
        filename = agent_id_to_filename(agent_id)
        sub_files[filename] = generate_sub_agent_md(agent, name_to_file)

    # Check for real source tools; fall back to stub generation
    source_tools_dir = group.source_dir / 'tools'
    source_has_tools = source_tools_dir.is_dir() and any(source_tools_dir.glob('*.py'))
    tools_py = None if source_has_tools else generate_tools_py(group)

    if dry_run:
        print(f"  [DRY-RUN] Would create: {skill_dir}/")
        print(f"    metadata.json")
        print(f"    versions/{group.version}/SKILL.md ({len(skill_md)} chars)")
        if source_has_tools:
            copy_source_tools(group, version_dir, dry_run=True, verbose=verbose)
        elif tools_py:
            print(f"    versions/{group.version}/tools.py ({len(tools_py)} chars) [STUB]")
        for fname, content in sub_files.items():
            print(f"    versions/{group.version}/{fname} ({len(content)} chars)")
        if verbose:
            print(f"  --- SKILL.md preview (first 500 chars) ---")
            print(skill_md[:500])
            print(f"  ---")
        return True

    # Write files
    version_dir.mkdir(parents=True, exist_ok=True)

    with open(skill_dir / 'metadata.json', 'w', encoding='utf-8') as f:
        json.dump(metadata, f, ensure_ascii=False, indent=2)

    with open(version_dir / 'SKILL.md', 'w', encoding='utf-8') as f:
        f.write(skill_md)

    if source_has_tools:
        # Remove stale flat tools.py from previous runs before copying directory
        stale_tools_py = version_dir / 'tools.py'
        if stale_tools_py.is_file():
            stale_tools_py.unlink()
        copy_source_tools(group, version_dir, dry_run=False, verbose=verbose)
    elif tools_py:
        with open(version_dir / 'tools.py', 'w', encoding='utf-8') as f:
            f.write(tools_py)

    for fname, content in sub_files.items():
        with open(version_dir / fname, 'w', encoding='utf-8') as f:
            f.write(content)

    if verbose:
        tools_info = 'tools/ (copied)' if source_has_tools else ('tools.py (stub)' if tools_py else 'no tools')
        print(f"  Created: metadata.json, SKILL.md + {len(sub_files)} sub-files + {tools_info}")

    return True


def main():
    parser = argparse.ArgumentParser(description='Convert agent templates to skill registry format')
    parser.add_argument('--source', required=True, help='Path to agent_templates directory')
    parser.add_argument('--target', required=True, help='Path to data/skills directory')
    parser.add_argument('--dry-run', action='store_true', help='Preview without writing files')
    parser.add_argument('--skip-existing', action='store_true', help='Skip skills that already exist')
    parser.add_argument('--verbose', action='store_true', help='Show detailed output')
    args = parser.parse_args()

    source_dir = Path(args.source).resolve()
    target_dir = Path(args.target).resolve()

    if not source_dir.exists():
        print(f"Error: Source directory does not exist: {source_dir}", file=sys.stderr)
        sys.exit(1)

    if not args.dry_run:
        target_dir.mkdir(parents=True, exist_ok=True)

    # Collect all groups
    success_count = 0
    skip_count = 0
    fail_count = 0

    for entry in sorted(source_dir.iterdir()):
        if not entry.is_dir():
            continue
        if entry.name in SKIP_DIRS or entry.name.startswith('.'):
            continue

        meta_path = entry / 'meta.yaml'
        if not meta_path.exists():
            if args.verbose:
                print(f"Skipping {entry.name}: no meta.yaml")
            skip_count += 1
            continue

        print(f"Processing: {entry.name}")

        group = parse_group(entry)
        if not group:
            print(f"  Failed to parse group")
            fail_count += 1
            continue

        if not group.agents:
            print(f"  No agents found, skipping")
            skip_count += 1
            continue

        # Check if already exists
        skill_dir = target_dir / group.name
        if args.skip_existing and skill_dir.exists():
            print(f"  Skipping (already exists): {group.name}")
            skip_count += 1
            continue

        if convert_group(group, target_dir, args.dry_run, args.verbose):
            success_count += 1
        else:
            fail_count += 1

    print(f"\nDone: {success_count} converted, {skip_count} skipped, {fail_count} failed")


if __name__ == '__main__':
    main()
