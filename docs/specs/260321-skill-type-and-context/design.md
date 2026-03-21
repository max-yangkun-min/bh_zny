# 技术设计：技能类型与上下文

## 架构概览

```mermaid
graph TD
    A[配置路径: org 根目录] --> B[skills/ 子目录]
    A --> C[commands/ 子目录]
    B --> D[原子技能 SKILL.md]
    C --> E[组合技能 COMMAND.md]
    D --> F[SkillInfo + type=atomic + context]
    E --> F[SkillInfo + type=composite]
    F --> G[统一 API /skills]
    F --> H[统一搜索引擎]
    F --> I[前端展示]
```

核心思路：**组合技能和原子技能共用同一套数据模型、API 路由、搜索引擎和前端组件**，通过 `type` 字段区分。**类型由目录位置决定**：在 `skills/` 下的是原子技能，在 `commands/` 下的是组合技能。入口文件名对应为 `SKILL.md` 和 `COMMAND.md`。

### ID 唯一性约束

`skills/foo` 和 `commands/foo` 会映射到同一个 ID `org/foo`。**必须全局唯一**：扫描时若发现同名冲突，日志警告并跳过后注册的那个。上传时若 `skills/` 下已存在同名目录则拒绝在 `commands/` 下创建，反之亦然。

## 需要修改的文件清单

### 后端
| 文件 | 变更 |
|------|------|
| `skill_registry/config.py` | 配置路径改为 org 根目录，兼容旧 `/skills` 结尾格式，新增 `validate_org_paths()` |
| `skill_registry/models.py` | `SkillInfo`、`SkillSummary`、`SkillDetail`、`SearchResult` 新增 `type` 和 `context` 字段 |
| `skill_registry/parser.py` | 支持解析 `COMMAND.md`，提取 `context` 字段，返回 `type` |
| `skill_registry/metadata.py` | `_reconcile_from_disk`、`reconcile`、`ensure_versioned` 支持 `COMMAND.md` |
| `skill_registry/registry.py` | `scan_all` 扫描 `skills/` 和 `commands/`，`org_map` 改为存 org 根目录 |
| `skill_registry/routers/skills.py` | 新增组合技能 JSON 上传端点，列表/搜索/详情返回 `type`/`context`，列表支持 `type` 过滤 |
| `skill_registry/watcher.py` | 监听 `commands/` 目录，识别 `COMMAND.md` 变更 |
| `skill_registry/search/engine.py` | 搜索结果增加 `type`/`context` 字段 |

### 前端
| 文件 | 变更 |
|------|------|
| `web/src/api/types.ts` | `SkillSummary`、`SkillDetail`、`SearchResult` 新增 `type` 和 `context` 字段 |
| `web/src/api/client.ts` | `fetchSkills` 支持 `type` 过滤参数，搜索结果映射保留新字段 |
| `web/src/components/SkillCard.tsx` | 显示类型标签和上下文标签 |
| `web/src/pages/SkillListPage.tsx` | 新增类型筛选按钮组，搜索结果保留 `type`/`context` |
| `web/src/pages/SkillDetailPage.tsx` | 头部区域显示类型和上下文标签 |

## 详细设计

### 1. 配置路径层级调整

**当前**：`skill_paths` 指向 `org_name/skills/`，要求路径以 `skills` 结尾。

**改为**：`skill_paths` 指向 org 根目录（如 `./data`），系统自动检测其下的 `skills/` 和 `commands/` 子目录。

**向后兼容**：如果配置路径以 `/skills` 结尾（旧格式），自动回退到其父目录作为 org 根。

```python
# config.py
def validate_org_paths(self) -> dict[str, Path]:
    """Validate paths and return {org_name: org_root_dir} mapping."""
    result: dict[str, Path] = {}
    for p in self.resolved_skill_paths():
        if not p.exists():
            raise ValueError(f"Path does not exist: {p}")
        # 向后兼容：旧格式以 /skills 结尾，回退到 parent
        if p.name == "skills":
            p = p.parent
        org_name = p.name
        if org_name in result:
            raise ValueError(f"Duplicate organization name '{org_name}': ...")
        result[org_name] = p
    return result
```

默认值 `./data/skills` → 识别出以 `skills` 结尾 → 回退到 `./data` → org_name=`data`。这与旧行为一致（旧的 org_name 也是 `data`，即 `skills` 的 parent name）。

**registry.py 变更**：

