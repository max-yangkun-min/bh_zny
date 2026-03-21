from __future__ import annotations

import ast
import hashlib
import importlib.util
import logging
import math
import sys
import types
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_PKG_PREFIX = "_skill_registry_mcp_"
_added_sys_paths: dict[str, set[str]] = {}  # skill_id -> set of added paths
_scan_cache: dict[Path, list[str]] = {}  # tools_py path -> tool names


def find_tools_py(skill_dir: Path, version: str | None) -> Path | None:
    """Locate tools.py for the active version of a skill."""
    if version:
        candidate = skill_dir / "versions" / version / "tools.py"
        if candidate.is_file():
            return candidate

    legacy_candidate = skill_dir / "tools.py"
    if legacy_candidate.is_file():
        return legacy_candidate
    return None


def _scan_tool_decorated_functions(tree: ast.Module) -> dict[str, str]:
    """Find @tool-decorated functions in an AST tree.

    Returns a mapping of {python_function_name: tool_name}.
    The tool_name equals the function name unless @tool("alias") is used.
    """
    result: dict[str, str] = {}
    for node in ast.iter_child_nodes(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for dec in node.decorator_list:
            dec_name = None
            tool_alias = None
            if isinstance(dec, ast.Name):
                dec_name = dec.id
            elif isinstance(dec, ast.Call) and isinstance(dec.func, ast.Name):
                dec_name = dec.func.id
                # @tool("custom_name") — use the string arg as tool name
                if dec.args and isinstance(dec.args[0], ast.Constant) and isinstance(dec.args[0].value, str):
                    tool_alias = dec.args[0].value
            if dec_name == "tool":
                result[node.name] = tool_alias or node.name
                break
    return result


def _resolve_module_file(module_name: str, base_dir: Path) -> Path | None:
    """Resolve a dotted module name to a .py file relative to base_dir."""
    parts = module_name.split(".")
    candidate = base_dir / Path(*parts)
    # Try as a module file first, then as a package __init__.py
    if candidate.with_suffix(".py").is_file():
        return candidate.with_suffix(".py")
    init = candidate / "__init__.py"
    if init.is_file():
        return init
    return None


def _scan_imported_tools(tree: ast.Module, base_dir: Path) -> list[str]:
    """For `from X import Y` statements, check if Y is @tool-decorated in X."""
    names: list[str] = []
    for node in ast.iter_child_nodes(tree):
        if not isinstance(node, ast.ImportFrom) or node.module is None:
            continue
        source_file = _resolve_module_file(node.module, base_dir)
        if source_file is None:
            continue
        try:
            source = source_file.read_text(encoding="utf-8")
            source_tree = ast.parse(source, filename=str(source_file))
        except Exception:
            logger.debug("Failed to parse imported module %s from %s", node.module, source_file)
            continue
        # func_name -> tool_name mapping; match imports by Python function name
        tool_map = _scan_tool_decorated_functions(source_tree)
        for alias in node.names:
            tool_name = tool_map.get(alias.name)
            if tool_name is not None:
                names.append(tool_name)
    return names


def scan_tool_names(tools_py: Path) -> list[str]:
    """Extract tool names from tools.py via AST without executing the module.

    Detects functions decorated with @tool (from langchain or similar),
    both defined locally and imported from submodules.
    Results are cached by file path.
    """
    cached = _scan_cache.get(tools_py)
    if cached is not None:
        return cached

    try:
        source = tools_py.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(tools_py))
    except Exception:
        logger.debug("AST parse failed for %s", tools_py)
        _scan_cache[tools_py] = []
        return []

    names = list(_scan_tool_decorated_functions(tree).values())
    names.extend(_scan_imported_tools(tree, tools_py.parent))

    _scan_cache[tools_py] = names
    return names


def invalidate_scan_cache(tools_py: Path) -> None:
    """Remove cached scan result when a tools.py file changes."""
    _scan_cache.pop(tools_py, None)


def _module_prefix(skill_id: str) -> str:
    safe_skill_id = "".join(ch if ch.isalnum() else "_" for ch in skill_id)
    digest = hashlib.sha1(skill_id.encode("utf-8")).hexdigest()[:12]
    return f"{_PKG_PREFIX}{safe_skill_id}_{digest}"


