import type { TemplateInfo } from "../api/resourceTypes";

export const RESOURCE_TEMPLATES: Record<string, TemplateInfo> = {
  "datasource:db:mysql": {
    "type": "datasource",
    "subtype": "db",
    "driver": "mysql",
    "display_name": "MySQL",
    "description": "MySQL 5.7+ database",
    "fields": [
      {
        "key": "host",
        "label": "Host",
        "field_type": "text",
        "placeholder": "192.168.1.100",
        "required": true,
        "default": null,
        "options": null,
        "secret": false
      },
      {
        "key": "port",
        "label": "Port",
        "field_type": "number",
        "placeholder": "3306",
        "required": true,
        "default": 3306,
        "options": null,
        "secret": false
      },
      {
        "key": "user",
        "label": "User",
        "field_type": "text",
        "placeholder": "readonly",
        "required": true,
        "default": null,
        "options": null,
        "secret": false
      },
      {
        "key": "password",
        "label": "Password",
        "field_type": "password",
        "placeholder": "",
        "required": true,
        "default": null,
        "options": null,
        "secret": true
      },
      {
        "key": "database",
        "label": "Database",
        "field_type": "text",
        "placeholder": "orders_db",
        "required": true,
        "default": null,
        "options": null,
        "secret": false
      },
      {
        "key": "charset",
        "label": "Charset",
        "field_type": "text",
        "placeholder": "",
        "required": false,
        "default": "utf8mb4",
        "options": null,
        "secret": false
      }
    ],
    "defaults": {
      "port": 3306,
      "charset": "utf8mb4"
    }
  },
  "datasource:db:postgresql": {
    "type": "datasource",
    "subtype": "db",
    "driver": "postgresql",
    "display_name": "PostgreSQL",
    "description": "PostgreSQL 10+ database",
    "fields": [
      {
        "key": "host",
        "label": "Host",
        "field_type": "text",
        "placeholder": "pg-master.internal",
        "required": true,
        "default": null,
        "options": null,
        "secret": false
      },
      {
        "key": "port",
        "label": "Port",
        "field_type": "number",
        "placeholder": "5432",
        "required": true,
        "default": 5432,
        "options": null,
        "secret": false
      },
      {
        "key": "user",
        "label": "User",
        "field_type": "text",
        "placeholder": "analyst",
        "required": true,
        "default": null,
        "options": null,
        "secret": false
      },
      {
        "key": "password",
        "label": "Password",
        "field_type": "password",
        "placeholder": "",
        "required": true,
        "default": null,
        "options": null,
        "secret": true
      },
      {
        "key": "database",
        "label": "Database",
        "field_type": "text",
        "placeholder": "analytics",
        "required": true,
        "default": null,
        "options": null,
        "secret": false
      },
      {
        "key": "schema",
        "label": "Schema",
        "field_type": "text",
        "placeholder": "",
        "required": false,
        "default": "public",
        "options": null,
        "secret": false
      },
      {
        "key": "ssl_mode",
        "label": "SSL Mode",
        "field_type": "select",
        "placeholder": "",
        "required": false,
        "default": "require",
        "options": [
          "disable",
          "require",
          "verify-ca",
          "verify-full"
        ],
        "secret": false
      },
      {
        "key": "connection_pool_size",
        "label": "Connection Pool Size",
        "field_type": "number",
        "placeholder": "",
        "required": false,
        "default": 5,
        "options": null,
        "secret": false
      },
      {
        "key": "query_timeout",
        "label": "Query Timeout (s)",
        "field_type": "number",
        "placeholder": "",
        "required": false,
        "default": 30,
        "options": null,
        "secret": false
      }
    ],
    "defaults": {
      "port": 5432,
      "schema": "public",
      "ssl_mode": "require",
      "connection_pool_size": 5,
      "query_timeout": 30
    }
  },
  "datasource:file:s3": {
    "type": "datasource",
    "subtype": "file",
    "driver": "s3",
    "display_name": "S3",
    "description": "AWS S3 / S3-compatible object storage",
    "fields": [
      {
        "key": "endpoint",
        "label": "Endpoint",
        "field_type": "text",
        "placeholder": "https://s3.amazonaws.com",
        "required": false,
        "default": null,
        "options": null,
        "secret": false
      },
      {
        "key": "region",
        "label": "Region",
        "field_type": "text",
        "placeholder": "us-east-1",
        "required": true,
        "default": null,
        "options": null,
        "secret": false
      },
      {
        "key": "access_key_id",
        "label": "Access Key ID",
        "field_type": "text",
        "placeholder": "",
        "required": true,
        "default": null,
        "options": null,
        "secret": false
      },
      {
        "key": "secret_access_key",
        "label": "Secret Access Key",
        "field_type": "password",
        "placeholder": "",
        "required": true,
        "default": null,
        "options": null,
        "secret": true
      },
      {
        "key": "bucket",
        "label": "Bucket",
        "field_type": "text",
        "placeholder": "data-lake",
        "required": true,
        "default": null,
        "options": null,
        "secret": false
      },
      {
        "key": "prefix",
        "label": "Prefix",
        "field_type": "text",
        "placeholder": "raw/2026/",
        "required": false,
        "default": null,
        "options": null,
        "secret": false
      },
      {
        "key": "ssl_verify",
        "label": "SSL Verify",
        "field_type": "boolean",
        "placeholder": "",
        "required": false,
        "default": true,
        "options": null,
        "secret": false
      }
    ],
    "defaults": {
      "ssl_verify": true
    }
  },
  "datasource:db:redis": {
    "type": "datasource",
    "subtype": "db",
    "driver": "redis",
    "display_name": "Redis",
    "description": "Redis in-memory store",
    "fields": [
      {
        "key": "host",
        "label": "Host",
        "field_type": "text",
        "placeholder": "127.0.0.1",
        "required": true,
        "default": null,
        "options": null,
        "secret": false
      },
      {
        "key": "port",
        "label": "Port",
        "field_type": "number",
        "placeholder": "6379",
        "required": true,
        "default": 6379,
        "options": null,
        "secret": false
      },
      {
        "key": "password",
        "label": "Password",
        "field_type": "password",
        "placeholder": "",
        "required": false,
        "default": null,
        "options": null,
        "secret": true
      },
      {
        "key": "db",
        "label": "DB",
        "field_type": "number",
        "placeholder": "",
        "required": false,
        "default": 0,
        "options": null,
        "secret": false
      }
    ],
    "defaults": {
      "port": 6379,
      "db": 0
    }
  },
  "datasource:db:mongodb": {
    "type": "datasource",
    "subtype": "db",
    "driver": "mongodb",
    "display_name": "MongoDB",
    "description": "MongoDB NoSQL database",
    "fields": [
      {
        "key": "uri",
        "label": "URI",
        "field_type": "text",
        "placeholder": "mongodb://host:27017",
        "required": true,
        "default": "mongodb://localhost:27017",
        "options": null,
        "secret": false
      },
      {
        "key": "database",
        "label": "Database",
        "field_type": "text",
        "placeholder": "mydb",
        "required": true,
        "default": null,
        "options": null,
        "secret": false
      }
    ],
    "defaults": {
      "uri": "mongodb://localhost:27017"
    }
  },
  "datasource:db:clickhouse": {
    "type": "datasource",
    "subtype": "db",
    "driver": "clickhouse",
    "display_name": "ClickHouse",
    "description": "ClickHouse column-store database",
    "fields": [
      {
        "key": "host",
        "label": "Host",
        "field_type": "text",
        "placeholder": "127.0.0.1",
        "required": true,
        "default": null,
        "options": null,
        "secret": false
      },
      {
        "key": "port",
        "label": "Port",
        "field_type": "number",
        "placeholder": "9000",
        "required": true,
        "default": 9000,
        "options": null,
        "secret": false
      },
      {
        "key": "user",
        "label": "User",
        "field_type": "text",
        "placeholder": "",
        "required": false,
        "default": "default",
        "options": null,
        "secret": false
      },
      {
        "key": "password",
        "label": "Password",
        "field_type": "password",
        "placeholder": "",
        "required": false,
        "default": null,
        "options": null,
        "secret": true
      },
      {
        "key": "secure",
        "label": "Secure",
        "field_type": "boolean",
        "placeholder": "",
        "required": false,
        "default": false,
        "options": null,
        "secret": false
      }
    ],
    "defaults": {
      "port": 9000,
      "user": "default",
      "secure": false
    }
  },
  "datasource:db:doris": {
    "type": "datasource",
    "subtype": "db",
    "driver": "doris",
    "display_name": "Doris",
    "description": "Apache Doris OLAP database",
    "fields": [
      {
        "key": "host",
        "label": "Host",
        "field_type": "text",
        "placeholder": "127.0.0.1",
        "required": true,
        "default": null,
        "options": null,
        "secret": false
      },
      {
        "key": "port",
        "label": "Port",
        "field_type": "number",
        "placeholder": "9030",
        "required": true,
        "default": 9030,
        "options": null,
        "secret": false
      },
      {
        "key": "user",
        "label": "User",
        "field_type": "text",
        "placeholder": "root",
        "required": true,
        "default": null,
        "options": null,
        "secret": false
      },
      {
        "key": "password",
        "label": "Password",
        "field_type": "password",
        "placeholder": "",
        "required": false,
        "default": null,
        "options": null,
        "secret": true
      },
      {
        "key": "database",
        "label": "Database",
        "field_type": "text",
        "placeholder": "mydb",
        "required": false,
        "default": null,
        "options": null,
        "secret": false
      }
    ],
    "defaults": {
      "port": 9030
    }
  },
  "datasource:db:hive": {
    "type": "datasource",
    "subtype": "db",
    "driver": "hive",
    "display_name": "Hive",
    "description": "Apache Hive data warehouse",
    "fields": [
      {
        "key": "host",
        "label": "Host",
        "field_type": "text",
        "placeholder": "hiveserver2.example.com",
        "required": true,
        "default": null,
        "options": null,
        "secret": false
      },
      {
        "key": "port",
        "label": "Port",
        "field_type": "number",
        "placeholder": "10000",
        "required": true,
        "default": 10000,
        "options": null,
        "secret": false
      },
      {
        "key": "user",
        "label": "User",
        "field_type": "text",
        "placeholder": "hive",
        "required": false,
        "default": null,
        "options": null,
        "secret": false
      },
      {
        "key": "password",
        "label": "Password",
        "field_type": "password",
        "placeholder": "",
        "required": false,
        "default": null,
        "options": null,
        "secret": true
      },
      {
        "key": "auth_mechanism",
        "label": "Auth Mechanism",
        "field_type": "select",
        "placeholder": "",
        "required": false,
        "default": "CUSTOM",
        "options": [
          "CUSTOM",
          "NOSASL",
          "KERBEROS"
        ],
        "secret": false
      }
    ],
    "defaults": {
      "port": 10000,
      "auth_mechanism": "CUSTOM"
    }
  },
  "datasource:db:elasticsearch": {
    "type": "datasource",
    "subtype": "db",
    "driver": "elasticsearch",
    "display_name": "Elasticsearch",
    "description": "Elasticsearch search engine",
    "fields": [
      {
        "key": "hosts",
        "label": "Hosts",
        "field_type": "text",
        "placeholder": "http://localhost:9200",
        "required": true,
        "default": null,
        "options": null,
        "secret": false
      },
      {
        "key": "user",
        "label": "User",
        "field_type": "text",
        "placeholder": "",
        "required": false,
        "default": null,
        "options": null,
        "secret": false
      },
      {
        "key": "password",
        "label": "Password",
        "field_type": "password",
        "placeholder": "",
        "required": false,
        "default": null,
        "options": null,
        "secret": true
      },
      {
        "key": "api_key",
        "label": "API Key",
        "field_type": "password",
        "placeholder": "",
        "required": false,
        "default": null,
        "options": null,
        "secret": true
      },
      {
        "key": "ssl_verify",
        "label": "SSL Verify",
        "field_type": "boolean",
        "placeholder": "",
        "required": false,
        "default": true,
        "options": null,
        "secret": false
      }
    ],
    "defaults": {
      "ssl_verify": true
    }
  },
  "datasource:file:ftp": {
    "type": "datasource",
    "subtype": "file",
    "driver": "ftp",
    "display_name": "FTP/SFTP",
    "description": "FTP or SFTP file transfer",
    "fields": [
      {
        "key": "host",
        "label": "Host",
        "field_type": "text",
        "placeholder": "ftp.example.com",
        "required": true,
        "default": null,
        "options": null,
        "secret": false
      },
      {
        "key": "port",
        "label": "Port",
        "field_type": "number",
        "placeholder": "21",
        "required": true,
        "default": 21,
        "options": null,
        "secret": false
      },
      {
        "key": "user",
        "label": "User",
        "field_type": "text",
        "placeholder": "",
        "required": true,
        "default": null,
        "options": null,
        "secret": false
      },
      {
        "key": "password",
        "label": "Password",
        "field_type": "password",
        "placeholder": "",
        "required": false,
        "default": null,
        "options": null,
        "secret": true
      },
      {
        "key": "protocol",
        "label": "Protocol",
        "field_type": "select",
        "placeholder": "",
        "required": false,
        "default": "ftp",
        "options": [
          "ftp",
          "sftp"
        ],
        "secret": false
      },
      {
        "key": "remote_dir",
        "label": "Remote Dir",
        "field_type": "text",
        "placeholder": "/",
        "required": false,
        "default": "/",
        "options": null,
        "secret": false
      }
    ],
    "defaults": {
      "port": 21,
      "protocol": "ftp",
      "remote_dir": "/"
    }
  },
  "datasource:file:hdfs": {
    "type": "datasource",
    "subtype": "file",
    "driver": "hdfs",
    "display_name": "HDFS",
    "description": "Hadoop Distributed File System",
    "fields": [
      {
        "key": "namenode_url",
        "label": "NameNode URL",
        "field_type": "text",
        "placeholder": "http://namenode:9870",
        "required": true,
        "default": null,
        "options": null,
        "secret": false
      },
      {
        "key": "user",
        "label": "User",
        "field_type": "text",
        "placeholder": "",
        "required": false,
        "default": "hdfs",
        "options": null,
        "secret": false
      },
      {
        "key": "root_path",
        "label": "Root Path",
        "field_type": "text",
        "placeholder": "/data/",
        "required": false,
        "default": "/data/",
        "options": null,
        "secret": false
      }
    ],
    "defaults": {
      "user": "hdfs",
      "root_path": "/data/"
    }
  },
  "datasource:file:local": {
    "type": "datasource",
    "subtype": "file",
    "driver": "local",
    "display_name": "本地目录",
    "description": "Local filesystem directory",
    "fields": [
      {
        "key": "base_path",
        "label": "Base Path",
        "field_type": "text",
        "placeholder": "/mnt/shared/reports/",
        "required": true,
        "default": null,
        "options": null,
        "secret": false
      },
      {
        "key": "file_patterns",
        "label": "File Patterns",
        "field_type": "text",
        "placeholder": "",
        "required": false,
        "default": "*.csv, *.xlsx",
        "options": null,
        "secret": false
      },
      {
        "key": "recursive",
        "label": "Recursive",
        "field_type": "boolean",
        "placeholder": "",
        "required": false,
        "default": true,
        "options": null,
        "secret": false
      },
      {
        "key": "encoding",
        "label": "Encoding",
        "field_type": "text",
        "placeholder": "",
        "required": false,
        "default": "utf-8",
        "options": null,
        "secret": false
      }
    ],
    "defaults": {
      "file_patterns": "*.csv, *.xlsx",
      "recursive": true,
      "encoding": "utf-8"
    }
  },
  "datasource:email:imap": {
    "type": "datasource",
    "subtype": "email",
    "driver": "imap",
    "display_name": "IMAP",
    "description": "IMAP email protocol",
    "fields": [
      {
        "key": "host",
        "label": "Host",
        "field_type": "text",
        "placeholder": "imap.gmail.com",
        "required": true,
        "default": null,
        "options": null,
        "secret": false
      },
      {
        "key": "port",
        "label": "Port",
        "field_type": "number",
        "placeholder": "993",
        "required": true,
        "default": 993,
        "options": null,
        "secret": false
      },
      {
        "key": "user",
        "label": "User",
        "field_type": "text",
        "placeholder": "user@example.com",
        "required": true,
        "default": null,
        "options": null,
        "secret": false
      },
      {
        "key": "password",
        "label": "Password",
        "field_type": "password",
        "placeholder": "",
        "required": true,
        "default": null,
        "options": null,
        "secret": true
      },
      {
        "key": "ssl",
        "label": "SSL",
        "field_type": "boolean",
        "placeholder": "",
        "required": false,
        "default": true,
        "options": null,
        "secret": false
      },
      {
        "key": "folders",
        "label": "Folders",
        "field_type": "text",
        "placeholder": "",
        "required": false,
        "default": "INBOX",
        "options": null,
        "secret": false
      },
      {
        "key": "max_fetch_count",
        "label": "Max Fetch Count",
        "field_type": "number",
        "placeholder": "",
        "required": false,
        "default": 50,
        "options": null,
        "secret": false
      }
    ],
    "defaults": {
      "port": 993,
      "ssl": true,
      "folders": "INBOX",
      "max_fetch_count": 50
    }
  },
  "datasource:email:pop3": {
    "type": "datasource",
    "subtype": "email",
    "driver": "pop3",
    "display_name": "POP3",
    "description": "POP3 email protocol",
    "fields": [
      {
        "key": "host",
        "label": "Host",
        "field_type": "text",
        "placeholder": "pop.example.com",
        "required": true,
        "default": null,
        "options": null,
        "secret": false
      },
      {
        "key": "port",
        "label": "Port",
        "field_type": "number",
        "placeholder": "995",
        "required": true,
        "default": 995,
        "options": null,
        "secret": false
      },
      {
        "key": "user",
        "label": "User",
        "field_type": "text",
        "placeholder": "user@example.com",
        "required": true,
        "default": null,
        "options": null,
        "secret": false
      },
      {
        "key": "password",
        "label": "Password",
        "field_type": "password",
        "placeholder": "",
        "required": true,
        "default": null,
        "options": null,
        "secret": true
      },
      {
        "key": "ssl",
        "label": "SSL",
        "field_type": "boolean",
        "placeholder": "",
        "required": false,
        "default": true,
        "options": null,
        "secret": false
      },
      {
        "key": "max_fetch_count",
        "label": "Max Fetch Count",
        "field_type": "number",
        "placeholder": "",
        "required": false,
        "default": 50,
        "options": null,
        "secret": false
      },
      {
        "key": "delete_after_fetch",
        "label": "Delete After Fetch",
        "field_type": "boolean",
        "placeholder": "",
        "required": false,
        "default": false,
        "options": null,
        "secret": false
      }
    ],
    "defaults": {
      "port": 995,
      "ssl": true,
      "max_fetch_count": 50,
      "delete_after_fetch": false
    }
  },
  "datasource:mq:kafka": {
    "type": "datasource",
    "subtype": "mq",
    "driver": "kafka",
    "display_name": "Kafka",
    "description": "Apache Kafka message broker",
    "fields": [
      {
        "key": "bootstrap_servers",
        "label": "Bootstrap Servers",
        "field_type": "text",
        "placeholder": "broker1:9092,broker2:9092",
        "required": true,
        "default": null,
        "options": null,
        "secret": false
      },
      {
        "key": "security_protocol",
        "label": "Security Protocol",
        "field_type": "select",
        "placeholder": "",
        "required": false,
        "default": "PLAINTEXT",
        "options": [
          "PLAINTEXT",
          "SASL_PLAINTEXT",
          "SASL_SSL",
          "SSL"
        ],
        "secret": false
      },
      {
        "key": "sasl_mechanism",
        "label": "SASL Mechanism",
        "field_type": "text",
        "placeholder": "",
        "required": false,
        "default": "PLAIN",
        "options": null,
        "secret": false
      },
      {
        "key": "sasl_username",
        "label": "SASL Username",
        "field_type": "text",
        "placeholder": "",
        "required": false,
        "default": null,
        "options": null,
        "secret": false
      },
      {
        "key": "sasl_password",
        "label": "SASL Password",
        "field_type": "password",
        "placeholder": "",
        "required": false,
        "default": null,
        "options": null,
        "secret": true
      }
    ],
    "defaults": {
      "security_protocol": "PLAINTEXT",
      "sasl_mechanism": "PLAIN"
    }
  },
  "datasource:mq:rabbitmq": {
    "type": "datasource",
    "subtype": "mq",
    "driver": "rabbitmq",
    "display_name": "RabbitMQ",
    "description": "RabbitMQ message queue",
    "fields": [
      {
        "key": "host",
        "label": "Host",
        "field_type": "text",
        "placeholder": "127.0.0.1",
        "required": true,
        "default": null,
        "options": null,
        "secret": false
      },
      {
        "key": "port",
        "label": "Port",
        "field_type": "number",
        "placeholder": "5672",
        "required": true,
        "default": 5672,
        "options": null,
        "secret": false
      },
      {
        "key": "user",
        "label": "User",
        "field_type": "text",
        "placeholder": "",
        "required": false,
        "default": "guest",
        "options": null,
        "secret": false
      },
      {
        "key": "password",
        "label": "Password",
        "field_type": "password",
        "placeholder": "",
        "required": false,
        "default": "guest",
        "options": null,
        "secret": true
      },
      {
        "key": "vhost",
        "label": "Virtual Host",
        "field_type": "text",
        "placeholder": "",
        "required": false,
        "default": "/",
        "options": null,
        "secret": false
      },
      {
        "key": "management_port",
        "label": "Management Port",
        "field_type": "number",
        "placeholder": "15672",
        "required": false,
        "default": 15672,
        "options": null,
        "secret": false
      }
    ],
    "defaults": {
      "port": 5672,
      "user": "guest",
      "password": "guest",
      "vhost": "/",
      "management_port": 15672
    }
  },
  "datasource:mq:rocketmq": {
    "type": "datasource",
    "subtype": "mq",
    "driver": "rocketmq",
    "display_name": "RocketMQ",
    "description": "Apache RocketMQ messaging",
    "fields": [
      {
        "key": "namesrv_addr",
        "label": "NameServer Address",
        "field_type": "text",
        "placeholder": "127.0.0.1:9876",
        "required": true,
        "default": null,
        "options": null,
        "secret": false
      }
    ],
    "defaults": {}
  },
  "tool:mcp": {
    "type": "tool",
    "subtype": "mcp",
    "driver": null,
    "display_name": "MCP Tool Provider",
    "description": "Model Context Protocol tool server",
    "fields": [
      {
        "key": "url",
        "label": "Server URL",
        "field_type": "text",
        "placeholder": "https://mcp.example.com",
        "required": true,
        "default": null,
        "options": null,
        "secret": false
      },
      {
        "key": "transport",
        "label": "Transport",
        "field_type": "select",
        "placeholder": "",
        "required": true,
        "default": "streamable_http",
        "options": [
          "streamable_http",
          "sse"
        ],
        "secret": false
      }
    ],
    "defaults": {
      "transport": "streamable_http"
    }
  },
  "tool:http": {
    "type": "tool",
    "subtype": "http",
    "driver": null,
    "display_name": "HTTP / OpenAPI",
    "description": "HTTP service with OpenAPI spec",
    "fields": [
      {
        "key": "url",
        "label": "Service URL",
        "field_type": "text",
        "placeholder": "https://api.example.com",
        "required": true,
        "default": null,
        "options": null,
        "secret": false
      }
    ],
    "defaults": {}
  },
  "knowledgebase:dify": {
    "type": "knowledgebase",
    "subtype": "dify",
    "driver": null,
    "display_name": "Dify",
    "description": "Dify knowledge base integration",
    "fields": [
      {
        "key": "baseurl",
        "label": "Dify Base URL",
        "field_type": "text",
        "placeholder": "https://dify.example.com",
        "required": true,
        "default": null,
        "options": null,
        "secret": false
      },
      {
        "key": "apikey",
        "label": "API Key",
        "field_type": "password",
        "placeholder": "",
        "required": true,
        "default": null,
        "options": null,
        "secret": true
      },
      {
        "key": "kg_name",
        "label": "Knowledge Base Name",
        "field_type": "text",
        "placeholder": "product-docs",
        "required": true,
        "default": null,
        "options": null,
        "secret": false
      }
    ],
    "defaults": {}
  },
  "agent:dify": {
    "type": "agent",
    "subtype": "dify",
    "driver": null,
    "display_name": "Dify 智能体",
    "description": "Dify agent chat application",
    "fields": [
      {
        "key": "baseurl",
        "label": "Dify Base URL",
        "field_type": "text",
        "placeholder": "https://dify.example.com",
        "required": true,
        "default": null,
        "options": null,
        "secret": false
      },
      {
        "key": "app_api_key",
        "label": "App API Key",
        "field_type": "password",
        "placeholder": "app-xxxx",
        "required": true,
        "default": null,
        "options": null,
        "secret": true
      },
      {
        "key": "app_name",
        "label": "应用名称",
        "field_type": "text",
        "placeholder": "简历筛选助手",
        "required": false,
        "default": null,
        "options": null,
        "secret": false
      }
    ],
    "defaults": {}
  },
  "agent:a2a": {
    type: "agent",
    subtype: "a2a",
    driver: null,
    display_name: "A2A 智能体",
    description: "通过 Agent Card 地址接入支持 A2A 协议的智能体。",
    fields: [
      {
        key: "agent_card_url",
        label: "Agent Card 地址",
        field_type: "text",
        placeholder: "https://agent.example.com/.well-known/agent-card.json",
        required: true,
        default: null,
        options: null,
        secret: false,
      },
      {
        key: "bearer_token",
        label: "Bearer Token（选填）",
        field_type: "password",
        placeholder: "服务需要鉴权时填写令牌",
        required: false,
        default: null,
        options: null,
        secret: true,
      },
    ],
    defaults: {},
  }
} as Record<string, TemplateInfo>;

export function getTemplate(type: string, subtype: string, driver?: string | null): TemplateInfo | null {
  const key = driver ? `${type}:${subtype}:${driver}` : `${type}:${subtype}`;
  return RESOURCE_TEMPLATES[key] ?? null;
}
