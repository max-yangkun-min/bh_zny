from __future__ import annotations

from starlette.middleware.cors import CORSMiddleware

from blade_hub.config import settings
from blade_hub.main import app


def test_main_app_cors_allows_configured_origins_with_credentials() -> None:
    cors = next((m for m in app.user_middleware if m.cls is CORSMiddleware), None)

    assert cors is not None
    assert cors.kwargs["allow_origins"] == [
        origin for origin in settings.cors_origins if origin.strip() != "*"
    ]
    assert cors.kwargs["allow_credentials"] is True
