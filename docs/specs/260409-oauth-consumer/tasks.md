# 实施计划

- [x] 1. 认证后端基础设施
  - 新增 `skill_registry/auth/` 模块：用户库、JWT、provider 注册、依赖、路由
  - 修改 `skill_registry/config.py`、`skill_registry/main.py`、`.env.example`、`pyproject.toml`
  - _需求：需求 1、需求 2、需求 3_

- [x] 2. 写接口鉴权兼容
  - 将 `/resources` 与 `/skills` 的写接口依赖从 `_require_api_key` 切换为 JWT/API Key 兼容依赖
  - 补充无 provider / 无 API Key 的兼容开放逻辑
  - _需求：需求 5_

- [x] 3. 前端登录态与页面
  - 新增 `AuthContext`、`AuthGuard`、`LoginPage`、`OAuthCallbackPage`
  - 修改 `App.tsx`、`main.tsx`、`Layout.tsx`
  - _需求：需求 4_

- [x] 4. 前端 API 层改造
  - 统一 token 注入与 API base 解析
  - Skill / Resource 写请求复用认证头
  - Vite 开发代理增加 `/api/auth`
  - _需求：需求 4、需求 5_

- [x] 5. 测试与审查
  - 新增 `tests/test_auth_oauth.py`
  - 执行后端测试与前端构建
  - 汇总审查结论到 `review.md`
  - _需求：需求 1、需求 2、需求 3、需求 5_
