# AGENTS.md

- **身份与鉴权统一以 `blade-oauth` 为唯一真相源（SSOT）。** 身份认证、RBAC 权限与访问 Key 全部归口到 `blade-oauth`，不得在业务或基础设施服务中另建平行鉴权、策略表或本地开关。
