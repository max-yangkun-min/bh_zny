"""Copy example solutions from /Users/4paradigm/Desktop/solution/ into the
default solution scan path. Layout is flat: each example becomes
`<target_root>/<id>/{solution.yaml, roles/, skills/}`.

Run: `python scripts/seed_solutions.py`
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

SOURCE_ROOT = Path("/Users/4paradigm/Desktop/solution")
TARGET_ROOT = Path("./data/solutions/default/solutions")

SOURCES = [
    SOURCE_ROOT / "new" / "meeting_minutes",
    SOURCE_ROOT / "new" / "contract_review",
    SOURCE_ROOT / "builtin" / "skill_editor",
    SOURCE_ROOT / "builtin" / "software_factory",
]


def seed_one(src: Path) -> None:
    if not src.is_dir():
        print(f"  ! skip (source missing): {src}")
        return
    target_dir = TARGET_ROOT / src.name
    if target_dir.exists():
        print(f"  - already present: {target_dir.name}")
        return
    target_dir.mkdir(parents=True, exist_ok=True)
    for child in src.iterdir():
        if child.name.startswith(".") or child.name == "metadata.json":
            continue
        dest = target_dir / child.name
        if child.is_dir():
            shutil.copytree(child, dest)
        else:
            shutil.copy2(child, dest)
    print(f"  + seeded: {target_dir}")


def main() -> int:
    TARGET_ROOT.mkdir(parents=True, exist_ok=True)
    print(f"Seeding solutions into {TARGET_ROOT.resolve()}")
    for src in SOURCES:
        seed_one(src)
    return 0


if __name__ == "__main__":
    sys.exit(main())
