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
    flow_env_value_bytes: int = 64 * 1024  # 与 ba workflow_env_value_bytes 一致:值经 env 传给命令
    hook_timeout_min: int = 1
    hook_timeout_max: int = 300
    hook_entries_per_artifact: int = 32
    # 摘要元数据上限:列表/同步端点逐条返回这些字段,不设限的话
    # 200 个资源 × 3 MiB 的 description/extras 一次请求就能吃干 worker
    description_chars: int = 2000
    display_name_chars: int = 128
    version_chars: int = 64
    keywords_max: int = 20
    keyword_chars: int = 48
    extras_bytes: int = 64 * 1024


LIMITS = Limits()
