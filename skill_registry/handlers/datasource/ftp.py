"""FTP/SFTP datasource handler."""

from __future__ import annotations

import asyncio
import time

from ..base import ActionResult, ConfigField, ResourceHandler
from ..mixins import ConnectionMixin
from .. import register_handler


class FTPHandler(ConnectionMixin, ResourceHandler):
    type_key = "datasource"
    subtype = "file"
    driver = "ftp"
    display_name = "FTP/SFTP"
    description = "FTP or SFTP file transfer"
    official_skill_id = "data_source/ftp数据接入"

    def config_fields(self) -> list[ConfigField]:
        return [
            ConfigField(key="host", label="Host", field_type="text", placeholder="ftp.example.com", required=True),
            ConfigField(key="port", label="Port", field_type="number", placeholder="21", required=True, default=21),
            ConfigField(key="user", label="User", field_type="text", required=True),
            ConfigField(key="password", label="Password", field_type="password", secret=True),
            ConfigField(key="protocol", label="Protocol", field_type="select", options=["ftp", "sftp"], default="ftp"),
            ConfigField(key="remote_dir", label="Remote Dir", field_type="text", placeholder="/", default="/"),
        ]

    async def test_connection(self, config: dict, secrets: dict) -> ActionResult:
        merged = {**config, **secrets}
        start = time.monotonic()
        try:
            result = await asyncio.to_thread(self._sync_test, merged)
            elapsed = round((time.monotonic() - start) * 1000, 1)
            return ActionResult(success=result["success"], message=result["message"], latency_ms=elapsed)
        except Exception as e:
            elapsed = round((time.monotonic() - start) * 1000, 1)
            return ActionResult(success=False, message=str(e), latency_ms=elapsed)

    @staticmethod
    def _sync_test(config: dict) -> dict:
        protocol = config.get("protocol", "ftp")
        host = config["host"]
        port = int(config.get("port", 21))
        user = config["user"]
        password = config.get("password", "")

        if protocol == "sftp":
            import paramiko

            transport = paramiko.Transport((host, port))
            try:
                transport.connect(username=user, password=password)
                sftp = paramiko.SFTPClient.from_transport(transport)
                sftp.listdir(config.get("remote_dir", "/"))
                sftp.close()
                return {"success": True, "message": "连接成功 (SFTP)"}
            finally:
                transport.close()
        else:
            import ftplib

            ftp = ftplib.FTP()
            try:
                ftp.connect(host, port, timeout=10)
                ftp.login(user, password)
                ftp.cwd(config.get("remote_dir", "/"))
                return {"success": True, "message": "连接成功 (FTP)"}
            finally:
                ftp.quit()


register_handler(FTPHandler())
