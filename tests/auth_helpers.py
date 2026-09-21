from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

from blade_auth_client.errors import InvalidTokenError
from blade_auth_client import Assignment
from blade_auth_client.users import CasdoorClaims

from blade_hub.auth.db import User, get_user_db


class MockVerifier:
    def __init__(self) -> None:
        self._claims_by_token: dict[str, dict[str, object]] = {}

    def register(self, token: str, claims: dict[str, object]) -> None:
        self._claims_by_token[token] = claims

    async def verify(self, token: str) -> dict[str, object]:
        try:
            return self._claims_by_token[token]
        except KeyError as exc:
            raise InvalidTokenError("Token is invalid") from exc


class MockProvisioner:
    async def provision_user(self, claims: CasdoorClaims) -> User:
        user_db = get_user_db()
        user = user_db.get_by_id(claims.sub)
        username = claims.preferred_username or claims.name or claims.email or claims.sub
        if user is not None:
            user = user_db.sync_user_profile(
                user.id,
                username=username,
                avatar_url=claims.picture,
            ) or user
            return user_db.sync_user_tenant(user.id, claims.pool_id, claims.org_id) or user

        created = user_db.ensure_local_user_from_claims(
            claims.sub,
            username,
            claims.picture,
        )
        if created is None:
            raise RuntimeError(f"Failed to provision user {claims.sub}")
        return created


class MockBladeAuth:
    """模拟 SDK 0.4+ ``BladeAuth`` 的最小接口。

    deps 只调 ``auth.config.cookie.name`` / ``auth.verify(token)`` /
    ``auth.provision(claims)``;别的都不需要。
    """

    def __init__(
        self,
        verifier: MockVerifier,
        provisioner: MockProvisioner,
        cookie_name: str = "blade_token",
    ) -> None:
        self._verifier = verifier
        self._provisioner = provisioner
        self.config = SimpleNamespace(cookie=SimpleNamespace(name=cookie_name))

    async def verify(self, token: str) -> CasdoorClaims:
        payload = await self._verifier.verify(token)
        return CasdoorClaims(
            sub=str(payload["sub"]),
            email=payload.get("email"),
            preferred_username=payload.get("preferred_username"),
            name=payload.get("name"),
            picture=payload.get("picture"),
            is_admin=bool(payload.get("is_admin", False)),
            pool_id=payload.get("pool_id"),
            org_id=payload.get("org_id"),
            assignments=Assignment.list_from_claim(payload.get("assignments")),
        )

    async def provision(self, claims: CasdoorClaims) -> User:
        return await self._provisioner.provision_user(claims)


def disabled_auth() -> None:
    """``get_auth()`` 返回 ``None`` 即视为 auth 未启用,deps 直接放行。"""
    return None


def install_mock_auth(monkeypatch) -> tuple[MockBladeAuth, callable]:
    """把 ``deps.get_auth`` 替换成返回 ``MockBladeAuth`` 的 lambda。"""
    import blade_hub.auth.deps as deps_module

    verifier = MockVerifier()
    auth = MockBladeAuth(verifier=verifier, provisioner=MockProvisioner())
    monkeypatch.setattr(deps_module, "get_auth", lambda: auth)

    def auth_header_for(
        user: User,
        *,
        preferred_username: str | None = None,
        email: str | None = None,
        picture: str | None = None,
    ) -> dict[str, str]:
        token = f"test-token-{uuid4().hex}"
        verifier.register(
            token,
            {
                "sub": user.id,
                "preferred_username": preferred_username or user.username,
                "email": email,
                "picture": picture or user.avatar_url,
            },
        )
        return {"Authorization": f"Bearer {token}"}

    return auth, auth_header_for
