from __future__ import annotations

from typing import Any

from fastapi import Depends, HTTPException, Request, Response, status
from starlette.responses import Response as StarletteResponse

from blade_auth_client.cookie.policy import clear_session_cookie, read_session_token
from blade_auth_client.config import AuthConfig
from blade_auth_client.errors import InvalidTokenError, JwksUnavailableError, UserProvisionError
from blade_auth_client.users.provisioner import CasdoorClaims
from blade_auth_client.users.provisioner import LazyProvisioner
from blade_auth_client.verifier.token_verifier import TokenVerifier


def make_current_user_dep(
    config: AuthConfig,
    *,
    verifier: TokenVerifier,
    provisioner: LazyProvisioner[Any],
) -> Any:
    async def _current_user(request: Request, response: Response) -> Any | None:
        token, token_source = _extract_token(request, config)
        if token is None:
            request.state.blade_auth_token = None
            request.state.blade_auth_claims = None
            request.state.blade_auth_user = None
            return None

        try:
            claims = await verifier.verify(token)
        except InvalidTokenError as exc:
            headers = None
            if token_source == "cookie":
                clear_cookie_response = StarletteResponse()
                clear_session_cookie(clear_cookie_response, config)
                set_cookie_header = clear_cookie_response.headers.get("set-cookie")
                if set_cookie_header is not None:
                    headers = {"set-cookie": set_cookie_header}
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Unauthorized",
                headers=headers,
            ) from exc
        except JwksUnavailableError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="JWKS unavailable",
            ) from exc

        try:
            casdoor_claims = _build_casdoor_claims(claims)
            user = await provisioner.ensure_user(casdoor_claims)
        except UserProvisionError as exc:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to provision user",
            ) from exc

        request.state.blade_auth_token = token
        request.state.blade_auth_claims = casdoor_claims
        request.state.blade_auth_user = user
        return user

    return Depends(_current_user)


def make_require_auth_dep(
    config: AuthConfig,
    *,
    verifier: TokenVerifier,
    provisioner: LazyProvisioner[Any],
) -> Any:
    current_user_dep = make_current_user_dep(
        config,
        verifier=verifier,
        provisioner=provisioner,
    )

    async def _require_auth(current_user: Any = current_user_dep) -> Any:
        if current_user is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Unauthorized",
            )
        return current_user

    return Depends(_require_auth)


def _extract_token(request: Request, config: AuthConfig) -> tuple[str | None, str | None]:
    authorization = request.headers.get("authorization", "")
    scheme, _, credentials = authorization.partition(" ")
    if scheme.lower() == "bearer" and credentials:
        return credentials, "bearer"

    cookie_token = read_session_token(request, config)
    if cookie_token:
        return cookie_token, "cookie"

    return None, None


def _build_casdoor_claims(claims: dict[str, Any]) -> CasdoorClaims:
    sub = claims.get("sub")
    if not isinstance(sub, str) or not sub:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Unauthorized",
        )

    return CasdoorClaims(
        sub=sub,
        email=_optional_string(claims.get("email")),
        preferred_username=_optional_string(claims.get("preferred_username")),
        name=_optional_string(claims.get("name")),
        picture=_optional_string(claims.get("picture")),
    )


def _optional_string(value: Any) -> str | None:
    if isinstance(value, str) and value:
        return value
    return None
