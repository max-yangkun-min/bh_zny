"""数据源连接测试器。

对每种 driver 执行轻量级连接验证，返回 {success, message, latency_ms}。
"""
from __future__ import annotations

import asyncio
import time
from typing import Any


async def test_connection(driver: str, config: dict[str, Any]) -> dict[str, Any]:
    """测试数据源连接，返回 {success: bool, message: str, latency_ms: float | None}."""
    tester = _TESTERS.get(driver)
    if tester is None:
        return {"success": False, "message": f"不支持测试 driver: {driver}", "latency_ms": None}

    start = time.monotonic()
    try:
        result = await asyncio.to_thread(tester, config)
        elapsed = round((time.monotonic() - start) * 1000, 1)
        return {**result, "latency_ms": elapsed}
    except Exception as e:
        elapsed = round((time.monotonic() - start) * 1000, 1)
        return {"success": False, "message": str(e), "latency_ms": elapsed}


def _test_mysql(config: dict) -> dict:
    import pymysql
    conn = pymysql.connect(
        host=config["host"], port=int(config.get("port", 3306)),
        user=config["user"], password=config.get("password", ""),
        database=config.get("database"), charset=config.get("charset", "utf8mb4"),
        connect_timeout=10,
    )
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT 1")
        return {"success": True, "message": "连接成功"}
    finally:
        conn.close()


def _test_postgresql(config: dict) -> dict:
    import psycopg2
    conn = psycopg2.connect(
        host=config["host"], port=int(config.get("port", 5432)),
        user=config["user"], password=config.get("password", ""),
        dbname=config.get("database"), connect_timeout=10,
    )
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT 1")
        return {"success": True, "message": "连接成功"}
    finally:
        conn.close()


def _test_redis(config: dict) -> dict:
    import redis as redis_lib
    r = redis_lib.Redis(
        host=config["host"], port=int(config.get("port", 6379)),
        password=config.get("password"), db=int(config.get("db", 0)),
        socket_connect_timeout=10,
    )
    r.ping()
    return {"success": True, "message": "连接成功 (PONG)"}


def _test_mongodb(config: dict) -> dict:
    from pymongo import MongoClient
    client = MongoClient(config["uri"], serverSelectionTimeoutMS=10000)
    client.admin.command("ping")
    return {"success": True, "message": "连接成功"}


def _test_elasticsearch(config: dict) -> dict:
    from elasticsearch import Elasticsearch
    hosts = config["hosts"] if isinstance(config.get("hosts"), list) else [config["hosts"]]
    kwargs: dict = {"request_timeout": 10}
    if config.get("user") and config.get("password"):
        kwargs["basic_auth"] = (config["user"], config["password"])
    elif config.get("api_key"):
        kwargs["api_key"] = config["api_key"]
    kwargs["verify_certs"] = config.get("ssl_verify", True)
    es = Elasticsearch(hosts, **kwargs)
    info = es.info()
    version = info.get("version", {}).get("number", "unknown")
    return {"success": True, "message": f"连接成功 (v{version})"}


def _test_clickhouse(config: dict) -> dict:
    from clickhouse_driver import Client
    client = Client(
        host=config["host"], port=int(config.get("port", 9000)),
        user=config.get("user", "default"), password=config.get("password", ""),
        secure=config.get("secure", False), connect_timeout=10,
    )
    result = client.execute("SELECT 1")
    return {"success": True, "message": "连接成功"}


def _test_doris(config: dict) -> dict:
    # Doris uses MySQL protocol
    import pymysql
    conn = pymysql.connect(
        host=config["host"], port=int(config.get("port", 9030)),
        user=config["user"], password=config.get("password", ""),
        database=config.get("database"), connect_timeout=10,
    )
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT 1")
        return {"success": True, "message": "连接成功"}
    finally:
        conn.close()


def _test_hive(config: dict) -> dict:
    from pyhive import hive
    conn = hive.connect(
        host=config["host"], port=int(config.get("port", 10000)),
        username=config.get("user"), password=config.get("password"),
        auth=config.get("auth_mechanism", "CUSTOM"),
    )
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT 1")
        cursor.fetchone()
        return {"success": True, "message": "连接成功"}
    finally:
        conn.close()


def _test_ftp(config: dict) -> dict:
    protocol = config.get("protocol", "ftp")
    if protocol == "sftp":
        import paramiko
        transport = paramiko.Transport((config["host"], int(config.get("port", 22))))
        transport.connect(username=config["user"], password=config.get("password", ""))
        sftp = paramiko.SFTPClient.from_transport(transport)
        sftp.listdir(config.get("remote_dir", "/"))
        transport.close()
        return {"success": True, "message": "SFTP 连接成功"}
    else:
        import ftplib
        ftp = ftplib.FTP()
        ftp.connect(config["host"], int(config.get("port", 21)), timeout=10)
        ftp.login(config["user"], config.get("password", ""))
        ftp.pwd()
        ftp.quit()
        return {"success": True, "message": "FTP 连接成功"}


