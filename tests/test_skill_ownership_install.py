"""UserDB-level tests for skill ownership and install relations."""
from __future__ import annotations

import sqlite3

import pytest

from skill_registry.auth.db import UserDB, close_user_db, configure_user_db


@pytest.fixture
def user_db():
    conn = sqlite3.connect(":memory:", check_same_thread=False)
    db = configure_user_db("/tmp/test-ownership.db", conn=conn)
    try:
        yield db
    finally:
        close_user_db()
        conn.close()


def test_record_owner_is_idempotent(user_db: UserDB) -> None:
    user_db.record_skill_owner("acme", "hello", "user-a")
    user_db.record_skill_owner("acme", "hello", "user-b")  # second call ignored
    assert user_db.get_skill_owner("acme", "hello") == "user-a"


def test_get_owner_returns_none_when_absent(user_db: UserDB) -> None:
    assert user_db.get_skill_owner("acme", "nope") is None


def test_install_is_idempotent(user_db: UserDB) -> None:
    user_db.install_skill("user-a", "acme", "hello")
    user_db.install_skill("user-a", "acme", "hello")
    assert user_db.is_skill_installed("user-a", "acme", "hello") is True
    assert user_db.list_installed_skills("user-a") == [("acme", "hello")]


def test_uninstall_removes_row(user_db: UserDB) -> None:
    user_db.install_skill("user-a", "acme", "hello")
    user_db.uninstall_skill("user-a", "acme", "hello")
    assert user_db.is_skill_installed("user-a", "acme", "hello") is False
    assert user_db.list_installed_skills("user-a") == []


def test_list_installed_scoped_to_user(user_db: UserDB) -> None:
    user_db.install_skill("user-a", "acme", "hello")
    user_db.install_skill("user-b", "acme", "hello")
    user_db.install_skill("user-a", "acme", "world")
    assert sorted(user_db.list_installed_skills("user-a")) == [
        ("acme", "hello"),
        ("acme", "world"),
    ]
    assert user_db.list_installed_skills("user-b") == [("acme", "hello")]


def test_delete_skill_entry_cascades(user_db: UserDB) -> None:
    user_db.record_skill_owner("acme", "hello", "user-a")
    user_db.install_skill("user-a", "acme", "hello")
    user_db.install_skill("user-b", "acme", "hello")

    user_db.delete_skill_entry("acme", "hello")

    assert user_db.get_skill_owner("acme", "hello") is None
    assert user_db.list_installed_skills("user-a") == []
    assert user_db.list_installed_skills("user-b") == []


def test_list_owned_skills(user_db: UserDB) -> None:
    user_db.record_skill_owner("acme", "hello", "user-a")
    user_db.record_skill_owner("acme", "world", "user-a")
    user_db.record_skill_owner("acme", "other", "user-b")

    assert sorted(user_db.list_owned_skills("user-a")) == [
        ("acme", "hello"),
        ("acme", "world"),
    ]
    assert user_db.list_owned_skills("user-b") == [("acme", "other")]
    assert user_db.list_owned_skills("user-c") == []
