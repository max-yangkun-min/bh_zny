from __future__ import annotations

from dataclasses import dataclass
from types import SimpleNamespace
from uuid import uuid4

from blade_auth_client.errors import InvalidTokenError
from blade_auth_client.users import CasdoorClaims

from skill_registry.auth.db import User, get_user_db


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
    async def ensure_user(self, claims: CasdoorClaims) -> User:
        user_db = get_user_db()
        user = user_db.get_by_id(claims.sub)
        username = claims.preferred_username or claims.name or claims.email or claims.sub
        if user is not None:
            return user_db.sync_user_profile(
                user.id,
                username=username,
                avatar_url=claims.picture,
            ) or user

        created = user_db.ensure_local_user_from_claims(
            claims.sub,
            username,
            claims.picture,
        )
        if created is None:
            raise RuntimeError(f"Failed to provision user {claims.sub}")
        return created


@dataclass(slots=True)
class MockAuthRuntime:
    enabled: bool
    verifier: MockVerifier | None = None
    provisioner: MockProvisioner | None = None
    config: object | None = None


def disabled_auth_runtime() -> MockAuthRuntime:
    return MockAuthRuntime(enabled=False)


def install_mock_auth(monkeypatch) -> tuple[MockAuthRuntime, callable]:
    import skill_registry.auth.deps as deps_module

    verifier = MockVerifier()
    runtime = MockAuthRuntime(
        enabled=True,
        verifier=verifier,
        provisioner=MockProvisioner(),
        config=SimpleNamespace(cookie_name="blade_token"),
    )
    monkeypatch.setattr(deps_module, "get_auth_runtime", lambda: runtime)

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

    return runtime, auth_header_for