def purge_skill_modules(skill_id: str) -> None:
    """Remove cached modules and sys.path entries for a skill before re-import."""
    prefix = _module_prefix(skill_id)
    # Remove synthetic package modules
    for module_name in list(sys.modules):
        if module_name == prefix or module_name.startswith(prefix + "."):
            sys.modules.pop(module_name, None)
    # Remove sys.path entries and any bare modules loaded from those dirs
    for path_str in _added_sys_paths.pop(skill_id, set()):
        # Purge any module whose __file__ lives in this skill's directory
        for mod_name, mod in list(sys.modules.items()):
            mod_file = getattr(mod, "__file__", None)
            if mod_file and mod_file.startswith(path_str):
                sys.modules.pop(mod_name, None)
        try:
            sys.path.remove(path_str)
        except ValueError:
            pass


def _is_langchain_tool(value: Any) -> bool:
    return (
        hasattr(value, "name")
        and hasattr(value, "description")
        and (hasattr(value, "invoke") or hasattr(value, "ainvoke"))
    )


def load_langchain_tools(tools_py: Path, skill_id: str) -> list[Any]:
    """Dynamically import tools.py and extract LangChain tool objects."""
    purge_skill_modules(skill_id)

    pkg_dir = tools_py.parent

    # Purge bare subpackage modules (e.g. "scripts", "scripts.step1_*") that may
    # have been cached from a different skill sharing the same package name.
    for sub in pkg_dir.iterdir():
        if sub.is_dir() and (sub / "__init__.py").exists():
            bare_pkg = sub.name
            for mod_name in list(sys.modules):
                if mod_name == bare_pkg or mod_name.startswith(bare_pkg + "."):
                    sys.modules.pop(mod_name, None)
    pkg_name = _module_prefix(skill_id)

    pkg_module = types.ModuleType(pkg_name)
    pkg_module.__path__ = [str(pkg_dir)]
    pkg_module.__package__ = pkg_name
    sys.modules[pkg_name] = pkg_module

    pkg_dir_str = str(pkg_dir)
    if pkg_dir_str not in sys.path:
        sys.path.insert(0, pkg_dir_str)
    _added_sys_paths.setdefault(skill_id, set()).add(pkg_dir_str)

    module_name = f"{pkg_name}.tools"
    spec = importlib.util.spec_from_file_location(module_name, tools_py)
    if spec is None or spec.loader is None:
        raise ImportError(f"Unable to create import spec for {tools_py}")

    module = importlib.util.module_from_spec(spec)
    module.__package__ = pkg_name
    sys.modules[module_name] = module

    try:
        spec.loader.exec_module(module)
    except Exception:
        purge_skill_modules(skill_id)
        logger.exception("Failed to load tools.py for %s from %s", skill_id, tools_py)
        raise

    lc_tools = [getattr(module, name) for name in dir(module) if _is_langchain_tool(getattr(module, name))]
    return validate_tools(lc_tools)


def validate_tools(lc_tools: list[Any]) -> list[Any]:
    """Deduplicate tools by name, keeping the last declaration."""
    deduped: dict[str, Any] = {}
    for tool_obj in lc_tools:
        name = str(getattr(tool_obj, "name", "")).strip()
        if not name:
            logger.warning("Ignoring LangChain tool without a valid name: %r", tool_obj)
            continue
        if name in deduped:
            logger.warning("Duplicate LangChain tool name detected: %s; keeping the last one", name)
        deduped[name] = tool_obj
    return list(deduped.values())


def _sanitize(obj: Any) -> Any:
    """Convert values to JSON-safe forms."""
    if isinstance(obj, float) and (math.isinf(obj) or math.isnan(obj)):
        return str(obj)
    if isinstance(obj, dict):
        return {str(key): _sanitize(value) for key, value in obj.items()}
    if isinstance(obj, (list, tuple, set)):
        return [_sanitize(value) for value in obj]
    if hasattr(obj, "model_dump") and callable(obj.model_dump):
        return _sanitize(obj.model_dump())
    if hasattr(obj, "dict") and callable(obj.dict):
        return _sanitize(obj.dict())
    return obj


def _extract_schema(lc_tool: Any) -> dict[str, Any]:
    """Extract a JSON schema from a LangChain tool."""
    schema_source = getattr(lc_tool, "tool_call_schema", None)
    if schema_source is not None:
        try:
            if hasattr(schema_source, "model_json_schema"):
                schema = schema_source.model_json_schema()
            elif hasattr(schema_source, "schema"):
                schema = schema_source.schema()
            else:
                schema = None
            if isinstance(schema, dict):
                schema = dict(schema)
                schema.pop("title", None)
                schema.pop("description", None)
                # Keep $defs if $ref pointers exist in the schema
                return schema
        except Exception:
            logger.exception("Failed to extract tool_call_schema for %s", getattr(lc_tool, "name", "<unknown>"))

    args = getattr(lc_tool, "args", None)
    if isinstance(args, dict):
        return {"type": "object", "properties": args}

    return {"type": "object", "properties": {}}
