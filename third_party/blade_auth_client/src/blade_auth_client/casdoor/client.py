from __future__ import annotations

from typing import Any, Sequence
from urllib.parse import urlencode

import httpx

from blade_auth_client.config import AuthConfig
from blade_auth_client.errors import CasdoorError

DISCOVERY_PATH = "/.well-known/openid-configuration"


class OidcClient:
    def __init__(
        self,
        config: AuthConfig,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._config = config
        self._http_client = http_client or httpx.AsyncClient(timeout=10.0)
        self._discovery_document: dict[str, Any] | None = None

    async def fetch_discovery_document(self) -> dict[str, Any]:
        if self._discovery_document is None:
            endpoint = self._config.casdoor_endpoint.rstrip("/")
            try:
                response = await self._http_client.get(f"{endpoint}{DISCOVERY_PATH}")
                response.raise_for_status()
                self._discovery_document = response.json()
            except (httpx.HTTPError, ValueError) as exc:
                raise CasdoorError("Failed to fetch OIDC discovery document") from exc

        return self._discovery_document

    async def build_authorize_url(
        self,
        state: str,
        redirect_uri: str,
        scopes: Sequence[str] | str = ("openid", "profile", "email"),
    ) -> str:
        discovery = await self.fetch_discovery_document()
        scope = " ".join(scopes) if not isinstance(scopes, str) else scopes
        params = {
            "client_id": self._config.casdoor_client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": scope,
            "state": state,
        }

        return f"{discovery['authorization_endpoint']}?{urlencode(params)}"

    async def exchange_code(
        self,
        code: str,
        redirect_uri: str,
    ) -> str:
        discovery = await self.fetch_discovery_document()
        response = await self._http_client.post(
            discovery["token_endpoint"],
            data={
                "grant_type": "authorization_code",
                "client_id": self._config.casdoor_client_id,
                "client_secret": self._config.casdoor_client_secret,
                "code": code,
                "redirect_uri": redirect_uri,
            },
        )
        payload = self._parse_casdoor_response(response)
        access_token = payload.get("access_token")
        if not isinstance(access_token, str) or not access_token:
            raise CasdoorError("Casdoor token response missing access_token")
        return access_token

    async def userinfo(self, access_token: str) -> dict[str, Any]:
        discovery = await self.fetch_discovery_document()
        response = await self._http_client.get(
            discovery["userinfo_endpoint"],
            headers={"Authorization": f"Bearer {access_token}"},
        )
        return self._parse_casdoor_response(response)

    async def fetch_userinfo(self, access_token: str) -> dict[str, Any]:
        return await self.userinfo(access_token)

    def _parse_casdoor_response(self, response: httpx.Response) -> dict[str, Any]:
        try:
            payload = response.json()
        except ValueError as exc:
            raise CasdoorError("Casdoor returned a non-JSON response") from exc

        try:
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise CasdoorError(self._extract_error_message(payload)) from exc

        if not isinstance(payload, dict):
            raise CasdoorError("Casdoor returned an unexpected response payload")

        status = payload.get("status")
        error = payload.get("error")
        if status == "error" or error:
            raise CasdoorError(self._extract_error_message(payload))

        data = payload.get("data")
        if isinstance(data, dict):
            merged = dict(data)
            for key, value in payload.items():
                if key != "data" and key not in merged:
                    merged[key] = value
            return merged

        return payload

    @staticmethod
    def _extract_error_message(payload: dict[str, Any]) -> str:
        for key in ("error_description", "msg", "message", "error"):
            value = payload.get(key)
            if isinstance(value, str) and value:
                return value
        return "Casdoor returned an error response"