```python
# 旧：_org_map: dict[str, Path]  # {org_name: skills_dir}
# 新：
_org_map: dict[str, Path]  # {org_name: org_root_dir}

def scan_all(self):
    org_map = settings.validate_org_paths()
    self._org_map = org_map
    for org_name, org_root in org_map.items():
        # 扫描 skills/（原子技能）
        skills_dir = org_root / "skills"
        if skills_dir.is_dir():
            for child in sorted(skills_dir.iterdir()):
                if child.is_dir() and valid_name(child):
                    info = parse_skill_md(child, org_name)
                    if info and info.id not in self._skills:
                        self._skills[info.id] = info
        # 扫描 commands/（组合技能）
        commands_dir = org_root / "commands"
        if commands_dir.is_dir():
            for child in sorted(commands_dir.iterdir()):
                if child.is_dir() and valid_name(child):
                    info = parse_skill_md(child, org_name)
                    if info:
                        if info.id in self._skills:
                            logger.warning("ID collision: %s already registered, skipping commands/%s", info.id, child.name)
                        else:
                            self._skills[info.id] = info
```

`org_for_path` 适配：skill_dir 的 parent 现在是 `skills/` 或 `commands/`，grandparent 是 org root。

```python
def org_for_path(self, skill_dir: Path) -> str | None:
    with self._lock:
        for org_name, org_root in self._org_map.items():
            if skill_dir.parent.parent == org_root and skill_dir.parent.name in ("skills", "commands"):
                return org_name
    return None
```

`skill_dir_for_id` 适配：

```python
def skill_dir_for_id(self, skill_id: str) -> Path | None:
    parts = skill_id.split("/", 1)
    if len(parts) != 2:
        return None
    org_name, skill_name = parts
    with self._lock:
        org_root = self._org_map.get(org_name)
    if not org_root:
        return None
    # 先查 skills/，再查 commands/
    for subdir in ("skills", "commands"):
        candidate = org_root / subdir / skill_name
        if candidate.is_dir():
            return candidate
    return None
```

### 2. 数据模型变更

```python
# models.py
from enum import Enum

class SkillType(str, Enum):
    ATOMIC = "atomic"
    COMPOSITE = "composite"

class SkillInfo(BaseModel):
    id: str
    name: str
    description: str
    content: str
    path: Path
    version: str | None = None
    created_at: str | None = None
    type: SkillType = SkillType.ATOMIC       # 新增
    context: str | None = None                # 新增，仅 atomic 有效

class SkillSummary(BaseModel):
    id: str
    name: str
    description: str
    created_at: str | None = None
    type: SkillType = SkillType.ATOMIC        # 新增
    context: str | None = None                # 新增

class SkillDetail(BaseModel):
    id: str
    name: str
    description: str
    content: str
    version: str | None = None
    release: str | None = None
    latest: str | None = None
    type: SkillType = SkillType.ATOMIC        # 新增
    context: str | None = None                # 新增

class SearchResult(BaseModel):
    id: str
    name: str
    description: str
    score: float
    type: SkillType = SkillType.ATOMIC        # 新增
    context: str | None = None                # 新增
```

### 3. 解析器变更

`parser.py` 调整核心：

1. 新增常量 `COMMAND_FILENAME = "COMMAND.md"`
2. **类型由父目录位置决定**，而非文件名。`skills/` 下的目录解析为 atomic，`commands/` 下的解析为 composite
3. 对 atomic 技能，额外解析 frontmatter 中的 `context` 字段，非法值日志警告
4. 互斥校验：如果版本目录中同时存在 `SKILL.md` 和 `COMMAND.md`，日志警告并跳过

```python
COMMAND_FILENAME = "COMMAND.md"

def parse_skill_md(skill_dir, org_name, version=None) -> SkillInfo | None:
    # 根据 skill_dir 的父目录判断类型
    parent_name = skill_dir.parent.name
    if parent_name == "commands":
        skill_type = SkillType.COMPOSITE
        entry_filename = COMMAND_FILENAME
    else:
        skill_type = SkillType.ATOMIC
        entry_filename = SKILL_FILENAME

    # ... 定位版本目录 version_dir ...
    target_file = version_dir / entry_filename

    # 互斥校验
    other_file = version_dir / (COMMAND_FILENAME if skill_type == SkillType.ATOMIC else SKILL_FILENAME)
    if other_file.exists() and target_file.exists():
        logger.warning("Both SKILL.md and COMMAND.md in %s, skipping", version_dir)
        return None

    if not target_file.exists():
        return None

    # 解析 frontmatter...
    context = None
    if skill_type == SkillType.ATOMIC and isinstance(fm, dict):
        raw_context = fm.get("context")
        if raw_context == "fork":
            context = "fork"
        elif raw_context is not None:
            logger.warning("Invalid context value '%s' in %s, ignoring", raw_context, target_file)

    return SkillInfo(..., type=skill_type, context=context)
```

