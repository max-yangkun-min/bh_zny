"""Pytest bootstrap — must run before `skill_registry` is imported."""

from __future__ import annotations

import os

os.environ.setdefault("SKILL_REGISTRY_AUTH_CASDOOR_ENDPOINT", "")
os.environ.setdefault("SKILL_REGISTRY_AUTH_CASDOOR_CLIENT_ID", "")
os.environ.setdefault("SKILL_REGISTRY_AUTH_CASDOOR_CLIENT_SECRET", "")
os.environ.setdefault("SKILL_REGISTRY_AUTH_CALLBACK_BASE_URL", "")
