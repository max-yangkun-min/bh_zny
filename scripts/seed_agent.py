"""Seed script: insert a demo Dify agent resource.

Usage:
    python -m scripts.seed_agent
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

# Ensure project root is on sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from skill_registry import database  # noqa: E402
from skill_registry.resource_models import Resource  # noqa: E402
from sqlmodel import select  # noqa: E402
import os  # noqa: E402
from datetime import datetime, timezone  # noqa: E402


async def seed() -> None:
    database.configure_database()
    await database.init_db()

    async with database.async_session_factory() as session:
        existing = (
            await session.exec(
                select(Resource).where(
                    Resource.type == "agent",
                    Resource.subtype == "dify",
                    Resource.name == "简历筛选助手",
                )
            )
        ).first()

        if existing:
            print(f"Demo agent already exists (id={existing.id}), skipping.")
            return

        now = datetime.now(timezone.utc).isoformat()
        resource = Resource(
            type="agent",
            subtype="dify",
            driver="",
            name="简历筛选助手",
            description="Dify 简历筛选智能体应用，支持自动检索知识库并回答招聘相关问题",
            tags="dify,agent,demo",
            config_json=json.dumps({
                "baseurl": "http://192.168.130.19",
                "app_name": "简历筛选助手",
            }),
            secrets_json=json.dumps({
                "app_api_key": os.environ.get("DIFY_APP_API_KEY", "app-REPLACE-ME"),
            }),
            extra_json="{}",
            created_at=now,
            updated_at=now,
        )
        session.add(resource)
        await session.commit()
        await session.refresh(resource)
        print(f"Created demo agent resource (id={resource.id})")


if __name__ == "__main__":
    asyncio.run(seed())
