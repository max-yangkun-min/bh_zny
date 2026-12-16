import asyncio
import logging
from types import SimpleNamespace

import pytest

from blade_hub.main import add_security_headers


@pytest.mark.parametrize("path,logged", [("/api/kb", True), ("/api/skills/", True),
                                        ("/api/me/skills", True), ("/api/other", False)])
def test_catalog_log_only_includes_list_routes(path, logged, caplog):
    async def fail(request):
        raise TimeoutError("private diagnostic")

    request = SimpleNamespace(url=SimpleNamespace(path=path), method="GET")
    with caplog.at_level(logging.INFO, logger="blade_hub.main"), pytest.raises(TimeoutError):
        asyncio.run(add_security_headers(request, fail))
    assert ("hub_catalog" in caplog.text) == logged
    if logged:
        assert "status=500" in caplog.text and "duration_ms=" in caplog.text
    assert "private diagnostic" not in caplog.text
