"""本地模式 /tree（文件树懒加载单层列表）。"""

from fastapi import FastAPI
from fastapi.testclient import TestClient

from blade_hub.local.routers import skills as local_skills
from blade_hub.models import FileEntry, FileListResponse

_FILES = FileListResponse(
    files=[
        FileEntry(path="SKILL.md", size=10, is_binary=False),
        FileEntry(path="logo.png", size=99, is_binary=True),
        FileEntry(path="scripts/a.py", size=1, is_binary=False),
        FileEntry(path="scripts/sub/b.py", size=2, is_binary=False),
    ]
)


class _FakeScanner:
    def list_skill_files(self, skill_id):
        return _FILES if skill_id == "demo" else None


def _client(monkeypatch):
    monkeypatch.setattr(local_skills, "get_local_scanner", lambda: _FakeScanner())
    app = FastAPI()
    app.include_router(local_skills.router, prefix="/api")
    return TestClient(app)


def _tree(client, path=""):
    r = client.get("/api/skills/local/demo/tree", params={"path": path})
    assert r.status_code == 200
    return r.json()["entries"]


def test_root_lists_one_level_dirs_before_files(monkeypatch):
    entries = _tree(_client(monkeypatch))
    assert [(e["name"], e["type"]) for e in entries] == [
        ("scripts", "dir"),
        ("SKILL.md", "file"),
        ("logo.png", "file"),
    ]
    assert entries[2]["is_binary"] is True


def test_subdir_paths_are_full_and_nested_dir_collapsed(monkeypatch):
    entries = _tree(_client(monkeypatch), "scripts")
    assert [(e["path"], e["type"]) for e in entries] == [
        ("scripts/sub", "dir"),
        ("scripts/a.py", "file"),
    ]


def test_traversal_path_yields_nothing(monkeypatch):
    client = _client(monkeypatch)
    for path in ("../..", "/etc", "scripts/../.."):
        assert _tree(client, path) == []


def test_unknown_skill_404(monkeypatch):
    r = _client(monkeypatch).get("/api/skills/local/nope/tree")
    assert r.status_code == 404
