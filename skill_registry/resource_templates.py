from __future__ import annotations

from typing import Any

TEMPLATES: dict[tuple[str, str], dict[str, Any]] = {
    ("db", "mysql"): {
        "host": "",
        "port": 3306,
        "user": "",
        "password": "",
        "database": "",
        "charset": "utf8mb4",
        "tables": [],
        "ssl": False,
        "connection_pool_size": 5,
        "query_timeout": 30,
    },
    ("db", "postgresql"): {
        "host": "",
        "port": 5432,
        "user": "",
        "password": "",
        "database": "",
        "schema": "public",
        "tables": [],
        "ssl_mode": "require",
        "connection_pool_size": 5,
        "query_timeout": 30,
    },
    ("db", "mongodb"): {
        "uri": "mongodb://localhost:27017",
        "database": "",
    },
    ("email", "imap"): {
        "host": "",
        "port": 993,
        "user": "",
        "password": "",
        "ssl": True,
        "folders": ["INBOX"],
        "search_criteria": {
            "from": "",
            "subject_contains": "",
            "since_days": 7,
            "has_attachment": False,
        },
        "max_fetch_count": 50,
    },
    ("email", "pop3"): {
        "host": "",
        "port": 995,
        "user": "",
        "password": "",
        "ssl": True,
        "max_fetch_count": 50,
        "delete_after_fetch": False,
    },
    ("file", "s3"): {
        "endpoint": "",
        "region": "",
        "access_key_id": "",
        "secret_access_key": "",
        "bucket": "",
        "prefix": "",
        "file_types": ["csv", "parquet", "json"],
        "ssl_verify": True,
    },
    ("file", "local"): {
        "base_path": "",
        "file_patterns": ["*.csv", "*.xlsx"],
        "recursive": True,
        "encoding": "utf-8",
    },
    ("file", "hdfs"): {
        "namenode_url": "",
        "user": "hdfs",
        "root_path": "/data/",
        "kerberos": {
            "enabled": False,
            "principal": "",
            "keytab_path": "",
        },
    },
}

VALID_DRIVERS: dict[str, list[str]] = {
    "db": ["mysql", "postgresql", "redis", "mongodb", "doris", "clickhouse", "hive", "elasticsearch"],
    "email": ["imap", "pop3"],
    "file": ["s3", "ftp", "hdfs", "local"],
    "mq": ["kafka", "rabbitmq", "rocketmq"],
}

# Secret field keys that should be extracted from config into secrets_json
SECRET_KEYS = {"password", "secret_access_key", "api_key", "apikey", "app_api_key"}


def get_template(subtype: str, driver: str) -> dict[str, Any] | None:
    return TEMPLATES.get((subtype, driver))
