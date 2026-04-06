"""Unify all resource types into a single resources table.

Merges data_sources, knowledge_bases, tool_providers, and scenarios
into the new ``resources`` table.  Rebuilds ``tools`` and
``health_check_logs`` with ``resource_id`` FK pointing to ``resources``.

Revision ID: 260403_000002
Revises: 260403_000001
Create Date: 2026-04-03 12:00:00
"""

from __future__ import annotations

import json

from alembic import op
import sqlalchemy as sa


revision = "260403_000002"
down_revision = "260403_000001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_tables = inspector.get_table_names()

    # -----------------------------------------------------------------------
    # 1. Create the unified resources table
    # -----------------------------------------------------------------------
    op.create_table(
        "resources",
        sa.Column("id", sa.Integer(), nullable=False, autoincrement=True),
        sa.Column("type", sa.Text(), nullable=False),
        sa.Column("subtype", sa.Text(), nullable=False),
        sa.Column("driver", sa.Text(), nullable=False, server_default=""),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("tags", sa.Text(), nullable=False, server_default=""),
        sa.Column("config_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("secrets_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("status", sa.Text(), nullable=False, server_default="unknown"),
        sa.Column("status_message", sa.Text(), nullable=True),
        sa.Column("last_checked_at", sa.Text(), nullable=True),
        sa.Column("extra_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("type", "subtype", "driver", "name", name="uq_resources_type_subtype_driver_name"),
    )

    # -----------------------------------------------------------------------
    # 2. Migrate data from old tables
    # -----------------------------------------------------------------------

    # Keep a mapping: (old_table, old_id) → new resource_id
    # We need this to remap tool_providers → resources for the tools table
    provider_id_map: dict[int, int] = {}

    # 2a. data_sources → resources (type='datasource')
    if "data_sources" in existing_tables:
        rows = conn.execute(sa.text("SELECT * FROM data_sources")).fetchall()
        for row in rows:
            r = row._mapping
            conn.execute(
                sa.text(
                    "INSERT INTO resources (type, subtype, driver, name, description, tags, "
                    "config_json, secrets_json, status, status_message, last_checked_at, "
                    "extra_json, created_at, updated_at) "
                    "VALUES (:type, :subtype, :driver, :name, :desc, :tags, "
                    ":config, :secrets, :status, :status_msg, :last_checked, "
                    ":extra, :created, :updated)"
                ),
                {
                    "type": "datasource",
                    "subtype": r["subtype"],
                    "driver": r["driver"],
                    "name": r["name"],
                    "desc": r.get("description", ""),
                    "tags": r.get("tags", ""),
                    "config": r.get("config_json", "{}"),
                    "secrets": r.get("secrets_json", "{}"),
                    "status": r.get("status", "unknown"),
                    "status_msg": r.get("status_message"),
                    "last_checked": r.get("last_tested_at"),
                    "extra": "{}",
                    "created": r["created_at"],
                    "updated": r["updated_at"],
                },
            )

    # 2b. knowledge_bases → resources (type='knowledgebase')
    if "knowledge_bases" in existing_tables:
        rows = conn.execute(sa.text("SELECT * FROM knowledge_bases")).fetchall()
        for row in rows:
            r = row._mapping
            conn.execute(
                sa.text(
                    "INSERT INTO resources (type, subtype, driver, name, description, tags, "
                    "config_json, secrets_json, status, extra_json, created_at, updated_at) "
                    "VALUES (:type, :subtype, :driver, :name, :desc, :tags, "
                    ":config, :secrets, 'unknown', :extra, :created, :updated)"
                ),
                {
                    "type": "knowledgebase",
                    "subtype": r["subtype"],
                    "driver": r.get("driver") or "",
                    "name": r["name"],
                    "desc": r.get("description", ""),
                    "tags": r.get("tags", ""),
                    "config": r.get("config_json", "{}"),
                    "secrets": r.get("secrets_json", "{}"),
                    "extra": "{}",
                    "created": r["created_at"],
                    "updated": r["updated_at"],
                },
            )

    # 2c. tool_providers → resources (type='tool')
    if "tool_providers" in existing_tables:
        rows = conn.execute(sa.text("SELECT * FROM tool_providers")).fetchall()
        for row in rows:
            r = row._mapping
            old_id = r["id"]
            extra = {
                "normalized_url": r.get("normalized_url", ""),
            }
            if r.get("openapi_spec_cache"):
                extra["openapi_spec_cache"] = r["openapi_spec_cache"]
            # Put the URL into config for the new handler
            old_config = json.loads(r.get("config_json", "{}") or "{}")
            old_config["url"] = r.get("normalized_url", "")

            conn.execute(
                sa.text(
                    "INSERT INTO resources (type, subtype, driver, name, description, tags, "
                    "config_json, secrets_json, status, status_message, last_checked_at, "
                    "extra_json, created_at, updated_at) "
                    "VALUES (:type, :subtype, :driver, :name, :desc, :tags, "
                    ":config, :secrets, :status, :status_msg, :last_checked, "
                    ":extra, :created, :updated)"
                ),
                {
                    "type": "tool",
                    "subtype": r["provider_type"],
                    "driver": "",
                    "name": r["name"],
                    "desc": r.get("description", ""),
                    "tags": r.get("tags", ""),
                    "config": json.dumps(old_config),
                    "secrets": r.get("secrets_json", "{}"),
                    "status": r.get("health_status", "unknown"),
                    "status_msg": r.get("health_message"),
                    "last_checked": r.get("last_checked_at"),
                    "extra": json.dumps(extra),
                    "created": r["created_at"],
                    "updated": r["updated_at"],
                },
            )
            # Get the newly inserted resource ID
            new_id = conn.execute(sa.text("SELECT last_insert_rowid()")).scalar()
            provider_id_map[old_id] = new_id

    # 2d. scenarios → resources (type='scenario')
    if "scenarios" in existing_tables:
        rows = conn.execute(sa.text("SELECT * FROM scenarios")).fetchall()
        for row in rows:
            r = row._mapping
            extra = {
                "examples": json.loads(r.get("examples_json", "[]") or "[]"),
                "skills": json.loads(r.get("skills_json", "[]") or "[]"),
            }
            if r.get("image"):
                extra["image"] = r["image"]

            conn.execute(
                sa.text(
                    "INSERT INTO resources (type, subtype, driver, name, description, tags, "
                    "config_json, secrets_json, status, extra_json, created_at, updated_at) "
                    "VALUES (:type, :subtype, :driver, :name, :desc, '', "
                    "'{}', '{}', 'unknown', :extra, :created, :updated)"
                ),
                {
                    "type": "scenario",
                    "subtype": "scenario",
                    "driver": "",
                    "name": r["name"],
                    "desc": r.get("description", ""),
                    "extra": json.dumps(extra),
                    "created": r["created_at"],
                    "updated": r["updated_at"],
                },
            )

    # -----------------------------------------------------------------------
    # 3. Rebuild tools table with resource_id FK
    # -----------------------------------------------------------------------
    if "tools" in existing_tables:
        # Read existing tools
        old_tools = conn.execute(sa.text("SELECT * FROM tools")).fetchall()
        op.drop_table("tools")

        op.create_table(
            "discovered_tools",
            sa.Column("id", sa.Integer(), nullable=False, autoincrement=True),
            sa.Column("resource_id", sa.Integer(), sa.ForeignKey("resources.id", ondelete="CASCADE"), nullable=False, index=True),
            sa.Column("tool_key", sa.Text(), nullable=False),
            sa.Column("name", sa.Text(), nullable=False),
            sa.Column("description", sa.Text(), nullable=False, server_default=""),
            sa.Column("input_schema_json", sa.Text(), nullable=False, server_default="{}"),
            sa.Column("extra_json", sa.Text(), nullable=False, server_default="{}"),
            sa.Column("created_at", sa.Text(), nullable=False),
            sa.Column("updated_at", sa.Text(), nullable=False),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("resource_id", "tool_key", name="uq_discovered_tools_resource_id_tool_key"),
        )

        # Remap and insert
        for row in old_tools:
            r = row._mapping
            old_provider_id = r["provider_id"]
            new_resource_id = provider_id_map.get(old_provider_id)
            if new_resource_id is None:
                continue  # Skip orphaned tools
            conn.execute(
                sa.text(
                    "INSERT INTO discovered_tools (resource_id, tool_key, name, description, "
                    "input_schema_json, extra_json, created_at, updated_at) "
                    "VALUES (:rid, :key, :name, :desc, :schema, :extra, :created, :updated)"
                ),
                {
                    "rid": new_resource_id,
                    "key": r["tool_key"],
                    "name": r["name"],
                    "desc": r.get("description", ""),
                    "schema": r.get("input_schema_json", "{}"),
                    "extra": r.get("extra_json", "{}"),
                    "created": r["created_at"],
                    "updated": r["updated_at"],
                },
            )

    # -----------------------------------------------------------------------
    # 4. Rebuild health_check_logs with resource_id FK
    # -----------------------------------------------------------------------
    if "health_check_logs" in existing_tables:
        old_logs = conn.execute(sa.text("SELECT * FROM health_check_logs")).fetchall()
        op.drop_table("health_check_logs")

        op.create_table(
            "resource_health_logs",
            sa.Column("id", sa.Integer(), nullable=False, autoincrement=True),
            sa.Column("resource_id", sa.Integer(), sa.ForeignKey("resources.id", ondelete="CASCADE"), nullable=False, index=True),
            sa.Column("status", sa.Text(), nullable=False),
            sa.Column("message", sa.Text(), nullable=True),
            sa.Column("latency_ms", sa.Integer(), nullable=True),
            sa.Column("checked_at", sa.Text(), nullable=False),
            sa.PrimaryKeyConstraint("id"),
        )

        for row in old_logs:
            r = row._mapping
            old_provider_id = r["provider_id"]
            new_resource_id = provider_id_map.get(old_provider_id)
            if new_resource_id is None:
                continue
            conn.execute(
                sa.text(
                    "INSERT INTO resource_health_logs (resource_id, status, message, latency_ms, checked_at) "
                    "VALUES (:rid, :status, :msg, :latency, :checked)"
                ),
                {
                    "rid": new_resource_id,
                    "status": r["status"],
                    "msg": r.get("message"),
                    "latency": r.get("latency_ms"),
                    "checked": r["checked_at"],
                },
            )

    # -----------------------------------------------------------------------
    # 5. Drop old tables
    # -----------------------------------------------------------------------
    for table in ("data_sources", "knowledge_bases", "tool_providers", "scenarios"):
        if table in existing_tables:
            op.drop_table(table)


def downgrade() -> None:
    # Downgrade is complex and data-lossy; raise to prevent accidental use.
    raise NotImplementedError(
        "Downgrade from unified resources table is not supported. "
        "Restore from backup instead."
    )