### 4. metadata.py 变更

`_reconcile_from_disk`、`reconcile`、`ensure_versioned` 中硬编码的 `SKILL_FILENAME` 改为检测两种文件：

```python
COMMAND_FILENAME = "COMMAND.md"

def _has_entry_file(dir_path: Path) -> bool:
    """Check if directory contains SKILL.md or COMMAND.md."""
    return (dir_path / SKILL_FILENAME).exists() or (dir_path / COMMAND_FILENAME).exists()

def _get_entry_file(dir_path: Path) -> Path | None:
    """Get the entry file (SKILL.md or COMMAND.md) from a directory."""
    for name in (SKILL_FILENAME, COMMAND_FILENAME):
        f = dir_path / name
        if f.exists():
            return f
    return None
```

替换所有 `(child / SKILL_FILENAME).exists()` 为 `_has_entry_file(child)`。
替换 mtime 获取中的 `(child / SKILL_FILENAME).stat()` 为 `_get_entry_file(child).stat()`。

`migrate_legacy` 也需支持：根目录有 `COMMAND.md` 但没有 `SKILL.md` 的情况。

`ensure_versioned` 调整：
```python
def ensure_versioned(skill_dir: Path) -> SkillMetadata | None:
    versions_dir = skill_dir / VERSIONS_DIR
    if versions_dir.is_dir():
        return reconcile(skill_dir)
    # 检查两种入口文件
    for filename in (SKILL_FILENAME, COMMAND_FILENAME):
        if (skill_dir / filename).exists():
            return migrate_legacy(skill_dir)
    return None
```

### 5. API 路由变更

#### 5.1 组合技能的 JSON 上传

新增独立端点 `POST /{org}/{skill_name}/versions/{version}/command`：

```python
class CompositeSkillCreate(BaseModel):
    content: str
    name: str | None = None
    description: str | None = None
    changelog: str | None = None

@router.post("/{org}/{skill_name}/versions/{version}/command",
             response_model=UploadResponse,
             dependencies=[Depends(_require_api_key)])
async def upload_composite_version(
    org: str, skill_name: str, version: str,
    body: CompositeSkillCreate,
    overwrite: bool = Query(False),
):
    """创建/更新组合技能版本（纯文本）"""
    skill_id = f"{org}/{skill_name}"
    org_root = registry.org_map.get(org)

    # 互斥校验：skills/ 下不能有同名目录
    if (org_root / "skills" / skill_name).is_dir():
        raise HTTPException(409, detail=f"Atomic skill '{skill_id}' already exists")

    command_dir = org_root / "commands" / skill_name
    version_dir = command_dir / "versions" / version

    # 构建 COMMAND.md（frontmatter + content）
    frontmatter = {}
    if body.name:
        frontmatter["name"] = body.name
    if body.description:
        frontmatter["description"] = body.description
    md_content = "---\n" + yaml.dump(frontmatter) + "---\n\n" + body.content

    # 写入文件，更新 metadata，reload
    ...
```

现有 ZIP 上传端点（`POST /{org}/{skill_name}/versions/{version}`）也增加互斥校验：如果 `commands/` 下已存在同名目录，拒绝上传。

#### 5.2 列表和搜索增加 type

```python
@router.get("", response_model=SkillListResponse)
async def list_skills(
    offset: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=1000),
    org: str | None = Query(None),
    type: str | None = Query(None),  # 新增：composite / atomic
):
    skills = registry.all_skills()
    if org:
        skills = [s for s in skills if s.id.startswith(org + "/")]
    if type:
        skills = [s for s in skills if s.type == type]
    ...
    summaries = [
        SkillSummary(
            id=s.id, name=s.name, description=s.description,
            created_at=s.created_at, type=s.type, context=s.context,
        )
        for s in page
    ]
```

详情和版本端点也返回 `type` 和 `context`。

#### 5.3 `_get_skill_dir` 适配

