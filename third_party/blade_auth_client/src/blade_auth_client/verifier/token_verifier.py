from __future__ import annotations

from typing import Any

import jwt
from jwt.exceptions import (
    ExpiredSignatureError,
    InvalidAlgorithmError,
    InvalidIssuerError,
    InvalidTokenError as JwtInvalidTokenError,
    MissingRequiredClaimError,
    PyJWTError,
)

from blade_auth_client.config import AuthConfig
from blade_auth_client.errors import ExpiredTokenError, InvalidTokenError
from blade_auth_client.verifier.jwks_cache import JwksCache


class TokenVerifier:
    def __init__(self, config: AuthConfig, jwks_cache: JwksCache | None = None) -> None:
        self._config = config
        self._jwks_cache = jwks_cache or JwksCache(config)

    async def verify(self, token: str) -> dict[str, Any]:
        try:
            signing_key = await self._jwks_cache.get_signing_key(token)
            issuer = await self._jwks_cache.get_issuer()
            return jwt.decode(
                token,
                key=signing_key,
                algorithms=["RS256"],
                issuer=issuer,
                options={"require": ["exp", "iss"], "verify_aud": False},
            )
        except ExpiredSignatureError as exc:
            raise ExpiredTokenError("Token has expired") from exc
        except (InvalidIssuerError, MissingRequiredClaimError) as exc:
            raise InvalidTokenError("Token issuer or claims are invalid") from exc
        except (InvalidAlgorithmError, JwtInvalidTokenError, PyJWTError) as exc:
            raise InvalidTokenError("Token is invalid") from exc


async def verify_token(token: str, *, verifier: TokenVerifier) -> dict[str, Any]:
    return await verifier.verify(token)
