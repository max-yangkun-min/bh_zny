# 任务拆分：Casdoor 统一认证

## 垂直切片原则

按项目分离任务，每个任务可独立验证。先做 Casdoor 部署和 skill-registry（当前项目），再做 blade-agent（外部项目）。

---

- [x] 1. Casdoor 部署配置
  - **文件**: `docker-compose.casdoor.yml`, `casdoor/app.conf`, `casdoor/init_data.json`
  - **做什么**: 创建 Casdoor Docker Compose 部署配置和 init_data.json 种子数据。init_data.json 必须基于 Casdoor 官方 init_data.json.template 生成，包含 Organization(blade-hq)、Cert(cert-jwt)、Lark Provider、两个 Application(blade-agent + skill-registry)。clientId/clientSecret 使用占位符，redirectUris 指向后端 callback。
  - **完成标准**: `docker compose -f docker-compose.casdoor.yml up` 启动后 Casdoor 可访问，两个 Application 已自动创建
  - **关联决策**: D-01, D-02, D-03, D-08

- [x] 2. skill-registry 后端认证改造
  - **文件**: `skill_registry/config.py`, `skill_registry/auth/providers.py`, `skill_registry/auth/routes.py`, `skill_registry/auth/deps.py`, `skill_registry/auth/db.py`, `skill_registry/main.py`, `skill_registry/routers/skills.py`, `skill_registry/routers/resources.py`, `.env.example`
  - **做什么**: 将 skill-registry 后端从多认证（Feishu OAuth + blade-agent OAuth + Service Token + API Key）改为单一 Casdoor OIDC。
  - **完成标准**: 89 tests passed; ruff check passed; config ok
  - **关联决策**: D-03, D-04, D-05, D-07

- [x] 3. skill-registry 前端认证改造
  - **文件**: `web/src/pages/LoginPage.tsx`, `web/src/api/http.ts`, `web/src/AuthContext.tsx`
  - **做什么**: 删除 API Key 相关逻辑，更新 provider labels。
  - **完成标准**: `npm run build` 成功; `tsc --noEmit` 通过
  - **关联决策**: D-07

- [x] 4. blade-agent 后端认证改造
  - **文件**: `~/code-space/blade-agent` 下多个文件
  - **做什么**: 删除 OAuth Provider 模块，改造为 Casdoor OIDC Client，双栈校验，token 透传。
  - **完成标准**: 25 tests passed; ruff check passed; app ok
  - **关联决策**: D-04, D-05, D-06

- [x] 5. blade-agent 前端认证改造
  - **文件**: `~/code-space/blade-agent` 下前端文件
  - **做什么**: 更新 provider labels。
  - **完成标准**: 改动已验证
  - **关联决策**: D-06
