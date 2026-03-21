# 实施计划

- [ ] 1. 数据模型变更（models.py）
  - 新增 `SkillType` 枚举（`atomic` / `composite`）
  - `SkillInfo` 新增 `type: SkillType` 和 `context: str | None`
  - `SkillSummary` 新增 `type` 和 `context`
  - `SkillDetail` 新增 `type` 和 `context`
  - `SearchResult` 新增 `type` 和 `context`
  - 新增 `CompositeSkillCreate` 请求模型
  - _需求：需求 2, 3, 4_

- [ ] 2. 配置路径层级调整（config.py）
  - 将 `validate_skill_paths()` 改为 `validate_org_paths()`
  - 路径不再要求以 `skills` 结尾，改为指向 org 根目录
  - 向后兼容：如果路径以 `/skills` 结尾，自动回退到 parent
  - 更新默认值注释和 .env.example
  - _需求：需求 1_

- [ ] 3. metadata.py 支持 COMMAND.md
  - 新增 `COMMAND_FILENAME` 常量
  - 新增 `_has_entry_file()` 和 `_get_entry_file()` 辅助函数
  - `_reconcile_from_disk` 和 `reconcile` 中用 `_has_entry_file` 替换硬编码的 SKILL_FILENAME 检查
  - `ensure_versioned` 支持检测 COMMAND.md
  - `migrate_legacy` 支持 COMMAND.md
  - _需求：需求 1, 2_

- [ ] 4. 解析器变更（parser.py）
  - 新增 `COMMAND_FILENAME` 常量
  - 根据 skill_dir 的父目录名（skills/commands）判断类型
  - 使用对应的入口文件名（SKILL.md/COMMAND.md）
  - 解析 SKILL.md frontmatter 中的 `context` 字段（仅 atomic）
  - 非法 context 值日志警告
  - 互斥校验：同一版本目录中 SKILL.md 和 COMMAND.md 共存则跳过
  - 返回 SkillInfo 时设置 type 和 context
  - _需求：需求 2, 3_

- [ ] 5. registry.py 适配新目录结构
  - `scan_all` 使用 `validate_org_paths()` 获取 org 根目录映射
  - 分别扫描 `skills/` 和 `commands/` 子目录
  - ID 唯一性检查：冲突时日志警告并跳过
  - `org_for_path` 适配：parent 是 skills/commands，grandparent 是 org root
  - `skill_dir_for_id` 适配：先查 skills/ 再查 commands/
  - _需求：需求 1_

- [ ] 6. watcher.py 适配
  - `_find_skill_root` 识别 `skills` 和 `commands` 两种父目录名
  - `ENTRY_FILENAMES` 集合替换硬编码的 `SKILL_FILENAME`
  - `on_any_event` 中所有 SKILL.md 相关检查扩展到 COMMAND.md
  - 父目录名检查从 `"skills"` 扩展到 `("skills", "commands")`
  - _需求：需求 1_

- [ ] 7. API 路由变更（routers/skills.py）
  - `_get_skill_dir` 适配新目录结构（先查 skills/ 再查 commands/）
  - 列表 API 新增 `type` query 参数过滤
  - 列表/搜索/详情返回中传递 `type` 和 `context` 字段
  - 新增 `POST /{org}/{skill_name}/versions/{version}/command` 端点
  - 组合技能上传：构建 COMMAND.md、写入 commands/ 目录、互斥校验
  - 现有 ZIP 上传端点增加互斥校验（commands/ 下不能有同名）
  - 大小限制（复用 max_skill_md_bytes）
  - _需求：需求 2, 4_

- [ ] 8. 搜索引擎适配（search/engine.py）
  - 搜索结果构建时传递 `type` 和 `context` 字段
  - _需求：需求 4_

- [ ] 9. 前端类型定义和 API 客户端（web/src/api/）
  - types.ts：`SkillSummary`、`SkillDetail`、`SearchResult` 新增 `type` 和 `context`
  - client.ts：`fetchSkills` 支持 `type` 过滤参数
  - client.ts：搜索结果映射保留 `type` 和 `context`
  - _需求：需求 4, 5_

- [ ] 10. 前端组件展示（web/src/components/ + pages/）
  - SkillCard.tsx：显示类型标签（组合/原子）和上下文标签（独立上下文）
  - SkillListPage.tsx：新增类型筛选按钮组（全部/原子/组合）
  - SkillListPage.tsx：搜索结果映射保留新字段
  - SkillDetailPage.tsx：头部区域显示类型和上下文标签
  - _需求：需求 5_
