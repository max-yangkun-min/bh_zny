"""SolutionRegistry — flat in-memory index of solutions across orgs.

No versions/, no user private spaces. Each org is a directory configured via
SKILL_REGISTRY_SOLUTION_PATHS; every subdirectory of that org's solutions/ is
one solution.
"""

from __future__ import annotations

import logging
import threading
from pathlib import Path

from ..config import settings
from .models import SolutionInfo
from .parser import parse_solution_yaml

logger = logging.getLogger(__name__)

IGNORE_DIRS = {".git", "__pycache__", "node_modules", ".venv", ".tox"}


class SolutionRegistry:
    def __init__(self) -> None:
        self._solutions: dict[str, SolutionInfo] = {}
        self._org_map: dict[str, Path] = {}
        self._lock = threading.Lock()

    @property
    def solutions(self) -> dict[str, SolutionInfo]:
        with self._lock:
            return dict(self._solutions)

    @property
    def org_map(self) -> dict[str, Path]:
        with self._lock:
            return dict(self._org_map)

    def org_for_path(self, solution_dir: Path) -> str | None:
        with self._lock:
            for org_name, solutions_path in self._org_map.items():
                if solution_dir.parent == solutions_path:
                    return org_name
        return None

    def solution_dir_for_id(self, solution_id: str) -> Path | None:
        parts = solution_id.split("/", 1)
        if len(parts) != 2:
            return None
        org_name, solution_name = parts
        with self._lock:
            solutions_path = self._org_map.get(org_name)
        if not solutions_path:
            return None
        solution_dir = solutions_path / solution_name
        return solution_dir if solution_dir.is_dir() else None

    def scan_all(self) -> None:
        org_map = settings.validate_solution_paths()
        logger.info("Scanning solution paths: %s", {o: str(p) for o, p in org_map.items()})

        with self._lock:
            self._solutions.clear()
            self._org_map = dict(org_map)

        for org_name, solutions_dir in org_map.items():
            for child in sorted(solutions_dir.iterdir()):
                if child.is_dir() and child.name not in IGNORE_DIRS and not child.name.startswith("."):
                    info = parse_solution_yaml(child, org_name)
                    if info:
                        with self._lock:
                            self._solutions[info.id] = info
                    else:
                        logger.debug("Skipped solution %s/%s: parse returned None", org_name, child.name)
        logger.info(
            "Loaded %d solutions from %d orgs",
            len(self._solutions), len(self._org_map),
        )

    def add_or_update(self, solution_dir: Path) -> None:
        org_name = self.org_for_path(solution_dir)
        if not org_name:
            return
        info = parse_solution_yaml(solution_dir, org_name)
        if info:
            with self._lock:
                self._solutions[info.id] = info
            logger.info("Updated solution: %s", info.id)

    def remove(self, solution_dir: Path) -> None:
        org_name = self.org_for_path(solution_dir)
        if not org_name:
            return
        solution_id = f"{org_name}/{solution_dir.name}"
        with self._lock:
            removed = self._solutions.pop(solution_id, None)
        if removed:
            logger.info("Removed solution: %s", solution_id)

    def reload_solution(self, solution_id: str) -> None:
        solution_dir = self.solution_dir_for_id(solution_id)
        if not solution_dir:
            with self._lock:
                self._solutions.pop(solution_id, None)
            return
        org_name = self.org_for_path(solution_dir)
        if not org_name:
            return
        info = parse_solution_yaml(solution_dir, org_name)
        if info:
            with self._lock:
                self._solutions[info.id] = info
            logger.info("Reloaded solution: %s", info.id)
        else:
            # Directory exists but parser rejected it (solution.yaml deleted,
            # truncated, oversized, or YAML went non-dict). Drop the stale
            # in-memory entry so list/detail stop serving the previous data.
            with self._lock:
                removed = self._solutions.pop(solution_id, None)
            if removed:
                logger.info("Removed solution after failed parse: %s", solution_id)

    def get(self, solution_id: str) -> SolutionInfo | None:
        with self._lock:
            return self._solutions.get(solution_id)

    def all_solutions(self) -> list[SolutionInfo]:
        with self._lock:
            return list(self._solutions.values())


solution_registry = SolutionRegistry()
