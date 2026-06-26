# 技术设计

## 架构概览

```mermaid
flowchart LR
    Request[请求携带 PAT] --> Service[业务服务鉴权层]
    Service --> SDK[blade-auth-client verify]
    SDK --> BO[blade-oauth /api/v1/pat/userinfo]
    BO --> ServiceClaims[用户 claims]
    ServiceClaims --> LocalUser[本地用户映射 / provisioning]
```

下游仓库不重新实现 PAT 解析逻辑，只保留业务鉴权与用户映射。令牌真实性、吊销和过期统一由 blade-oauth 负责。

## 改造策略

1. 使用支持不透明 PAT 中心化校验的 `blade-auth-client>=0.4.13,<0.5`；当运行环境升级到 blade-oauth v0.4.2 / SDK 0.4.14+ 时，Mock User 模式自动使用固定 PAT 行为。
2. 删除示例配置中的 `pat.signing_secret`。
3. 保留现有 `auth.verify(token)` 调用点；必要时只调整错误处理和 mock 测试。
4. 对需要主动签发 PAT 的路径，调用 SDK 的签发方法；测试不把 Mock User PAT 的后缀形态写死，只要求令牌能通过 SDK 校验并保持用户身份。

## 配置

必须配置：

```yaml
oauth:
  internal_endpoint: http://127.0.0.1:19000
```

不再要求：

```yaml
pat:
  signing_secret: ...
```

## 测试策略

- 单元测试：mock `auth.verify()` 返回 `typ=pat` claims，验证鉴权链路不变。
- 配置测试：缺少 `pat.signing_secret` 仍可加载。
- 集成替身：用本地 HTTP mock 模拟 `/api/v1/pat/userinfo` 成功和失败。
- Mock User 测试：兼容当前包索引中的随机 mock PAT 与 v0.4.2 的用户固定 PAT，确保两种行为都能通过 SDK 校验链路。

## 风险与边界

- 中心化校验引入网络依赖；通过 SDK 短超时和服务端快速失败控制影响。
- 如果 PR 发布顺序不一致，下游应通过版本约束等待新 SDK 发布后再合并。
