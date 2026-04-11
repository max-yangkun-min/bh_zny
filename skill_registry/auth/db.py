from __future__ import annotations

import secrets
import sqlite3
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
    """SQLite-backed user store for OAuth identities."""

    def __init__(self, db_path: Path, conn: sqlite3.Connection | None = None) -> None:
        self._owns_connection = conn is None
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

    def create_oauth_user(self, username: str, avatar_url: str | None = None) -> User:
        user_id = uuid.uuid4().hex[:12]
        now = datetime.now(timezone.utc).isoformat()
        try:
            self._conn.execute(
                """
                INSERT INTO users (id, username, password_hash, avatar_url, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (user_id, username, "", avatar_url, now),
            )
            self._conn.commit()
        except sqlite3.IntegrityError as exc:
            raise ValueError(f"Username '{username}' already exists") from exc
        return User(
            id=user_id,
            username=username,
            avatar_url=avatar_url,
            created_at=datetime.fromisoformat(now),
        )

    def ensure_unique_username(self, base_name: str) -> str:
        seed = base_name.strip() or "user"
        if not self._conn.execute(
            "SELECT 1 FROM users WHERE username = ?",
            (seed,),
        ).fetchone():
            return seed

        while True:
            candidate = f"{seed}_{secrets.token_hex(2)}"
            if not self._conn.execute(
                "SELECT 1 FROM users WHERE username = ?",
                (candidate,),
            ).fetchone():
                return candidate

    def update_avatar(self, user_id: str, avatar_url: str | None) -> None:
        self._conn.execute(
            "UPDATE users SET avatar_url = ? WHERE id = ?",
            (avatar_url, user_id),
        )
        self._conn.commit()

    def _find_existing_user_id_by_union_id(self, union_id: str) -> str | None:
        row = self._conn.execute(
            """
            SELECT oauth_accounts.user_id
            FROM oauth_accounts
            JOIN users ON users.id = oauth_accounts.user_id
            WHERE oauth_accounts.union_id = ?
            ORDER BY oauth_accounts.id ASC
            LIMIT 1
            """,
            (union_id,),
        ).fetchone()
        return row[0] if row else None

    def _recover_missing_user_for_oauth(
        self,
        provider: str,
        info: OAuthUserInfo,
    ) -> str:
        recovered_user_id: str | None = None
        if info.union_id:
            recovered_user_id = self._find_existing_user_id_by_union_id(info.union_id)

        if recovered_user_id is None:
            username = self.ensure_unique_username(info.username)
            user = self.create_oauth_user(username, info.avatar_url)
            recovered_user_id = user.id

        self.link_oauth(recovered_user_id, provider, info)
        self.update_avatar(recovered_user_id, info.avatar_url)
        return recovered_user_id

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

    def find_or_create_oauth_user(self, provider: str, info: OAuthUserInfo) -> User:
        row = self._conn.execute(
            """
            SELECT user_id
            FROM oauth_accounts
            WHERE provider = ? AND provider_user_id = ?
            """,
            (provider, info.provider_user_id),
        ).fetchone()
        if row:
            existing_user_id = row[0]
            user = self.get_by_id(existing_user_id)
            if user is None:
                existing_user_id = self._recover_missing_user_for_oauth(provider, info)
                user = self.get_by_id(existing_user_id)
                if user is None:
                    raise ValueError(f"User '{existing_user_id}' not found after OAuth recovery")
                return user
            self.link_oauth(existing_user_id, provider, info)
            self.update_avatar(existing_user_id, info.avatar_url)
            return user

        user_id: str | None = None
        if info.union_id:
            user_id = self._find_existing_user_id_by_union_id(info.union_id)

        if user_id is None:
            username = self.ensure_unique_username(info.username)
            user = self.create_oauth_user(username, info.avatar_url)
            user_id = user.id

        self.link_oauth(user_id, provider, info)
        self.update_avatar(user_id, info.avatar_url)
        user = self.get_by_id(user_id)
        if user is None:
            raise ValueError(f"User '{user_id}' not found after OAuth login")
        return user

    def ensure_service_user(self, provider: str, username: str) -> User:
        """Find or create a user for service-to-service auth (e.g. blade-agent).

        Unlike find_or_create_oauth_user, this avoids calling link_oauth for
        existing accounts so that union_id / avatar_url are never overwritten
        with NULL.
        """
        row = self._conn.execute(
            """
            SELECT user_id
            FROM oauth_accounts
            WHERE provider = ? AND provider_user_id = ?
            """,
            (provider, username),
        ).fetchone()
        if row:
            user = self.get_by_id(row[0])
            if user is not None:
                return user

        info = OAuthUserInfo(provider_user_id=username, username=username)
        return self.find_or_create_oauth_user(provider, info)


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
