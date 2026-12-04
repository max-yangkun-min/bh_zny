# 2610 客户增长专项 · T1 台账

## BH 技能列表：四种后端排序与全量调用量回填

- 类型：新增、修改
- 开关或范围：全员；`GET /api/skills?sort=mix|installs|calls|newest`，默认 `mix`。
- 涉及文件：`blade_hub/routers/skills.py`、`blade_hub/skill_stats.py`、`blade_hub/models.py`、`web/src/api/client.ts`、`web/src/api/types.ts`、`web/src/pages/SkillListPage.tsx`。
- 数据：无数据库新增或迁移。复用 `skill_call_daily`，一次 GROUP BY 查询回填全量可见技能的 `call_count` 和 `recent_call_count`；SQLite 已验证，PostgreSQL 按任务要求未启动、未验证。
- 砍掉或隐藏了什么：默认顺序不再遵循 presets.yaml 声明顺序，改为综合分；预置配置的其他用途不变。
- 升到 2612 时：直接合入 BH，核对主线排序契约。综合分 = 50% 近 7 天调用量归一化 + 30% 安装量归一化 + 20% 新鲜度（90 天线性衰减，按 updated_at）；缺更新时间新鲜度记 0，未来更新时间按新鲜度 1，最大值为 0 的项记 0。`calls` 按累计调用量，`newest` 按 updated_at、缺失时回退 created_at。近 7 天为含今天的最近七个 UTC 自然日，排除未来桶，累计量沿用现有口径。
- 分页与失败：统计、归一化和排序均在分页前；统计失败 rollback、warning，两个计数按 0 排序返回；topic 回退仍只请求当前页。
- 前端：筛选栏使用仓库现有 Tailwind 样式的原生 select，四项为综合排序 / 安装量 / 使用量 / 最新，不复制排序公式。默认 mix，选择保留在当前页面状态；本地文件模式不展示排序。搜索仍沿用原来的相关度接口。

## 技能详情：仓库内 showcase 展示资料

- 类型：新增
- 开关或范围：技能普通详情 `GET /api/skills/{org}/{skill_name}`；有合法文件时返回 `showcase`，其他情况 null。
- 涉及文件：`blade_hub/showcase.py`、`blade_hub/models.py`、`blade_hub/routers/skills.py`、`web/src/api/types.ts`。
- 数据：无。读取技能默认分支内 `showcase/showcase.json`，管理员通过既有上传/编辑能力维护；不改变上传流程。
- 砍掉或隐藏了什么：无。`installed_only=true` 的未安装占位仍返回提示，不读取展示资料、不增加调用量；star 查询故障时维持原 fail-open 行为。
- 升到 2612 时：直接保留仓库约定。JSON 上限 64KiB，严格校验 tries 字符串列表与 cases 的 title、prompt，description/image 可选。拒绝 symlink、越界、绝对路径、空段、反斜杠和控制字符；缺失、过大、非法和上游读取失败都 warning + null。

## 技能图片：带可见性校验的二进制读取

- 类型：新增
- 开关或范围：鉴权和普通详情一致；匿名限 skill 预置组织，登录请求透传用户 Gitea PAT 由 Gitea 判仓库权限。
- 涉及文件：`blade_hub/routers/skills.py`、`blade_hub/showcase.py`。
- 数据：无。
- 砍掉或隐藏了什么：无，原 files 接口不改。
- 升到 2612 时：直接合入。原 `GET /api/skills/{org}/{skill_name}/files/{file_path}` 只返回 UTF-8 文本 JSON，且明确拒绝图片二进制，不能供 img 使用；本次按追加任务新增最小的专用读取路由。
- **BA 接口约定**：`image = "showcase/invoice.png"` → `GET /api/skills/{org}/{skill_name}/showcase/invoice.png`；嵌套目录同理，URL 的 `{path}` 相对 `showcase/`，不要重复加此前缀。返回 `image/png` / `image/jpeg` / `image/webp` / `image/gif`；5MiB 上限同时校验上游声明大小和解码后的真实大小，拒绝 symlink 和越界。
- **鉴权方式**：沿用 BH 登录态 Cookie 或 `Authorization: Bearer <JWT>`（见 `auth/deps.py`），服务端再以对应 Gitea PAT 请求内容；不要把 Gitea token 放进 URL。若 BA 跨域拉取需携带 Bearer，先以现有鉴权 fetch 拿 Blob 再展示；不能给 img 添加 Authorization header。匿名预置图片可直接读取。
- 缓存：登录响应 `Cache-Control: private, no-store`，匿名预置响应 `public, max-age=300`；`Vary: Authorization, Cookie`，`X-Content-Type-Options: nosniff`。

## fork 来源：透传 Gitea 原生 parent

- 类型：新增
- 开关或范围：`SkillSummary` / `SkillDetail` 新增 `forked_from: {id, display_name} | null`。
- 涉及文件：`blade_hub/gitea/service.py`、`blade_hub/models.py`、`web/src/api/types.ts`。
- 数据：无。当前 `fork_skill` 调用 Gitea 原生 `fork_repo`，自动维护 parent；无需新增表、topic 或改 fork 写入逻辑。
- 砍掉或隐藏了什么：无。
- 升到 2612 时：直接合入；来源 ID 剥离 `skill--` 前缀，展示名沿用 parent.description 首行规则。
- 限制：列表响应自带 parent 时直接转换，未带时返回 null，不为来源逐仓库补请求；现有列表 API 没有另一个批量查询 parent 的入口。需要确认来源时用详情（读取单仓库带 parent）。非 fork 或 parent 缺失/已不可用时为 null；历史上若曾以复制或迁移方式建仓且不保留原生 parent，无法追溯，不编造来源。

## T1b 技能详情：只读元数据预览

- 类型：新增
- 开关或范围：`GET /api/skills/{org}/{skill_name}?meta_only=true`；默认 false。BA 详情弹框可用此模式读取元数据，避免预览推高调用量和近 7 天热门。
- 涉及文件：`blade_hub/routers/skills.py`、`tests/test_growth_skills.py`。
- 数据：无数据库新增或迁移。只读模式不写调用量和最近使用记录，仍读取累计调用量；正文返回空字符串，showcase、fork 来源、安装状态和安装量照常返回。即使 `installed_only=true` 且未安装，仍返回 showcase，正文为空。
- 砍掉或隐藏了什么：无。省略参数或显式 false 时保持原行为，包括已安装返回正文、未安装返回占位、star 查询故障 fail-open 三个分支；鉴权和可见性校验不变。
- 升到 2612 时：直接合入 BH；详情预览调用方需显式传 `meta_only=true`，真实技能调用保留默认模式。
- 验证：先补 HTTP 回归测试，修复前 8 failed / 16 passed，修复后 `python -m pytest tests/test_growth_skills.py tests/test_skill_stats.py -q --tb=short` 为 72 passed；`ruff check blade_hub/routers/skills.py tests/test_growth_skills.py` 和 `git diff --check` 通过。SQLite 统计测试已覆盖；PostgreSQL、真实 Gitea/BA 联调未验证。无前端改动，legacy 构建不适用。

## 前移 BH main（BA #4867）

- 主线技能索引按当前用户可见候选集计算排序和分页，实时 Gitea 回退采用相同分数和技能 ID 并列顺序。主题补读和卡片统计回填仅针对索引分页结果。BH Web 搜索维持相关度排序。
- 主线详情及图片沿用现有读权限与管理员回退；匿名组织限制、图片大小限制及缓存规则沿用上述契约。
- 已索引列表只使用现有投影字段，缺少 Gitea parent 时来源为空；详情请求可读取原生 parent。
