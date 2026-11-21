"""OIDC 身份存储（users / oauth_accounts）——SQLAlchemy 同步 ORM 版。

原为裸 sqlite3 + 手写 SQL（`?` 占位符、AUTOINCREMENT、partial index、PRAGMA），
换驱动即崩、迁 PG/达梦困难。改为经 ORM（.models）访问，可移植：
- 默认 SQLite（auth_db_path 独立文件，存量盒子零迁移）；
- 配了 ``BLADE_HUB_DATABASE_URL`` → 与 resources 共用同一个 PG/达梦库，表由 Alembic 建。

对外 API（方法签名、返回的 pydantic User/OAuthUserInfo、provisioning 并发语义、
IntegrityError 重试）保持不变。schema 迁移不再手写 ALTER——SQLite 靠 create_all
幂等，PG 靠 Alembic。
"""

from __future__ import annotations

import logging
import secrets
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from pydantic import BaseModel
from sqlalchemy import create_engine, event, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from ..config import settings
from .models import AUTOMATIC_INSTALL_SOURCES, AUTOMATIC_REMOVED_SOURCES, AuthBase, AuthUser, OAuthAccount, PresetInstall, SkillInstallIntent


logger = logging.getLogger(__name__)


class User(BaseModel):
    id: str
    username: str
    avatar_url: str | None = None
    created_at: datetime
    # 见 AuthUser.pool_id / org_id 的注释。
    pool_id: str | None = None
    org_id: str | None = None


class OAuthUserInfo(BaseModel):
    provider_user_id: str
    union_id: str | None = None
    username: str
    avatar_url: str | None = None


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _to_user(row: AuthUser) -> User:
    return User(
        id=row.id,
        username=row.username,
        avatar_url=row.avatar_url,
        created_at=datetime.fromisoformat(row.created_at),
        pool_id=row.pool_id,
        org_id=row.org_id,
    )


def _auth_engine_url(db_path: Path) -> str:
    """auth engine 的同步 URL：配了 DATABASE_URL 走统一 PG/达梦（同步驱动），
    否则用 auth 自己的 sqlite 文件。

    只在 database_url 是【非 sqlite】外部库时才改道——sqlite 情形（含
    database_url=sqlite:///... 这种 external_db()=False 的场景）一律回落 auth_db_path，
    与 main.py 里裸 sqlite3 的数据代号/降级机制(读 auth_db_path)保持同一个文件，
    避免"auth 表在 A、代号检查在 B"的错配。"""
    raw = settings.database_url.strip()
    if raw and not raw.startswith("sqlite"):
        if raw.startswith("postgresql+asyncpg://"):
            return raw.replace("postgresql+asyncpg://", "postgresql+psycopg://", 1)
        if raw.startswith("postgresql://") or raw.startswith("postgres://"):
            return raw.replace("postgres://", "postgresql://", 1).replace(
                "postgresql://", "postgresql+psycopg://", 1
            )
        return raw  # dm+dmPython:// 等同步驱动原样用
    return f"sqlite:///{db_path}"


