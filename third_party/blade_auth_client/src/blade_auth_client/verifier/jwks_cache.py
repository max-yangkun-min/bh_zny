from __future__ import annotations

import json
import logging
import time
from typing import Any, Callable

import httpx
import jwt

from blade_auth_client.casdoor.client import OidcClient
from blade_auth_client.config import AuthConfig
from blade_auth_client.errors import InvalidTokenError, JwksUnavailableError

LOGGER = logging.getLogger(__name__)


class JwksCache:
    def __init__(
        self,
        config: AuthConfig,
        http_client: httpx.AsyncClient | None = None,
        *,
        oidc_client: OidcClient | None = None,
        clock: Callable[[], float] | None = None,
        logger: logging.Logger | None = None,
    ) -> None:
        self._config = config
        self._http_client = http_client or httpx.AsyncClient(timeout=10.0)
        self._oidc_client = oidc_client or OidcClient(config, http_client=self._http_client)
        self._clock = clock or time.monotonic
        self._logger = logger or LOGGER
        self._jwks: dict[str, Any] | None = None
        self._expires_at = 0.0

    async def get_jwks(self) -> dict[str, Any]:
        if self._jwks is not None and self._clock() < self._expires_at:
            return self._jwks

        return await self.refresh()

    async def get_signing_key(self, token: str) -> Any:
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError as exc:
            raise InvalidTokenError("Token header is invalid") from exc

        kid = header.get("kid")
        if not isinstance(kid, str) or not kid:
            raise InvalidTokenError("Token header missing kid")

        jwks = await self.get_jwks()
        for key_data in jwks["keys"]:
            if key_data.get("kid") == kid:
                return jwt.algorithms.RSAAlgorithm.from_jwk(json.dumps(key_data))

        raise InvalidTokenError("Unable to find signing key for token")

    async def refresh(self) -> dict[str, Any]:
        try:
            discovery = await self._oidc_client.fetch_discovery_document()
            jwks_uri = discovery["jwks_uri"]
            response = await self._http_client.get(jwks_uri)
            response.raise_for_status()
            payload = response.json()
            if not isinstance(payload, dict) or not isinstance(payload.get("keys"), list):
                raise ValueError("JWKS payload is missing keys")
        except Exception as exc:
            if self._jwks is not None:
                self._logger.warning("Failed to refresh JWKS, falling back to stale cache", exc_info=exc)
                return self._jwks
            raise JwksUnavailableError("Unable to fetch JWKS") from exc

        self._jwks = payload
        self._expires_at = self._clock() + self._config.jwks_cache_ttl_seconds
        return payload

    async def get_issuer(self) -> str:
        discovery = await self._oidc_client.fetch_discovery_document()
        issuer = discovery.get("issuer")
        if not isinstance(issuer, str) or not issuer:
            raise JwksUnavailableError("Discovery document missing issuer")
        return issuer