```python
def _get_skill_dir(org: str, skill_name: str) -> Path:
    _validate_path_component(org, "org")
    _validate_path_component(skill_name, "skill_name")
    org_root = registry.org_map.get(org)
    if not org_root:
        raise HTTPException(status_code=404, detail=f"Organization not found: {org}")
    # 先查 skills/，再查 commands/
    for subdir in ("skills", "commands"):
        candidate = org_root / subdir / skill_name
        if candidate.is_dir():
            return candidate
    # 默认返回 skills/ 路径（用于新建原子技能场景）
    return org_root / "skills" / skill_name
```

### 6. watcher.py 变更

1. `_find_skill_root` 改为识别 `skills` 和 `commands` 两种父目录名
2. `on_any_event` 增加对 `COMMAND.md` 的处理，逻辑与 `SKILL.md` 一致
3. 监听路径改为 org 根目录（已随 config 改变自动生效）

```python
ENTRY_FILENAMES = {"SKILL.md", "COMMAND.md"}
SKILL_PARENT_DIRS = {"skills", "commands"}

def _find_skill_root(path: Path) -> Path | None:
    current = path
    while current.parent != current:
        if current.parent.name in SKILL_PARENT_DIRS:
            return current
        current = current.parent
    return None
```

`on_any_event` 中 `path.name == SKILL_FILENAME` 的检查改为 `path.name in ENTRY_FILENAMES`。
`path.parent.name == "skills"` 的检查改为 `path.parent.name in SKILL_PARENT_DIRS`。

### 7. 搜索引擎变更

`SearchResult` 模型已增加 `type` 和 `context` 字段。搜索引擎在构建结果时从 `SkillInfo` 传递这两个字段。

`search/engine.py` 的 `search()` 方法返回结果时：
```python
SearchResult(
    id=skill.id, name=skill.name, description=skill.description,
    score=score, type=skill.type, context=skill.context,
)
```

### 8. 前端变更

#### 8.1 TypeScript 类型

```typescript
type SkillType = "atomic" | "composite";

interface SkillSummary {
  id: string;
  name: string;
  description: string;
  created_at?: string | null;
  type: SkillType;           // 新增
  context?: string | null;    // 新增
}

// SkillDetail, SearchResult 同理增加 type 和 context
```

#### 8.2 SkillCard 标签

在 org 标签旁新增类型标签：
- 组合技能：`bg-purple-500/20 text-purple-300`，显示「组合」
- 原子技能：`bg-cyan-500/20 text-cyan-300`，显示「原子」
- context=fork 时：额外显示 `bg-amber-500/20 text-amber-300`「独立上下文」标签

#### 8.3 SkillListPage 类型筛选与搜索映射

在 org 筛选栏旁新增一组类型筛选按钮：「全部 | 原子 | 组合」

**搜索结果映射修复**：当前 `searchSkills()` 的结果被压成 `{id, name, description}`，丢失了 `type` 和 `context`。需要保留这两个字段：

```typescript
setSearchResults(
  res.results.map((r) => ({
    id: r.id, name: r.name, description: r.description,
    type: r.type, context: r.context,  // 保留新字段
  }))
);
```

#### 8.4 SkillDetailPage 头部

在 org 标签和名称之间插入类型标签，context=fork 时在版本标签后显示「独立上下文」标签。

## Codex 审查发现的问题及修复

| 问题 | 修复 |
|------|------|
| skills/ 和 commands/ 同名 ID 冲突 | 扫描时 ID 唯一约束 + 上传时互斥校验 |
| 跨版本混合 SKILL.md/COMMAND.md | 类型由目录位置（skills/ vs commands/）决定，不是文件名 |
| 配置迁移回归（`./data/skills` 会变成 `skills/skills`） | 兼容旧格式：路径以 `/skills` 结尾时自动回退到 parent |
| 非法 context 值静默丢弃 | 日志 warning 警告非法值 |
| 前端搜索结果映射丢失 type/context | 搜索映射保留新字段 |

## 测试策略

1. **单元测试**：`parser.py` 解析 COMMAND.md、context 字段、互斥校验
2. **集成测试**：API 层面创建组合技能、按类型过滤列表、搜索返回 type
3. **手动测试**：前端标签展示、筛选交互

## 安全考虑

1. 组合技能 JSON 上传的 `content` 字段需要大小限制（复用 `max_skill_md_bytes`）
2. 路径校验同样适用于 commands/ 目录（防止目录穿越）
3. 组合技能不包含可执行代码（无 MCP 工具），降低安全风险
