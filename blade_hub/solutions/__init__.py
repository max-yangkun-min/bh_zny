"""Solutions 子系统：solution = Gitea repo（带 `solution--` 前缀）。

边界约定与 skill 同：前缀只活在 Gitea 一侧，bh 对外 id 一律 `<org>/<solution_name>`
（不含前缀）。所有"对外名 ↔ Gitea repo 名"的转换都过这几个 helper。
"""

SOLUTION_REPO_PREFIX = "solution--"


def to_gitea_solution_repo(name: str) -> str:
    """对外 solution 名 → Gitea repo 名（加前缀）。调用方保证 name 不带前缀。"""
    return f"{SOLUTION_REPO_PREFIX}{name}"


def from_gitea_solution_repo(repo_name: str) -> str | None:
    """Gitea repo 名 → 对外 solution 名（剥前缀）。非 solution repo / 空后缀返回 None。"""
    if not repo_name.startswith(SOLUTION_REPO_PREFIX):
        return None
    suffix = repo_name[len(SOLUTION_REPO_PREFIX):]
    return suffix or None


def is_solution_repo(repo_name: str) -> bool:
    return from_gitea_solution_repo(repo_name) is not None
