from __future__ import annotations

from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class AuthConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="", extra="ignore")

    casdoor_endpoint: str = Field(...)
    casdoor_client_id: str = Field(...)
    casdoor_client_secret: str = Field(...)
    casdoor_organization: str = Field(...)
    casdoor_application: str = Field(...)
    cookie_name: str = Field(default="blade_token")
    cookie_secure: bool = Field(default=False)
    cookie_same_site: Literal["lax", "strict", "none"] = Field(default="lax")
    jwks_cache_ttl_seconds: int = Field(default=300)
    allowed_redirect_origins: list[str] = Field(default_factory=list)
    callback_base_url: str = Field(...)
