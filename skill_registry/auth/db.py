from __future__ import annotations

import secrets
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

from pydantic import BaseModel

from ..config import settings


class User(BaseModel):
    id: str
    username: str
    avatar_url: str | None = None
    created_at: datetime


class OAuthUserInfo(BaseModel):
    provider_user_id: str
    union_id: str | None = None
    username: str
    avatar_url: str | None = None


class UserDB:
    """SQLite-backed user store for OIDC identities."""

    def __init__(self, db_path: Path, conn: sqlite3.Connection | None = None) -> None:
        self._owns_connection = conn is None
        self._provisioning_lock = threading.Lock()
        if conn is not None:
            self._conn = conn
        else:
            db_path.parent.mkdir(parents=True, exist_ok=True)
            self._conn = sqlite3.connect(str(db_path), timeout=10, check_same_thread=False)
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA busy_timeout=5000")

        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                id TEXT PRIMARY KEY,
                username TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL DEFAULT '',
                avatar_url TEXT,
                created_at TEXT NOT NULL
            )
            """
        )
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS oauth_accounts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT NOT NULL,
                provider TEXT NOT NULL,
                provider_user_id TEXT NOT NULL,
                union_id TEXT,
                provider_username TEXT,
                avatar_url TEXT,
                created_at TEXT NOT NULL,
                UNIQUE(provider, provider_user_id)
            )
            """
        )
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_oauth_accounts_user_id ON oauth_accounts(user_id)"
        )
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_oauth_accounts_union_id ON oauth_accounts(union_id)"
        )
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS skill_ownership (
                org TEXT NOT NULL,
                skill_name TEXT NOT NULL,
                owner_user_id TEXT NOT NULL,
                created_at TEXT NOT NULL,
                PRIMARY KEY (org, skill_name)
            )
            """
        )
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_skill_ownership_owner ON skill_ownership(owner_user_id)"
        )
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS skill_installations (
                user_id TEXT NOT NULL,
                org TEXT NOT NULL,
                skill_name TEXT NOT NULL,
                created_at TEXT NOT NULL,
                PRIMARY KEY (user_id, org, skill_name)
            )
            """
        )
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_skill_installations_user ON skill_installations(user_id)"
        )
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS user_bootstrap (
                user_id TEXT PRIMARY KEY,
                presets_installed_at TEXT NOT NULL
            )
            """
        )
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS dynamic_orgs (
                name TEXT PRIMARY KEY,
                root_path TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        self._conn.commit()

    def close(self) -> None:
        if self._owns_connection:
            self._conn.close()

    def get_by_id(self, user_id: str) -> User | None:
        row = self._conn.execute(
            "SELECT id, username, avatar_url, created_at FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
        if not row:
            return None
        return User(
            id=row[0],
            username=row[1],
            avatar_url=row[2],
            created_at=datetime.fromisoformat(row[3]),
        )

    def create_oauth_user(
        self,
        username: str,
        avatar_url: str | None = None,
        *,
        user_id: str | None = None,
    ) -> User:
        resolved_user_id = user_id or uuid.uuid4().hex[:12]
        now = datetime.now(timezone.utc).isoformat()
        try:
            self._conn.execute(
                """
                INSERT INTO users (id, username, password_hash, avatar_url, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (resolved_user_id, username, "", avatar_url, now),
            )
            self._conn.commit()
        except sqlite3.IntegrityError as exc:
            raise ValueError(f"Username '{username}' already exists") from exc
        return User(
            id=resolved_user_id,
            username=username,
            avatar_url=avatar_url,
            created_at=datetime.fromisoformat(now),
        )

    def ensure_unique_username(
        self,
        base_name: str,
        *,
        exclude_user_id: str | None = None,
    ) -> str:
        seed = base_name.strip() or "user"
        if not self._username_exists(seed, exclude_user_id=exclude_user_id):
            return seed

        while True:
            candidate = f"{seed}_{secrets.token_hex(2)}"
            if not self._username_exists(candidate, exclude_user_id=exclude_user_id):
                return candidate

    def sync_user_profile(
        self,
        user_id: str,
        *,
        username: str | None = None,
        avatar_url: str | None = None,
    ) -> User | None:
        current = self.get_by_id(user_id)
        if current is None:
            return None

        next_username = current.username
        if username is not None and username.strip():
            next_username = self.ensure_unique_username(
                username,
                exclude_user_id=user_id,
            )

        self._conn.execute(
            "UPDATE users SET username = ?, avatar_url = ? WHERE id = ?",
            (next_username, avatar_url, user_id),
        )
        self._conn.commit()
        return self.get_by_id(user_id)

    def link_oauth(self, user_id: str, provider: str, info: OAuthUserInfo) -> None:
        existing = self._conn.execute(
            """
            SELECT user_id
            FROM oauth_accounts
            WHERE provider = ? AND provider_user_id = ?
            """,
            (provider, info.provider_user_id),
        ).fetchone()
        if existing:
            self._conn.execute(
                """
                UPDATE oauth_accounts
                SET user_id = ?, union_id = ?, provider_username = ?, avatar_url = ?
                WHERE provider = ? AND provider_user_id = ?
                """,
                (
                    user_id,
                    info.union_id,
                    info.username,
                    info.avatar_url,
                    provider,
                    info.provider_user_id,
                ),
            )
            self._conn.commit()
            return

        now = datetime.now(timezone.utc).isoformat()
        self._conn.execute(
            """
                INSERT INTO oauth_accounts (
                    user_id,
                    provider,
                    provider_user_id,
                    union_id,
                    provider_username,
                    avatar_url,
                    created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    user_id,
                    provider,
                    info.provider_user_id,
                    info.union_id,
                    info.username,
                    info.avatar_url,
                    now,
            ),
        )
        self._conn.commit()

    def find_or_create_oauth_user(
        self,
        provider: str,
        info: OAuthUserInfo,
        *,
        update_username: bool = True,
    ) -> User:
        sync_username = info.username if update_username else None

        def lookup_existing_user_id() -> str | None:
            row = self._conn.execute(
                """
                SELECT user_id
                FROM oauth_accounts
                WHERE provider = ? AND provider_user_id = ?
                """,
                (provider, info.provider_user_id),
            ).fetchone()
            return row[0] if row else None

        # Read-only fast path: existing user with no profile sync needed.
        # Avoids contending the provisioning lock on hot verifier reads.
        if not update_username:
            existing_user_id = lookup_existing_user_id()
            if existing_user_id is not None:
                user = self.get_by_id(existing_user_id)
                if user is not None:
                    return user

        # All write paths serialize through one lock so cross-thread DB
        # mutations on the shared sqlite connection don't interleave
        # transaction state ("cannot start a transaction within a transaction").
        with self._provisioning_lock:
            for _ in range(3):
                existing_user_id = lookup_existing_user_id()
                if existing_user_id is not None:
                    user = self.get_by_id(existing_user_id)
                    if user is None:
                        user = self.create_oauth_user(
                            self.ensure_unique_username(info.username),
                            info.avatar_url,
                            user_id=existing_user_id,
                        )
                    if not update_username:
                        return user
                    self.link_oauth(existing_user_id, provider, info)
                    refreshed = self.sync_user_profile(
                        existing_user_id,
                        username=sync_username,
                        avatar_url=info.avatar_url,
                    )
                    return refreshed or user

                provisioned = self._provision_new_oauth_user(provider, info)
                if provisioned is not None:
                    if update_username:
                        refreshed = self.sync_user_profile(
                            provisioned.id,
                            username=sync_username,
                            avatar_url=info.avatar_url,
                        )
                        return refreshed or provisioned
                    return provisioned
                # provisioned is None → another process claimed (provider, sub); loop re-fetches.
        raise RuntimeError("failed to provision OAuth user")

    def _provision_new_oauth_user(
        self,
        provider: str,
        info: OAuthUserInfo,
    ) -> User | None:
        """Atomically insert users + oauth_accounts in a single transaction.

        Returns the new User on success. Returns None if (provider, provider_user_id)
        was already claimed by another writer (so the caller should re-fetch).
        """
        user_id = uuid.uuid4().hex[:12]
        now = datetime.now(timezone.utc).isoformat()
        base_name = info.username.strip() or "user"

        for _ in range(10):
            username = self.ensure_unique_username(base_name)
            try:
                self._conn.execute(
                    """
                    INSERT INTO users (id, username, password_hash, avatar_url, created_at)
                    VALUES (?, ?, '', ?, ?)
                    """,
                    (user_id, username, info.avatar_url, now),
                )
                self._conn.execute(
                    """
                    INSERT INTO oauth_accounts (
                        user_id, provider, provider_user_id, union_id,
                        provider_username, avatar_url, created_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        user_id,
                        provider,
                        info.provider_user_id,
                        info.union_id,
                        info.username,
                        info.avatar_url,
                        now,
                    ),
                )
                self._conn.commit()
                return User(
                    id=user_id,
                    username=username,
                    avatar_url=info.avatar_url,
                    created_at=datetime.fromisoformat(now),
                )
            except sqlite3.IntegrityError:
                # One INSERT failed → both rolled back atomically (single implicit txn).
                self._conn.rollback()
                claimed = self._conn.execute(
                    "SELECT 1 FROM oauth_accounts WHERE provider = ? AND provider_user_id = ?",
                    (provider, info.provider_user_id),
                ).fetchone()
                if claimed:
                    return None
                # Username collision under race; retry with a fresh suffix.
                continue
        raise RuntimeError("failed to find unique username after retries")

    def ensure_casdoor_user(
        self,
        casdoor_sub: str,
        username: str | None,
        avatar_url: str | None = None,
    ) -> User:
        return self.find_or_create_oauth_user(
            "casdoor",
            OAuthUserInfo(
                provider_user_id=casdoor_sub,
                username=username or casdoor_sub,
                avatar_url=avatar_url,
            ),
            update_username=username is not None,
        )

    def ensure_local_user_from_claims(
        self,
        user_id: str,
        username: str | None,
        avatar_url: str | None = None,
    ) -> User | None:
        existing = self.get_by_id(user_id)
        if existing is not None:
            return existing

        base_name = (username or "").strip() or user_id
        now = datetime.now(timezone.utc).isoformat()

        # Serialize sqlite writes on the shared connection. Unlike OIDC
        # provisioning, local shared-JWT SSO must not silently rename on
        # username collisions: same user_id race is recoverable; unrelated
        # username conflicts should surface as auth failure to the caller.
        with self._provisioning_lock:
            existing = self.get_by_id(user_id)
            if existing is not None:
                return existing
            try:
                self._conn.execute(
                    """
                    INSERT INTO users (id, username, password_hash, avatar_url, created_at)
                    VALUES (?, ?, '', ?, ?)
                    """,
                    (user_id, base_name, avatar_url, now),
                )
                self._conn.commit()
            except sqlite3.IntegrityError:
                self._conn.rollback()
                return self.get_by_id(user_id)

        return self.get_by_id(user_id)

    # ------------------------------------------------------------------
    # Skill ownership + installations
    # ------------------------------------------------------------------

    def record_skill_owner(self, org: str, skill_name: str, owner_user_id: str) -> None:
        """Idempotently record ownership. First writer wins; subsequent calls are no-ops."""
        now = datetime.now(timezone.utc).isoformat()
        self._conn.execute(
            """
            INSERT OR IGNORE INTO skill_ownership (org, skill_name, owner_user_id, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (org, skill_name, owner_user_id, now),
        )
        self._conn.commit()

    def get_skill_owner(self, org: str, skill_name: str) -> str | None:
        row = self._conn.execute(
            "SELECT owner_user_id FROM skill_ownership WHERE org = ? AND skill_name = ?",
            (org, skill_name),
        ).fetchone()
        return row[0] if row else None

    def delete_skill_entry(self, org: str, skill_name: str) -> None:
        """Cascade-delete ownership + all installations for a skill."""
        self._conn.execute(
            "DELETE FROM skill_ownership WHERE org = ? AND skill_name = ?",
            (org, skill_name),
        )
        self._conn.execute(
            "DELETE FROM skill_installations WHERE org = ? AND skill_name = ?",
            (org, skill_name),
        )
        self._conn.commit()

    def install_skill(self, user_id: str, org: str, skill_name: str) -> None:
        now = datetime.now(timezone.utc).isoformat()
        self._conn.execute(
            """
            INSERT OR IGNORE INTO skill_installations (user_id, org, skill_name, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (user_id, org, skill_name, now),
        )
        self._conn.commit()

    def uninstall_skill(self, user_id: str, org: str, skill_name: str) -> None:
        self._conn.execute(
            """
            DELETE FROM skill_installations
            WHERE user_id = ? AND org = ? AND skill_name = ?
            """,
            (user_id, org, skill_name),
        )
        self._conn.commit()

    def is_skill_installed(self, user_id: str, org: str, skill_name: str) -> bool:
        row = self._conn.execute(
            """
            SELECT 1 FROM skill_installations
            WHERE user_id = ? AND org = ? AND skill_name = ?
            """,
            (user_id, org, skill_name),
        ).fetchone()
        return row is not None

    def list_installed_skills(self, user_id: str) -> list[tuple[str, str]]:
        rows = self._conn.execute(
            "SELECT org, skill_name FROM skill_installations WHERE user_id = ? ORDER BY created_at",
            (user_id,),
        ).fetchall()
        return [(r[0], r[1]) for r in rows]

    def list_owned_skills(self, user_id: str) -> list[tuple[str, str]]:
        rows = self._conn.execute(
            "SELECT org, skill_name FROM skill_ownership WHERE owner_user_id = ? ORDER BY created_at",
            (user_id,),
        ).fetchall()
        return [(r[0], r[1]) for r in rows]

    # ------------------------------------------------------------------
    # Preset skill bootstrap (#110): a first-access hook inserts install
    # rows for every preset skill (no owner) so users see them as installed
    # by default. Runs exactly once per user; later uninstalls stick.
    # ------------------------------------------------------------------

    def has_bootstrapped_presets(self, user_id: str) -> bool:
        row = self._conn.execute(
            "SELECT 1 FROM user_bootstrap WHERE user_id = ?",
            (user_id,),
        ).fetchone()
        return row is not None

    def mark_presets_bootstrapped(self, user_id: str) -> None:
        now = datetime.now(timezone.utc).isoformat()
        self._conn.execute(
            """
            INSERT OR IGNORE INTO user_bootstrap (user_id, presets_installed_at)
            VALUES (?, ?)
            """,
            (user_id, now),
        )
        self._conn.commit()

    def bulk_install_preset_skills(
        self, user_id: str, preset_skill_ids: list[tuple[str, str]]
    ) -> None:
        """Idempotently install a batch of (org, skill_name) pairs for user."""
        if not preset_skill_ids:
            return
        now = datetime.now(timezone.utc).isoformat()
        rows = [(user_id, org, name, now) for org, name in preset_skill_ids]
        self._conn.executemany(
            """
            INSERT OR IGNORE INTO skill_installations (user_id, org, skill_name, created_at)
            VALUES (?, ?, ?, ?)
            """,
            rows,
        )
        self._conn.commit()

    # ------------------------------------------------------------------
    # Dynamic orgs (#110): names of user-created orgs survive restart by
    # being re-registered from the DB during startup scan_all.
    # ------------------------------------------------------------------

    def record_dynamic_org(self, name: str, root_path: str) -> None:
        now = datetime.now(timezone.utc).isoformat()
        self._conn.execute(
            """
            INSERT OR REPLACE INTO dynamic_orgs (name, root_path, created_at)
            VALUES (?, ?, ?)
            """,
            (name, root_path, now),
        )
        self._conn.commit()

    def forget_dynamic_org(self, name: str) -> None:
        self._conn.execute("DELETE FROM dynamic_orgs WHERE name = ?", (name,))
        self._conn.commit()

    def list_dynamic_orgs(self) -> list[tuple[str, str]]:
        rows = self._conn.execute(
            "SELECT name, root_path FROM dynamic_orgs ORDER BY created_at"
        ).fetchall()
        return [(r[0], r[1]) for r in rows]

    def _username_exists(
        self,
        username: str,
        *,
        exclude_user_id: str | None = None,
    ) -> bool:
        if exclude_user_id is None:
            row = self._conn.execute(
                "SELECT 1 FROM users WHERE username = ?",
                (username,),
            ).fetchone()
        else:
            row = self._conn.execute(
                "SELECT 1 FROM users WHERE username = ? AND id != ?",
                (username, exclude_user_id),
            ).fetchone()
        return row is not None


_user_db: UserDB | None = None


def configure_user_db(
    db_path: str | Path | None = None,
    *,
    conn: sqlite3.Connection | None = None,
) -> UserDB:
    global _user_db
    if _user_db is not None:
        _user_db.close()
    _user_db = UserDB(Path(db_path or settings.auth_db_path), conn=conn)
    return _user_db


def get_user_db() -> UserDB:
    global _user_db
    if _user_db is None:
        _user_db = UserDB(Path(settings.auth_db_path))
    return _user_db


def close_user_db() -> None:
    global _user_db
    if _user_db is not None:
        _user_db.close()
        _user_db = None
