"""Pytest bootstrap — must run before `skill_registry` is imported."""

from __future__ import annotations

import os

os.environ.setdefault("SKILL_REGISTRY_AUTH_CASDOOR_ENDPOINT", "")
os.environ.setdefault("SKILL_REGISTRY_AUTH_CASDOOR_CLIENT_ID", "")
os.environ.setdefault("SKILL_REGISTRY_AUTH_CASDOOR_CLIENT_SECRET", "")
os.environ.setdefault("SKILL_REGISTRY_AUTH_INTERNAL_CASDOOR_ENDPOINT", "http://127.0.0.1:19000")
os.environ.setdefault("SKILL_REGISTRY_AUTH_PUBLIC_CASDOOR_PORT", "19000")
