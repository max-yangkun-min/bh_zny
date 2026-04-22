from __future__ import annotations

import pytest

from blade_auth_client.users.provisioner import CasdoorClaims, LazyProvisioner


class ExampleProvisioner:
    async def ensure_user(self, claims: CasdoorClaims) -> dict[str, str | None]:
        return {"sub": claims.sub, "email": claims.email}


@pytest.mark.asyncio
async def test_lazy_provisioner_protocol_is_structural() -> None:
    provisioner = ExampleProvisioner()
    claims = CasdoorClaims(sub="user-123", email="user@example.com")

    assert isinstance(provisioner, LazyProvisioner)
    assert await provisioner.ensure_user(claims) == {
        "sub": "user-123",
        "email": "user@example.com",
    }
