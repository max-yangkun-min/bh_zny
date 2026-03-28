# Tool Registry 代码审查结论

## 已修复问题

1. 搜索类型过滤存在逻辑错误
   - `/skills/search?type=tool` 与 `/skills/search?type=all` 之前都会返回空结果，因为搜索层只按精确 `doc_type` 匹配。
   - 已修复为：
     - `type=all` 等价于不筛选
     - `type=tool` 匹配所有 Tool Provider 类型（`mcp/openapi/n8n/dify`）

2. Tool 搜索索引会残留脏数据
   - 某个 Provider 刷新后如果工具列表变为空，原有 `tool:*` 搜索文档不会被移除，搜索结果会继续返回已删除工具。
   - 已修复为按 `provider_id` 做整组替换，空工具集会正确清空该 Provider 的搜索索引。

3. Secret 脱敏存在泄露风险
   - 8 位及以下的短 secret 原实现会把完整前 4 位和后 4 位都暴露出来，等价于明文泄露。
   - 已修复为短 secret 统一返回 `****`，仅较长 secret 保留前 4 后 4。

4. Tool 列表页存在 N+1 请求
   - 前端列表页先请求 `/tools/providers`，再为每个 Provider 额外请求一次详情来计算 `tool_count`。
   - 已修复为后端直接返回 `tool_count`，前端移除逐条详情补查。

## 测试覆盖

- 新增/补强覆盖：
  - `type=tool` / `type=all` 搜索过滤
  - Provider 工具集清空后的索引替换
  - `tool_count` 列表返回值
  - 短 secret 脱敏

- 验证结果：
  - `uv run pytest -q` -> `43 passed`
  - `npm --prefix web run build` -> 通过

## 剩余风险

1. 启动阶段仍通过 `init_db()` 执行 `SQLModel.metadata.create_all()` 初始化表结构，未真正走 Alembic migration upgrade 流程。
2. 当前没有自动化覆盖“真实数据库文件从旧 schema 升级到新 schema”的迁移路径。
