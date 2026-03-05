# skills/**/tools.py 工具参数审计报告

## 已修复的问题

### 1. Literal 枚举类型修正 (代码直接改)

| 文件 | 工具函数 | 参数 | 修改 |
|------|---------|------|------|
| situation-acquisition | `get_unit_positions` | `side` | `str` -> `Literal["friendly", "enemy", "both"]` |
| geographic-situation-rendering | `render_unit_deployment_layer` | `side` | 同上 |
| enemy-analysis | `analyze_enemy_system` | `system_type` | `str` -> `Literal["command", "firepower", "info", "logistics", "protection"]` |

### 2. 数值范围约束 (代码直接改)

| 文件 | 工具函数 | 参数 | 修改 |
|------|---------|------|------|
| fire-support-planning | `calculate_required_ammunition` | `desired_pk` | 添加 `Annotated[float, "取值范围 (0, 1)"]` |

### 3. Bug 修复

| 文件 | 行号 | 问题 | 修复 |
|------|------|------|------|
| geographic-situation-rendering | 339 | `render_composite_situation_map` 中 `else layers_data` 引用未定义变量 | 改为 `else layers_json` |

### 4. 重复代码消除

| 文件 | 问题 | 修复 |
|------|------|------|
| force-movement-planning | `_haversine` 定义了两次 (line 30 和 line 48) | 删除第二个定义 |
| logistics-support-planning | `haversine` 在两个函数内各定义了一次, 与模块级 `_haversine` 重复 | 删除两个局部定义, 改为调用 `_haversine` |

### 5. 文件级去重

以下别名目录的 tools.py 已清空 (仅保留注释指向规范位置), SKILL.md 保留用于技能发现:

| 别名目录 | 规范位置 |
|----------|---------|
| `battlefield-situation-acquisition/` | `situation-acquisition/tools.py` |
| `threat-situation-analysis/` | `enemy-analysis/tools.py` |
| `operational-environment-analysis/` | `environment-analysis/tools.py` |

### 6. JSON 参数 docstring (所有需要 json.loads 的参数均已补充 schema)

| 文件 | 工具数 |
|------|--------|
| `fire-support-planning/tools.py` | 5 |
| `enemy-analysis/tools.py` | 5 |
| `force-movement-planning/tools.py` | 1 |
| `wargame-simulation-analysis/tools.py` | 6 |
| `plan-evaluation-scoring/tools.py` | 8 |
| `communications-frequency-planning/tools.py` | 2 |
| `course-of-action-modeling/tools.py` | 1 |
| `dynamic-situation-response/tools.py` | 5 |
| `environment-analysis/tools.py` | 1 |
| `force-synchronization-coordination/tools.py` | 5 |
| `friendly-force-assessment/tools.py` | 8 |
| `logistics-support-planning/tools.py` | 8 |
| `mission-effect-assessment/tools.py` | 4 |
| `operations-order-management/tools.py` | 4 |
| `operations-plan-integration/tools.py` | 8 |
| `plan-comparison-ranking/tools.py` | 2 |
| `plan-resource-allocation/tools.py` | 2 |
| `realtime-situation-monitoring/tools.py` | 7 |

### 无需修改的文件

- `command-decision-support/tools.py` -- 空文件, 仅 import
- `mission-task-analysis/tools.py` -- 仅 `query_adjacent_forces(area: str)`, 无 JSON 参数
- `situation-acquisition/tools.py` -- 无 JSON 参数 (已有 Literal 约束)
- `task-understanding/tools.py` -- 无 JSON 参数
- `geographic-situation-rendering/tools.py` -- JSON 参数已有充分 docstring (前次处理)

---

## 遗留问题 (不影响执行, 暂不处理)

### A. 预存在的 linter warning

所有 tools.py 普遍存在, 均为 warning 不影响运行:
- `E401`: `import json, sys` 应拆分为两行
- `F401`: 未使用的 import (如 `json`, `load_fixture`, `uuid`)
- `F841`: 赋值后未使用的局部变量

### B. 可选的额外 Literal 约束

以下参数可考虑未来用 Literal 进一步约束:
- `operations-order-management`: `comm_channel` ("wired", "wireless", "datalink")
- `realtime-situation-monitoring`: `urgency` ("critical", "high", "medium", "low")
- `plan-resource-allocation`: `desired_pk` / `pk_single` 的 [0,1] 约束
