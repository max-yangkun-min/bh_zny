export interface ConfigField {
  key: string;
  label: string;
  type: "text" | "number" | "password" | "boolean" | "select" | "textarea";
  placeholder?: string;
  required?: boolean;
  options?: string[];
}

export interface ConfigTemplate {
  defaults: Record<string, unknown>;
  fields: ConfigField[];
}

export const TEMPLATES: Record<string, ConfigTemplate> = {
  "db:mysql": {
    defaults: { host: "", port: 3306, user: "", password: "", database: "", charset: "utf8mb4", ssl: false, connection_pool_size: 5, query_timeout: 30 },
    fields: [
      { key: "host", label: "Host", type: "text", placeholder: "192.168.1.100", required: true },
      { key: "port", label: "Port", type: "number", placeholder: "3306", required: true },
      { key: "user", label: "User", type: "text", placeholder: "readonly", required: true },
      { key: "password", label: "Password", type: "password", required: true },
      { key: "database", label: "Database", type: "text", placeholder: "orders_db", required: true },
      { key: "charset", label: "Charset", type: "text", placeholder: "utf8mb4" },
      { key: "ssl", label: "SSL", type: "boolean" },
      { key: "connection_pool_size", label: "Connection Pool Size", type: "number" },
      { key: "query_timeout", label: "Query Timeout (s)", type: "number" },
    ],
  },
  "db:postgresql": {
    defaults: { host: "", port: 5432, user: "", password: "", database: "", schema: "public", ssl_mode: "require", connection_pool_size: 5, query_timeout: 30 },
    fields: [
      { key: "host", label: "Host", type: "text", placeholder: "pg-master.internal", required: true },
      { key: "port", label: "Port", type: "number", placeholder: "5432", required: true },
      { key: "user", label: "User", type: "text", placeholder: "analyst", required: true },
      { key: "password", label: "Password", type: "password", required: true },
      { key: "database", label: "Database", type: "text", placeholder: "analytics", required: true },
      { key: "schema", label: "Schema", type: "text", placeholder: "public" },
      { key: "ssl_mode", label: "SSL Mode", type: "select", options: ["disable", "require", "verify-ca", "verify-full"] },
      { key: "connection_pool_size", label: "Connection Pool Size", type: "number" },
      { key: "query_timeout", label: "Query Timeout (s)", type: "number" },
    ],
  },
  "email:imap": {
    defaults: { host: "", port: 993, user: "", password: "", ssl: true, folders: "INBOX", max_fetch_count: 50 },
    fields: [
      { key: "host", label: "IMAP Host", type: "text", placeholder: "imap.gmail.com", required: true },
      { key: "port", label: "Port", type: "number", placeholder: "993", required: true },
      { key: "user", label: "User", type: "text", placeholder: "user@company.com", required: true },
      { key: "password", label: "Password", type: "password", required: true },
      { key: "ssl", label: "SSL", type: "boolean" },
      { key: "folders", label: "Folders (comma separated)", type: "text", placeholder: "INBOX, Reports" },
      { key: "max_fetch_count", label: "Max Fetch Count", type: "number" },
    ],
  },
  "email:pop3": {
    defaults: { host: "", port: 995, user: "", password: "", ssl: true, max_fetch_count: 50, delete_after_fetch: false },
    fields: [
      { key: "host", label: "POP3 Host", type: "text", placeholder: "pop3.example.com", required: true },
      { key: "port", label: "Port", type: "number", placeholder: "995", required: true },
      { key: "user", label: "User", type: "text", placeholder: "user@example.com", required: true },
      { key: "password", label: "Password", type: "password", required: true },
      { key: "ssl", label: "SSL", type: "boolean" },
      { key: "max_fetch_count", label: "Max Fetch Count", type: "number" },
      { key: "delete_after_fetch", label: "Delete After Fetch", type: "boolean" },
    ],
  },
  "file:s3": {
    defaults: { endpoint: "", region: "", access_key_id: "", secret_access_key: "", bucket: "", prefix: "", ssl_verify: true },
    fields: [
      { key: "endpoint", label: "Endpoint", type: "text", placeholder: "https://s3.amazonaws.com" },
      { key: "region", label: "Region", type: "text", placeholder: "us-east-1", required: true },
      { key: "access_key_id", label: "Access Key ID", type: "text", required: true },
      { key: "secret_access_key", label: "Secret Access Key", type: "password", required: true },
      { key: "bucket", label: "Bucket", type: "text", placeholder: "data-lake", required: true },
      { key: "prefix", label: "Prefix", type: "text", placeholder: "raw/2026/" },
      { key: "ssl_verify", label: "SSL Verify", type: "boolean" },
    ],
  },
  "file:local": {
    defaults: { base_path: "", file_patterns: "*.csv, *.xlsx", recursive: true, encoding: "utf-8" },
    fields: [
      { key: "base_path", label: "Base Path", type: "text", placeholder: "/mnt/shared/reports/", required: true },
      { key: "file_patterns", label: "File Patterns (comma separated)", type: "text", placeholder: "*.csv, *.xlsx" },
      { key: "recursive", label: "Recursive", type: "boolean" },
      { key: "encoding", label: "Encoding", type: "text", placeholder: "utf-8" },
    ],
  },
  "file:hdfs": {
    defaults: { namenode_url: "", user: "hdfs", root_path: "/data/" },
    fields: [
      { key: "namenode_url", label: "NameNode URL", type: "text", placeholder: "http://namenode:9870", required: true },
      { key: "user", label: "User", type: "text", placeholder: "hdfs" },
      { key: "root_path", label: "Root Path", type: "text", placeholder: "/data/warehouse/" },
    ],
  },
  "knowledge:dify": {
    defaults: { baseurl: "", apikey: "", kg_name: "" },
    fields: [
      { key: "baseurl", label: "Dify Base URL", type: "text", placeholder: "https://dify.example.com", required: true },
      { key: "apikey", label: "API Key", type: "password", required: true },
      { key: "kg_name", label: "Knowledge Base Name", type: "text", placeholder: "product-docs", required: true },
    ],
  },
};

export function getTemplate(subtype: string, driver: string): ConfigTemplate | undefined {
  return TEMPLATES[`${subtype}:${driver}`];
}

export const DRIVER_OPTIONS: Record<string, { label: string; drivers: { value: string; label: string }[] }> = {
  db: {
    label: "数据库",
    drivers: [
      { value: "mysql", label: "MySQL" },
      { value: "postgresql", label: "PostgreSQL" },
    ],
  },
  email: {
    label: "邮箱",
    drivers: [
      { value: "imap", label: "IMAP" },
      { value: "pop3", label: "POP3" },
    ],
  },
  file: {
    label: "文件系统",
    drivers: [
      { value: "s3", label: "S3" },
      { value: "local", label: "本地目录" },
      { value: "hdfs", label: "HDFS" },
    ],
  },
};
