from __future__ import annotations

from starlette.middleware.cors import CORSMiddleware

from skill_registry.config import settings
from skill_registry.main import app


def test_main_app_cors_allows_configured_origins_with_credentials() -> None:
    cors = next((m for m in app.user_middleware if m.cls is CORSMiddleware), None)

    assert cors is not None
    assert cors.kwargs["allow_origins"] == settings.cors_origins
    assert cors.kwargs["allow_origins"] != ["*"]
    assert cors.kwargs["allow_credentials"] is True
