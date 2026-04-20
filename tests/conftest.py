"""Pytest bootstrap — must run before `skill_registry` is imported.

Reason: `skill_registry.config.Settings()` 在模块加载时实例化；若 OIDC_ALLOWED_AUDIENCES
保留默认值（非空列表）而其他 OIDC 字段为空，`lifespan` 中调用
`Settings.validate_auth_security` 会抛 `Incomplete OIDC configuration`，导致
TestClient 启动阶段所有需要走 FastAPI 启动流程的集成测试都出错。

这条 bug 先于本仓库 cross-app SSO 改造存在（main 同样复现）。在这里显式清空该
环境变量以使测试栈可启动；根治需要重构 `validate_auth_security` 的配置判断逻辑，
单独 issue 追踪。
"""

from __future__ import annotations

import os

os.environ.setdefault("SKILL_REGISTRY_OIDC_ALLOWED_AUDIENCES", "")