class UserDB:
    """SQLite/PG 通用的 OIDC 身份存储（同步 ORM）。"""

    def __init__(self, db_path: Path) -> None:
        self._provisioning_lock = threading.Lock()
        url = _auth_engine_url(db_path)
        self._is_sqlite = url.startswith("sqlite")
        connect_args: dict[str, object] = {}
        engine_kwargs: dict[str, object] = {}
        if self._is_sqlite:
            connect_args["check_same_thread"] = False
            db_path.parent.mkdir(parents=True, exist_ok=True)
        else:
            # 摁住连接数：非 sqlite 默认池是 5+10 overflow，与 resources engine(5+5) 及
            # deploy/postgres 的 max_connections 预算(按两套池各 5+5 算)对齐，避免多 worker
            # 下 auth 池撑爆连接数触发 too many connections。
            engine_kwargs["pool_size"] = 5
            engine_kwargs["max_overflow"] = 5
            engine_kwargs["pool_pre_ping"] = True
        self._engine = create_engine(
            url, future=True, connect_args=connect_args, **engine_kwargs
        )

        if self._is_sqlite:

            @event.listens_for(self._engine, "connect")
            def _pragma(dbapi_conn, _rec) -> None:  # noqa: ANN001
                cur = dbapi_conn.cursor()
                try:
                    cur.execute("PRAGMA journal_mode=WAL")
                    cur.execute("PRAGMA busy_timeout=5000")
                finally:
                    cur.close()

            # SQLite：create_all 幂等建表（存量库已有则 no-op，匹配旧 schema）。
            # PG/达梦：表由 Alembic 建（init_db 跑 upgrade head），这里不 create_all。
            AuthBase.metadata.create_all(self._engine)
            self._ensure_sqlite_legacy_schema()

        self._sessionmaker: sessionmaker[Session] = sessionmaker(
            bind=self._engine, autoflush=False, expire_on_commit=False, future=True
        )

    @contextmanager
    def _session(self) -> Iterator[Session]:
        s = self._sessionmaker()
        try:
            yield s
        finally:
            s.close()

    def close(self) -> None:
        self._engine.dispose()

    def _ensure_sqlite_legacy_schema(self) -> None:
        """给存量 SQLite auth.db 补历史 ALTER 加的列 + 索引。

        create_all 不会给【已存在】的表加列/索引——老盒子的 oauth_accounts 可能缺
        gitea_* / presets_installed_at，不补则首次读 gitea 凭证即
        `no such column`。全新库这些已由 create_all 建好，这里 IF NOT EXISTS / 吞
        duplicate 都是 no-op。仅 SQLite 走这条（PG 由 Alembic 管）。
        """
        from sqlalchemy import text

        with self._engine.begin() as conn:
            for col, decl in (
                ("gitea_username", "TEXT"),
                ("gitea_pat_encrypted", "TEXT"),
                ("gitea_pat_scope_version", "INTEGER"),
                ("presets_installed_at", "TEXT"),
            ):
                try:
                    conn.exec_driver_sql(f"ALTER TABLE oauth_accounts ADD COLUMN {col} {decl}")
                except Exception:  # noqa: BLE001 — duplicate column：已存在，忽略
                    pass
            for col in ("pool_id", "org_id"):
                try:
                    conn.exec_driver_sql(f"ALTER TABLE users ADD COLUMN {col} TEXT")
                except Exception:  # noqa: BLE001 — duplicate column：已存在，忽略
                    pass
            for ddl in (
                "CREATE INDEX IF NOT EXISTS idx_users_org_id ON users(org_id)",
                "CREATE INDEX IF NOT EXISTS idx_oauth_accounts_user_id "
                "ON oauth_accounts(user_id)",
                "CREATE INDEX IF NOT EXISTS idx_oauth_accounts_union_id "
                "ON oauth_accounts(union_id)",
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_oauth_accounts_gitea_username "
                "ON oauth_accounts(gitea_username) WHERE gitea_username IS NOT NULL",
            ):
                conn.execute(text(ddl))

    # ------------------------------------------------------------------
    # 用户读写
    # ------------------------------------------------------------------

    def get_by_id(self, user_id: str) -> User | None:
        with self._session() as s:
            row = s.get(AuthUser, user_id)
            return _to_user(row) if row else None

    def usernames_by_ids(self, user_ids: list[str]) -> dict[str, str]:
        """一批 user_id → 用户名（不存在的不在返回里）。一次查询，别逐个 get_by_id。"""
        ids = list({u for u in user_ids if u})
        if not ids:
            return {}
        with self._session() as s:
            rows = s.execute(select(AuthUser.id, AuthUser.username).where(AuthUser.id.in_(ids))).all()
        return {uid: name for uid, name in rows}

    def subs_by_user_ids(self, user_ids: list[str]) -> dict[str, str]:
        """一批 bh user_id → bo sub（oauth_accounts.provider_user_id）。没绑 bo 的不在返回里。"""
        ids = list({u for u in user_ids if u})
        if not ids:
            return {}
        with self._session() as s:
            rows = s.execute(select(OAuthAccount.user_id, OAuthAccount.provider_user_id).where(
                OAuthAccount.user_id.in_(ids), OAuthAccount.provider == self.BO_PROVIDER,
            )).all()
        return {uid: sub for uid, sub in rows}

    def find_user_id_by_username(self, username: str) -> str | None:
        """按 bh 用户名（users.username，UNIQUE）反查 user_id。"""
        with self._session() as s:
            return s.scalar(select(AuthUser.id).where(AuthUser.username == username).limit(1))

    def find_user_id_by_provider_user_id(
        self, provider_user_id: str, provider: str | None = None
    ) -> str | None:
        """按外部 IdP 身份（oauth_accounts.provider_user_id，即 casdoor sub）反查 bh 内部 user_id。

        跨服务只认 casdoor sub（bos/ba 手里只有它），而 bh 内部用自己生成的短 user_id；
        服务票入口据此把外部 sub 翻译成内部 id。默认 provider=casdoor（BO_PROVIDER）。"""
        prov = provider or self.BO_PROVIDER
        with self._session() as s:
            return s.scalar(
                select(OAuthAccount.user_id).where(
                    OAuthAccount.provider == prov,
                    OAuthAccount.provider_user_id == provider_user_id,
                ).limit(1)
            )

    def create_oauth_user(
        self,
        username: str,
        avatar_url: str | None = None,
        *,
        user_id: str | None = None,
    ) -> User:
        resolved_user_id = user_id or uuid.uuid4().hex[:12]
        now = _now_iso()
        with self._session() as s:
            s.add(
                AuthUser(
                    id=resolved_user_id,
                    username=username,
                    password_hash="",
                    avatar_url=avatar_url,
                    created_at=now,
                )
            )
            try:
                s.commit()
            except IntegrityError as exc:
                s.rollback()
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
            next_username = self.ensure_unique_username(username, exclude_user_id=user_id)

        with self._session() as s:
            s.execute(
                update(AuthUser)
                .where(AuthUser.id == user_id)
                .values(username=next_username, avatar_url=avatar_url)
            )
            s.commit()
        return self.get_by_id(user_id)

    def sync_user_tenant(self, user_id: str, pool_id: str | None, org_id: str | None) -> User | None:
        """把令牌里的渠道/组织写到用户行；没变化不写（每请求都会调，别白白产生写事务）。

        令牌里没有这两个字段（老 bo）时传 None，不覆盖已有值。
        """
        current = self.get_by_id(user_id)
        if current is None:
            return None
        values: dict[str, str] = {}
        if pool_id is not None and pool_id != current.pool_id:
            values["pool_id"] = pool_id
        if org_id is not None and org_id != current.org_id:
            values["org_id"] = org_id
        if not values:
            return current
        with self._session() as s:
            s.execute(update(AuthUser).where(AuthUser.id == user_id).values(**values))
            s.commit()
        return self.get_by_id(user_id)

    # ------------------------------------------------------------------
    # OAuth 账号
    # ------------------------------------------------------------------

    def link_oauth(self, user_id: str, provider: str, info: OAuthUserInfo) -> None:
        with self._session() as s:
            existing = s.scalar(
                select(OAuthAccount.user_id).where(
                    OAuthAccount.provider == provider,
                    OAuthAccount.provider_user_id == info.provider_user_id,
                )
            )
            if existing is not None:
                s.execute(
                    update(OAuthAccount)
                    .where(
                        OAuthAccount.provider == provider,
                        OAuthAccount.provider_user_id == info.provider_user_id,
                    )
                    .values(
                        user_id=user_id,
                        union_id=info.union_id,
                        provider_username=info.username,
                        avatar_url=info.avatar_url,
                    )
                )
                s.commit()
                return

            s.add(
                OAuthAccount(
                    user_id=user_id,
                    provider=provider,
                    provider_user_id=info.provider_user_id,
                    union_id=info.union_id,
                    provider_username=info.username,
                    avatar_url=info.avatar_url,
                    created_at=_now_iso(),
                )
            )
            s.commit()

    def find_or_create_oauth_user(
        self,
        provider: str,
        info: OAuthUserInfo,
        *,
        update_username: bool = True,
    ) -> User:
        sync_username = info.username if update_username else None

        def lookup_existing_user_id() -> str | None:
            with self._session() as s:
                return s.scalar(
                    select(OAuthAccount.user_id).where(
                        OAuthAccount.provider == provider,
                        OAuthAccount.provider_user_id == info.provider_user_id,
                    )
                )

        # Repeated OIDC reads for an unchanged profile should remain read-only.
        # Profile changes and missing linked users still use the serialized path.
        with self._session() as s:
            row = s.execute(
                select(AuthUser, OAuthAccount)
                .join(OAuthAccount, OAuthAccount.user_id == AuthUser.id)
                .where(
                    OAuthAccount.provider == provider,
                    OAuthAccount.provider_user_id == info.provider_user_id,
                )
            ).first()
            if row is not None:
                user, identity = row
                if not update_username or (
                    user.username == info.username.strip()
                    and user.avatar_url == info.avatar_url
                    and identity.provider_username == info.username
                    and identity.avatar_url == info.avatar_url
                    and identity.union_id == info.union_id
                ):
                    return _to_user(user)

        # All write paths serialize through one lock so concurrent provisioning
        # doesn't interleave（跨进程再靠 UNIQUE / partial index 兜底）。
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
        """在单个事务里原子插入 users + oauth_accounts。

        成功返回新 User。若 (provider, provider_user_id) 已被别的 writer 抢占，
        返回 None（调用方据此 re-fetch）。
        """
        user_id = uuid.uuid4().hex[:12]
        now = _now_iso()
        base_name = info.username.strip() or "user"

        for _ in range(10):
            username = self.ensure_unique_username(base_name)
            with self._session() as s:
                s.add(
                    AuthUser(
                        id=user_id,
                        username=username,
                        password_hash="",
                        avatar_url=info.avatar_url,
                        created_at=now,
                    )
                )
                s.add(
                    OAuthAccount(
                        user_id=user_id,
                        provider=provider,
                        provider_user_id=info.provider_user_id,
                        union_id=info.union_id,
                        provider_username=info.username,
                        avatar_url=info.avatar_url,
                        created_at=now,
                    )
                )
                try:
                    s.commit()
                except IntegrityError:
                    # 一条 INSERT 失败 → 整个事务回滚（users/oauth 同事务）。
                    s.rollback()
                    claimed = s.scalar(
                        select(OAuthAccount.id).where(
                            OAuthAccount.provider == provider,
                            OAuthAccount.provider_user_id == info.provider_user_id,
                        )
                    )
                    if claimed is not None:
                        return None
                    # Username collision under race; retry with a fresh suffix.
                    continue
            return User(
                id=user_id,
                username=username,
                avatar_url=info.avatar_url,
                created_at=datetime.fromisoformat(now),
            )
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
        now = _now_iso()

        # 与 OIDC provisioning 不同：本地 shared-JWT SSO 不能在用户名冲突时静默改名——
        # 同 user_id 竞争可恢复；不相关的用户名冲突应作为 auth 失败上抛。
        with self._provisioning_lock:
            existing = self.get_by_id(user_id)
            if existing is not None:
                return existing
            with self._session() as s:
                s.add(
                    AuthUser(
                        id=user_id,
                        username=base_name,
                        password_hash="",
                        avatar_url=avatar_url,
                        created_at=now,
                    )
                )
                try:
                    s.commit()
                except IntegrityError:
                    s.rollback()
                    return self.get_by_id(user_id)

        return self.get_by_id(user_id)

    # ------------------------------------------------------------------
    # Gitea 凭证存取
    # ------------------------------------------------------------------

    def has_installed_presets(self, user_id: str) -> bool:
        """该用户是否已做过一次 preset 预装（标志位）。"""
        with self._session() as s:
            row = s.scalar(
                select(OAuthAccount.id).where(
                    OAuthAccount.user_id == user_id,
                    OAuthAccount.presets_installed_at.is_not(None),
                )
            )
        return row is not None

    def preset_installs_seen(self, user_id: str) -> set[str]:
        """该用户已处理过的精选 repo 集合（"org/skill--xxx"，casefold）。"""
        with self._session() as s:
            rows = s.scalars(
                select(PresetInstall.repo).where(PresetInstall.user_id == user_id)
            ).all()
        return set(rows)

    def skill_install_intents(self, user_id: str) -> dict[str, dict]:
        with self._session() as s:
            return {r.repo: {"source": r.source, "skill_org": r.skill_org, "repo_name": r.repo_name}
                    for r in s.scalars(select(SkillInstallIntent).where(SkillInstallIntent.user_id == user_id)).all()}

    def set_skill_install_intent(self, user_id: str, repo: str, source: str, org: str, name: str) -> None:
        """个人明确意图先登记再调用 Gitea；自动流程不得覆盖个人选择。"""
        with self._session() as s:
            for _ in range(2):
                row = s.get(SkillInstallIntent, (user_id, repo))
                if row is None:
                    s.add(SkillInstallIntent(user_id=user_id, repo=repo, source=source, skill_org=org, repo_name=name))
                elif source in ("manual", "manual_removed") or row.source in AUTOMATIC_INSTALL_SOURCES + AUTOMATIC_REMOVED_SOURCES:
                    s.execute(update(SkillInstallIntent).where(
                        SkillInstallIntent.user_id == user_id, SkillInstallIntent.repo == repo,
                        *([] if source in ("manual", "manual_removed") else
                          [SkillInstallIntent.source.in_(AUTOMATIC_INSTALL_SOURCES + AUTOMATIC_REMOVED_SOURCES)]),
                    ).values(source=source, skill_org=org, repo_name=name))
                try:
                    s.commit()
                    return
                except IntegrityError:
                    s.rollback()
            raise RuntimeError("无法登记 Skill 安装来源")

    def mark_preset_installs(
        self, user_id: str, repos: list[str], *, set_legacy_flag: bool = False
    ) -> None:
        """登记这些精选 repo 已替该用户处理。幂等：已有的行跳过。

        ``set_legacy_flag``：同一事务里把旧「每人一次」标志位也置上（滚动升级期间旧副本
        见它为空会把所有预装重 star 一遍）。必须和哨兵行同一事务——分开提交、中间失败
        会留下「有标志位、无哨兵」，下次被当成老用户只登记不装。
        """
        if not repos and not set_legacy_flag:
            return
        now = _now_iso()
        with self._session() as s:
            # 并发同用户两路同时登记：撞主键 → 整批回滚，重读一次再补差集。两路扫到的
            # 集合可能不同（目录变了/一路只扫了一半），直接当成功会把输家独有的行丢掉，
            # 下周期又把用户已卸载的重装回来。
            for attempt in range(2):
                seen = set(
                    s.scalars(
                        select(PresetInstall.repo).where(PresetInstall.user_id == user_id)
                    ).all()
                )
                # add / execute（会 autoflush 待插入行）/ commit 都可能撞主键，整段兜住
                try:
                    for repo in repos:
                        if repo not in seen:
                            s.add(PresetInstall(user_id=user_id, repo=repo, created_at=now))
                    if set_legacy_flag:
                        s.execute(
                            update(OAuthAccount)
                            .where(
                                OAuthAccount.user_id == user_id,
                                OAuthAccount.presets_installed_at.is_(None),
                            )
                            .values(presets_installed_at=now)
                        )
                    s.commit()
                    return
                except IntegrityError:
                    s.rollback()
            logger.warning("preset_installs 登记两次撞主键 user=%s，放弃（下周期重试）", user_id)

    def reserve_gitea_username(self, user_id: str, gitea_username: str) -> bool:
        """把 gitea_username 预占给这个 user_id（PAT 仍空）。

        partial unique index 保证跨进程互斥：同名已属别的 user_id → IntegrityError →
        返回 False，调用方据此走"换名重试"。同一 user_id 重复占名幂等。
        """
        with self._session() as s:
            try:
                # Core update() 立即执行 SQL（约束冲突在此抛，不在 commit）——
                # 故 execute 必须进 try。
                s.execute(
                    update(OAuthAccount)
                    .where(OAuthAccount.user_id == user_id)
                    .values(gitea_username=gitea_username)
                )
                s.commit()
                return True
            except IntegrityError:
                s.rollback()
                return False

    def set_gitea_pat(self, user_id: str, gitea_pat_encrypted: str, scope_version: int) -> None:
        """把加密 PAT + scope 版本写入该用户所有 oauth_accounts 行（username 已占好）。"""
        with self._session() as s:
            s.execute(
                update(OAuthAccount)
                .where(OAuthAccount.user_id == user_id)
                .values(
                    gitea_pat_encrypted=gitea_pat_encrypted,
                    gitea_pat_scope_version=scope_version,
                )
            )
            s.commit()

    def set_gitea_identity(
        self, user_id: str, gitea_username: str, gitea_pat_encrypted: str, scope_version: int
    ) -> bool:
        """单条 UPDATE 原子写入 gitea_username + 加密 PAT + scope 版本。

        避免"新用户名 + 旧 PAT"的中间错配。UNIQUE 冲突（用户名被别人占）→ False。
        """
        with self._session() as s:
            try:
                # Core update() 立即执行 SQL（约束冲突在此抛，不在 commit）——execute 进 try。
                s.execute(
                    update(OAuthAccount)
                    .where(OAuthAccount.user_id == user_id)
                    .values(
                        gitea_username=gitea_username,
                        gitea_pat_encrypted=gitea_pat_encrypted,
                        gitea_pat_scope_version=scope_version,
                    )
                )
                s.commit()
                return True
            except IntegrityError:
                s.rollback()
                return False

    def get_gitea_pat_scope_version(self, user_id: str) -> int | None:
        """已签 PAT 的 scope 版本；没签或远古无版本返回 None。"""
        with self._session() as s:
            return s.scalar(
                select(OAuthAccount.gitea_pat_scope_version)
                .where(
                    OAuthAccount.user_id == user_id,
                    OAuthAccount.gitea_pat_encrypted.is_not(None),
                )
                .limit(1)
            )

    def get_gitea_username(self, user_id: str) -> str | None:
        """已预占或已完成的 Gitea 用户名；不要求 PAT 已签。"""
        with self._session() as s:
            return s.scalar(
                select(OAuthAccount.gitea_username)
                .where(
                    OAuthAccount.user_id == user_id,
                    OAuthAccount.gitea_username.is_not(None),
                )
                .limit(1)
            )

    # blade-oauth(bo) 在 oauth_accounts 里的 provider 名（casdoor 兼容口，历史命名）。
    BO_PROVIDER = "casdoor"

    def get_provider_sub(self, user_id: str) -> str | None:
        """返回该 user_id 在 bo(BO_PROVIDER) 下的 subject（provider_user_id）。

        必须按 provider 过滤：一个 user_id 可能绑多个 provider，不限定会取错。
        """
        with self._session() as s:
            return s.scalar(
                select(OAuthAccount.provider_user_id)
                .where(
                    OAuthAccount.user_id == user_id,
                    OAuthAccount.provider == self.BO_PROVIDER,
                )
                .limit(1)
            )

    def get_gitea_credentials(self, user_id: str) -> tuple[str, str] | None:
        """完成态：username + PAT 都 ready 时返回 (username, encrypted_pat)。"""
        with self._session() as s:
            row = s.execute(
                select(OAuthAccount.gitea_username, OAuthAccount.gitea_pat_encrypted)
                .where(
                    OAuthAccount.user_id == user_id,
                    OAuthAccount.gitea_username.is_not(None),
                    OAuthAccount.gitea_pat_encrypted.is_not(None),
                )
                .limit(1)
            ).first()
        if not row:
            return None
        return row[0], row[1]

    def find_gitea_username_owner(self, gitea_username: str) -> str | None:
        """查 Gitea 用户名当前属于哪个 user_id——用于探测时排除已分配的名字。"""
        with self._session() as s:
            return s.scalar(
                select(OAuthAccount.user_id)
                .where(OAuthAccount.gitea_username == gitea_username)
                .limit(1)
            )

    def _username_exists(
        self,
        username: str,
        *,
        exclude_user_id: str | None = None,
    ) -> bool:
        stmt = select(AuthUser.id).where(AuthUser.username == username)
        if exclude_user_id is not None:
            stmt = stmt.where(AuthUser.id != exclude_user_id)
        with self._session() as s:
            return s.scalar(stmt.limit(1)) is not None


_user_db: UserDB | None = None


def configure_user_db(db_path: str | Path | None = None) -> UserDB:
    global _user_db
    if _user_db is not None:
        _user_db.close()
    _user_db = UserDB(Path(db_path or settings.auth_db_path))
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
