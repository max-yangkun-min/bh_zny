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
        # Gitea 凭证迁移：把每个 OAuth 账号映射到一个 Gitea 用户（用户名 + 加密 PAT）。
        # 旧库走 ALTER TABLE ADD COLUMN；新库 CREATE TABLE 已在上面覆盖（缺这两列也无所谓——
        # _ensure_column 是幂等的）。
        self._ensure_column("oauth_accounts", "gitea_username", "TEXT")
        self._ensure_column("oauth_accounts", "gitea_pat_encrypted", "TEXT")
        # PAT 签发时的 scope 版本。改了 PAT_SCOPES（如新增 write:organization）后
        # bump 版本号，老 PAT 的版本落后 → provisioning 自动重签。NULL = 远古版本。
        self._ensure_column("oauth_accounts", "gitea_pat_scope_version", "INTEGER")
        # 首次 PAT 就位后给用户预装 preset skill 的标志位（NULL=未装，时间戳=已装过一次）。
        self._ensure_column("oauth_accounts", "presets_installed_at", "TEXT")
        # 跨进程屏障：同一个 gitea_username 不允许属于多个 user_id。NULL 不参与
        # UNIQUE 约束（SQLite 默认行为），所以"已分配""未分配"用户可共存。
        self._conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_oauth_accounts_gitea_username "
            "ON oauth_accounts(gitea_username) WHERE gitea_username IS NOT NULL"
        )
        # 旧版表（skill_ownership / skill_installations / user_bootstrap /
        # dynamic_orgs）已废弃——对应能力下沉到 Gitea：owner = repo.owner、
        # installation = star、bootstrap = 启动期 bootstrap 模块、orgs = Gitea orgs。
        # 老库里这些表的数据不删，但本进程不再读写——这样如有回滚需求可还原。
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

    def find_user_id_by_username(self, username: str) -> str | None:
        """按 bh 用户名（users.username，UNIQUE）反查 user_id。"""
        row = self._conn.execute(
            "SELECT id FROM users WHERE username = ? LIMIT 1",
            (username,),
        ).fetchone()
        return row[0] if row else None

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
    # Schema 迁移辅助
    # ------------------------------------------------------------------

    def _ensure_column(self, table: str, column: str, decl: str) -> None:
        """幂等地给已存在的表加列。SQLite 没有 ADD COLUMN IF NOT EXISTS。

        多进程同时启动时，两个 worker 都可能在 PRAGMA 看到缺列再 ALTER；
        第二个会撞 `duplicate column name`，我们收住继续——schema 已经是
        期望状态。
        """
        rows = self._conn.execute(f"PRAGMA table_info({table})").fetchall()
        existing = {r[1] for r in rows}
        if column in existing:
            return
        try:
            self._conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")
            self._conn.commit()
        except sqlite3.OperationalError as exc:
            if "duplicate column name" not in str(exc).lower():
                raise

    # ------------------------------------------------------------------
    # Gitea 凭证存取
    # ------------------------------------------------------------------

    def has_installed_presets(self, user_id: str) -> bool:
        """该用户是否已做过一次 preset 预装（标志位）。"""
        row = self._conn.execute(
            "SELECT 1 FROM oauth_accounts "
            "WHERE user_id = ? AND presets_installed_at IS NOT NULL LIMIT 1",
            (user_id,),
        ).fetchone()
        return row is not None

    def mark_presets_installed(self, user_id: str) -> None:
        """标记该用户已预装 preset（时间戳写到其所有 oauth 行）。"""
        now = datetime.now(timezone.utc).isoformat()
        self._conn.execute(
            "UPDATE oauth_accounts SET presets_installed_at = ? WHERE user_id = ?",
            (now, user_id),
        )
        self._conn.commit()

    def reserve_gitea_username(self, user_id: str, gitea_username: str) -> bool:
        """把 gitea_username 预占给这个 user_id（PAT 仍空）。

        UNIQUE INDEX 保证跨进程互斥：如果同名 username 已属于别的 user_id，
        IntegrityError 抛出，返回 False；调用方据此走"换个名字重试"分支。
        同一 user_id 重复占名是幂等的——直接覆盖自己的 NULL 占位。
        """
        try:
            self._conn.execute(
                """
                UPDATE oauth_accounts
                SET gitea_username = ?
                WHERE user_id = ?
                """,
                (gitea_username, user_id),
            )
            self._conn.commit()
            return True
        except sqlite3.IntegrityError:
            self._conn.rollback()
            return False

    def set_gitea_pat(
        self, user_id: str, gitea_pat_encrypted: str, scope_version: int
    ) -> None:
        """把加密 PAT + 其 scope 版本写入该用户的所有 oauth_accounts 行
        （username 此前已占好）。"""
        self._conn.execute(
            """
            UPDATE oauth_accounts
            SET gitea_pat_encrypted = ?, gitea_pat_scope_version = ?
            WHERE user_id = ?
            """,
            (gitea_pat_encrypted, scope_version, user_id),
        )
        self._conn.commit()

    def set_gitea_identity(
        self, user_id: str, gitea_username: str, gitea_pat_encrypted: str, scope_version: int
    ) -> bool:
        """单条 UPDATE 原子写入 gitea_username + 加密 PAT + scope 版本。

        相比"先 reserve 用户名、再 set_gitea_pat"两步：切换用户名时不会出现
        "新用户名 + 旧 PAT"的中间错配（即便进程在两步之间崩溃）。
        UNIQUE 冲突（用户名已被别的 user 占）→ 返回 False，调用方据此中止。
        """
        try:
            self._conn.execute(
                """
                UPDATE oauth_accounts
                SET gitea_username = ?, gitea_pat_encrypted = ?, gitea_pat_scope_version = ?
                WHERE user_id = ?
                """,
                (gitea_username, gitea_pat_encrypted, scope_version, user_id),
            )
            self._conn.commit()
            return True
        except sqlite3.IntegrityError:
            self._conn.rollback()
            return False

    def get_gitea_pat_scope_version(self, user_id: str) -> int | None:
        """已签 PAT 的 scope 版本；没签或远古无版本列返回 None。"""
        row = self._conn.execute(
            """
            SELECT gitea_pat_scope_version
            FROM oauth_accounts
            WHERE user_id = ? AND gitea_pat_encrypted IS NOT NULL
            LIMIT 1
            """,
            (user_id,),
        ).fetchone()
        return row[0] if row and row[0] is not None else None

    def get_gitea_username(self, user_id: str) -> str | None:
        """已预占或已完成的 Gitea 用户名；纯 username 检查，不要求 PAT 已签。"""
        row = self._conn.execute(
            """
            SELECT gitea_username
            FROM oauth_accounts
            WHERE user_id = ? AND gitea_username IS NOT NULL
            LIMIT 1
            """,
            (user_id,),
        ).fetchone()
        return row[0] if row else None

    # blade-oauth(bo) 在 oauth_accounts 里的 provider 名（casdoor 兼容口，历史命名）。
    BO_PROVIDER = "casdoor"

    def get_provider_sub(self, user_id: str) -> str | None:
        """返回该 user_id 在 bo(BO_PROVIDER) 下的 subject（provider_user_id）——即 bo 侧用户 id。
        delegate 取 PAT 要用这个 sub 去问 bo，而不是 bh 内部的 user.id（两者不相等）。
        必须按 provider 过滤：一个 user_id 可能绑多个 provider（如同时 GitHub），不限定会
        取错别家的 subject、问 bo 查无此人。"""
        row = self._conn.execute(
            "SELECT provider_user_id FROM oauth_accounts WHERE user_id = ? AND provider = ? LIMIT 1",
            (user_id, self.BO_PROVIDER),
        ).fetchone()
        return row[0] if row else None

    def get_gitea_credentials(self, user_id: str) -> tuple[str, str] | None:
        """完成态：username + PAT 都 ready 时返回 (username, encrypted_pat)。

        一个 user_id 可能对应多个 OAuth 行（如同时绑了 Casdoor 和 GitHub）；
        随便取一行有 Gitea 凭证的即可——provisioning 保证一个 user_id 始终
        指向同一个 Gitea 用户。
        """
        row = self._conn.execute(
            """
            SELECT gitea_username, gitea_pat_encrypted
            FROM oauth_accounts
            WHERE user_id = ?
              AND gitea_username IS NOT NULL
              AND gitea_pat_encrypted IS NOT NULL
            LIMIT 1
            """,
            (user_id,),
        ).fetchone()
        if not row:
            return None
        return row[0], row[1]

    def find_gitea_username_owner(self, gitea_username: str) -> str | None:
        """查 Gitea 用户名当前属于哪个 user_id——用于探测时排除已分配的名字。"""
        row = self._conn.execute(
            "SELECT user_id FROM oauth_accounts WHERE gitea_username = ? LIMIT 1",
            (gitea_username,),
        ).fetchone()
        return row[0] if row else None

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
