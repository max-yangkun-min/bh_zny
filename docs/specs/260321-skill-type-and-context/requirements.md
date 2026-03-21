# 需求文档：技能类型与上下文设计

## 简介

为 Skill Registry 引入技能类型区分（组合技能 vs 原子技能）和原子技能的上下文控制字段（`context: fork`），支撑 BladeAgent v2 的两层智能体架构。同时调整配置路径层级，使 skills 和 commands 作为同一 org 目录下的兄弟目录。

## 背景

BladeAgent v2 要求：
- 技能分为**组合技能**（相当于 Claude Code 的 Command，纯文本流程编排）和**原子技能**（相当于 Claude Code 的 Skill，包含代码/工具的文件夹）
- 原子技能可标注是否需要独立上下文（`context: fork`），由 Claude Code 原生支持
- 搜索结果需区分技能类型，以便 Agent 决策是展开组合技能的步骤还是直接调用原子技能

## 需求

### 需求 1 - 配置路径层级调整

**用户故事：** 作为系统管理员，我想要将配置路径指向 org 根目录而非 skills 子目录，以便系统自动发现 skills/ 和 commands/ 两类子目录。

#### 验收标准

1. 环境变量 `SKILL_REGISTRY_SKILL_PATHS` 配置的路径不再要求以 `/skills` 结尾，而是指向 org 根目录（如 `./data`）
2. 系统启动时自动检测每个 org 目录下的 `skills/` 和 `commands/` 子目录
3. `skills/` 目录内部结构保持不变：`skills/{skill_name}/versions/{version}/SKILL.md`
4. `commands/` 目录结构与 skills 一致：`commands/{command_name}/versions/{version}/COMMAND.md`
5. 若 org 目录下不存在 `skills/` 或 `commands/`，跳过而不报错
6. 向后兼容：已有的 org 目录只有 `skills/` 子目录时仍正常工作

### 需求 2 - 组合技能的创建与管理

**用户故事：** 作为技能开发者，我想要通过 API 直接提交纯文本内容创建组合技能，以便快速定义流程编排而无需打包 ZIP 文件。

#### 验收标准

1. 系统应提供 `POST /skills/{org}/{skill_name}/versions/{version}` 的 JSON body 方式，接受 `content`（Markdown 文本）和可选的 `name`、`description` 字段来创建组合技能
2. 组合技能在磁盘上存储为单个 `COMMAND.md` 文件（区别于原子技能的 `SKILL.md`），frontmatter 中包含 `name` 和 `description`
3. 组合技能支持与原子技能相同的版本管理（version、release、latest，使用 metadata.json）
4. 组合技能支持通过同一 JSON API 更新内容（编辑已有版本或创建新版本）
5. 组合技能的 `GET` 和 `DELETE` 等操作复用现有 API，无需额外端点
6. 技能类型通过文件名自动判断：存在 `COMMAND.md` 为组合技能，存在 `SKILL.md` 为原子技能
7. 同一技能目录中 `COMMAND.md` 和 `SKILL.md` 互斥，若同时存在则拒绝并报错

### 需求 3 - 原子技能的上下文字段

**用户故事：** 作为技能开发者，我想要在原子技能的 SKILL.md 中标注 `context: fork`，以便 Agent 知道该技能需要在独立上下文中执行。

#### 验收标准

1. 原子技能的 SKILL.md frontmatter 支持可选的 `context` 字段
2. `context` 字段仅接受 `fork` 值或不设置（默认行为，即继承父上下文）
3. 解析 SKILL.md 时，系统应正确提取 `context` 字段并存储在技能信息中
4. 通过 API 获取技能详情时，响应中包含 `context` 字段（值为 `"fork"` 或 `null`）

### 需求 4 - 搜索与列表的类型区分

**用户故事：** 作为 Agent 调用方，我想要在搜索和列表结果中区分组合技能和原子技能，以便决定如何使用每个技能。

#### 验收标准

1. 技能列表 API（`GET /skills`）返回的每个技能包含 `type` 字段，值为 `"composite"` 或 `"atomic"`
2. 搜索 API（`GET /skills/search`）返回的每个结果包含 `type` 字段
3. 技能详情 API 返回的结果包含 `type` 字段
4. 列表 API 支持可选的 `type` query 参数进行过滤（如 `?type=composite` 仅返回组合技能）

### 需求 5 - 前端展示技能类型与上下文

**用户故事：** 作为 Skill Registry 的用户，我想要在技能列表和详情页看到技能类型和上下文标签，以便一目了然地了解技能的性质。

#### 验收标准

1. 技能卡片上显示类型标签：组合技能显示「组合」标签，原子技能显示「原子」标签
2. 原子技能如果设置了 `context: fork`，卡片上额外显示「独立上下文」标签
3. 技能详情页的头部区域显示类型和上下文信息
4. 技能列表页支持按类型筛选（组合/原子/全部）
