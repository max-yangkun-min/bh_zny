from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, TypeVar, runtime_checkable

UserT = TypeVar("UserT")


@dataclass(slots=True)
class CasdoorClaims:
    sub: str
    email: str | None = None
    preferred_username: str | None = None
    name: str | None = None
    picture: str | None = None


@runtime_checkable
class LazyProvisioner(Protocol[UserT]):
    async def ensure_user(self, claims: CasdoorClaims) -> UserT:
        """Return an existing local user or lazily create one."""
