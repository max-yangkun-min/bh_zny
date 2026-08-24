"""资源注册表全部上限——唯一定义处(设计文档 §4)。

写入侧与读取侧引用同一份;改数值是配置不是设计。
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Limits:
    upload_zip_bytes: int = 50 * 1024 * 1024
    unpacked_bytes: int = 200 * 1024 * 1024
    files_per_artifact: int = 500
    json_create_files: int = 32
    file_bytes: int = 3 * 1024 * 1024
    resources_per_user_per_kind: int = 200
    flow_steps: int = 64
    flow_branches_min: int = 2
    flow_branches_max: int = 8
    flow_text: int = 100_000
    hook_timeout_min: int = 1
    hook_timeout_max: int = 300
    hook_entries_per_artifact: int = 32


LIMITS = Limits()
