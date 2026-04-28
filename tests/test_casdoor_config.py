from __future__ import annotations

import json
from pathlib import Path

from blade_auth_client import AuthConfig


def test_casdoor_template_keeps_expected_local_callbacks_and_users() -> None:
    template = json.loads(Path("casdoor/init_data.json").read_text(encoding="utf-8"))
    apps = {item["name"]: item for item in template["applications"]}
    users = {(item["owner"], item["name"]): item for item in template["users"]}

    assert apps["blade-agent"]["homepageUrl"] == "http://localhost:8020"
    assert apps["blade-agent"]["redirectUris"] == [
        "http://localhost:8020/api/auth/oauth/casdoor/callback"
    ]
    assert apps["skill-registry"]["redirectUris"] == [
        "http://localhost:8010/api/auth/oauth/casdoor/callback"
    ]
    assert users[("blade-hq", "admin")]["password"] == "blade123"
    assert users[("blade-hq", "user")]["password"] == "blade123"


def test_local_oauth_config_targets_shared_local_casdoor() -> None:
    config = AuthConfig.from_yaml("configs/oauth_config.local.yaml")

    assert config.oauth.client_id == "2e659b7324bc4fa20aeb"
    assert config.oauth.client_secret == "1ca9deb9a0e1aad6524f175e9808263f"
    assert config.oauth.internal_endpoint == "http://127.0.0.1:9000"
    assert config.oauth.public_endpoint == "http://localhost:9000"
    assert config.cookie.name == "blade_token"