def _test_s3(config: dict) -> dict:
    import boto3
    session = boto3.Session(
        aws_access_key_id=config["access_key_id"],
        aws_secret_access_key=config.get("secret_access_key", ""),
        region_name=config.get("region", "us-east-1"),
    )
    s3 = session.client("s3", endpoint_url=config.get("endpoint"), verify=config.get("ssl_verify", True))
    s3.head_bucket(Bucket=config["bucket"])
    return {"success": True, "message": f"连接成功 (bucket: {config['bucket']})"}


def _test_hdfs(config: dict) -> dict:
    from hdfs import InsecureClient
    client = InsecureClient(config["namenode_url"], user=config.get("user", "hdfs"))
    client.status(config.get("root_path", "/"))
    return {"success": True, "message": "连接成功"}


def _test_local(config: dict) -> dict:
    import os
    path = config["base_path"]
    if not os.path.exists(path):
        return {"success": False, "message": f"路径不存在: {path}"}
    if not os.path.isdir(path):
        return {"success": False, "message": f"不是目录: {path}"}
    return {"success": True, "message": f"路径可访问 ({len(os.listdir(path))} 项)"}


def _test_kafka(config: dict) -> dict:
    from kafka import KafkaConsumer
    kwargs = {"bootstrap_servers": config["bootstrap_servers"], "request_timeout_ms": 10000}
    sp = config.get("security_protocol", "PLAINTEXT")
    if sp != "PLAINTEXT":
        kwargs["security_protocol"] = sp
    if "SASL" in sp:
        kwargs["sasl_mechanism"] = config.get("sasl_mechanism", "PLAIN")
        kwargs["sasl_plain_username"] = config.get("sasl_username")
        kwargs["sasl_plain_password"] = config.get("sasl_password")
    consumer = KafkaConsumer(**kwargs)
    topics = consumer.topics()
    consumer.close()
    return {"success": True, "message": f"连接成功 ({len(topics)} topics)"}


def _test_rabbitmq(config: dict) -> dict:
    import urllib.request
    import base64
    mgmt_port = int(config.get("port", 5672)) - 5672 + 15672
    user = config.get("user", "guest")
    password = config.get("password", "guest")
    vhost = config.get("vhost", "/")
    url = f"http://{config['host']}:{mgmt_port}/api/overview"
    auth = base64.b64encode(f"{user}:{password}".encode()).decode()
    req = urllib.request.Request(url, headers={"Authorization": f"Basic {auth}"})
    with urllib.request.urlopen(req, timeout=10) as resp:
        import json
        data = json.loads(resp.read())
    version = data.get("rabbitmq_version", "unknown")
    return {"success": True, "message": f"连接成功 (v{version})"}


def _test_rocketmq(config: dict) -> dict:
    import subprocess
    result = subprocess.run(
        ["mqadmin", "clusterList", "-n", config["namesrv_addr"]],
        capture_output=True, text=True, timeout=15,
    )
    if result.returncode != 0:
        return {"success": False, "message": f"mqadmin 失败: {result.stderr.strip()}"}
    return {"success": True, "message": "连接成功"}


def _test_imap(config: dict) -> dict:
    import imaplib
    if config.get("ssl", True):
        mail = imaplib.IMAP4_SSL(config["host"], int(config.get("port", 993)))
    else:
        mail = imaplib.IMAP4(config["host"], int(config.get("port", 143)))
    mail.login(config["user"], config.get("password", ""))
    mail.select("INBOX", readonly=True)
    mail.logout()
    return {"success": True, "message": "连接成功"}


def _test_pop3(config: dict) -> dict:
    import poplib
    if config.get("ssl", True):
        pop = poplib.POP3_SSL(config["host"], int(config.get("port", 995)))
    else:
        pop = poplib.POP3(config["host"], int(config.get("port", 110)))
    pop.user(config["user"])
    pop.pass_(config.get("password", ""))
    count, size = pop.stat()
    pop.quit()
    return {"success": True, "message": f"连接成功 ({count} 封邮件)"}


_TESTERS: dict[str, Any] = {
    "mysql": _test_mysql,
    "postgresql": _test_postgresql,
    "redis": _test_redis,
    "mongodb": _test_mongodb,
    "elasticsearch": _test_elasticsearch,
    "clickhouse": _test_clickhouse,
    "doris": _test_doris,
    "hive": _test_hive,
    "ftp": _test_ftp,
    "s3": _test_s3,
    "hdfs": _test_hdfs,
    "local": _test_local,
    "kafka": _test_kafka,
    "rabbitmq": _test_rabbitmq,
    "rocketmq": _test_rocketmq,
    "imap": _test_imap,
    "pop3": _test_pop3,
}
