---
name: 计划综合集成
description: 实施作战计划综合集成与协同验证，包括多计划间时空冲突自动检测与分类消解、最终同步矩阵构建与一致性验证、全局综合态势图生成与GIS渲染
summary: 计划综合集成与协同验证(detect_spacetime_conflicts/resolve_time_conflicts/build_final_sync_matrix/generate_situation_map等)
---

# 计划综合集成

## 概述

计划综合集成是作战筹划流程的收官阶段，负责将各分计划（兵力行动计划、火力计划、空中支援计划、电子战计划、后勤保障计划等）整合为一体化的作战计划，消除各分计划之间的时空冲突，构建统一的同步矩阵，生成全局态势图，并最终拟制正式作战命令文书。计划综合集成的质量直接决定各参战力量能否在统一的时空框架下协调一致地行动，是从"方案设计"到"命令下达"的最后关键环节。

本技能包含5个子技能，按照"冲突检测 -> 冲突消解 -> 同步矩阵构建 -> 态势图生成 -> 命令文书拟制"的逻辑链路执行。其中3个子技能主要依赖工具执行（conflict-detection使用`detect_spacetime_conflicts`/`classify_conflicts`，sync-matrix使用`build_final_sync_matrix`/`validate_sync_matrix`，situation-map使用`generate_situation_map`/`render_gis_global_situation`），1个子技能为Agent+Tool协作（conflict-resolution使用`resolve_time_conflicts`/`resolve_space_conflicts`），1个子技能为纯Agent推理（order-drafting）。

计划综合集成与其他技能的关系：向上承接"方案资源分配""火力支援计划""部队机动计划""通信频率规划""后勤保障计划"等各专项计划的成果，向下输出正式作战命令和协同命令，是整个作战筹划流程链条中的最终集成节点。

## 子技能一览

| # | 子技能 | 详细文件 | 执行方式 | 使用工具 | 核心产出 |
|---|--------|----------|----------|----------|----------|
| 1 | 时空冲突检测 | [conflict-detection.md](conflict-detection.md) | Tool | detect_spacetime_conflicts, classify_conflicts | 冲突检测报告、冲突分类清单、高危冲突清单 |
| 2 | 时空冲突消解 | [conflict-resolution.md](conflict-resolution.md) | Agent + Tool | resolve_time_conflicts, resolve_space_conflicts | 时间/空间调整方案、协调指令、消解验证报告 |
| 3 | 同步矩阵构建 | [sync-matrix.md](sync-matrix.md) | Tool | build_final_sync_matrix, validate_sync_matrix | 最终同步矩阵、验证报告、关键协同节点清单 |
| 4 | 全局态势图生成 | [situation-map.md](situation-map.md) | Tool | generate_situation_map, render_gis_global_situation | 态势图数据集、GIS可视化态势图 |
| 5 | 作战命令拟制 | [order-drafting.md](order-drafting.md) | Agent | 无 | 正式作战命令文书、协同命令文书、附件清单 |

## 执行流程

### 依赖关系图

```
conflict-detection ──→ conflict-resolution ──→ sync-matrix ──→ order-drafting
                                │                                    ↑
                                └──→ situation-map ─────────────────┘
```

- `conflict-detection` 是所有后续子技能的前置条件，必须首先执行以识别各分计划间的冲突
- `conflict-resolution` 依赖冲突检测结果，对冲突逐一消解
- `sync-matrix` 依赖冲突消解后的调整方案，构建最终同步矩阵
- `situation-map` 依赖冲突消解后的空间要素数据，可与sync-matrix并行执行
- `order-drafting` 作为最终成果输出，需等待sync-matrix和situation-map均完成

### 标准执行步骤

**第一步：时空冲突检测（conflict-detection）**
将所有分计划的时间窗口和空间区域统一为标准化数据格式，调用`detect_spacetime_conflicts`进行全量交叉比对，再调用`classify_conflicts`对检出冲突按类型和严重程度分类定级。检测结果为后续消解提供明确的处理对象和优先级。

**第二步：时空冲突消解（conflict-resolution）**
针对时间维度冲突调用`resolve_time_conflicts`计算最优调整方案，针对空间维度冲突调用`resolve_space_conflicts`计算分界调整方案。Agent综合审查工具计算结果后确定最终协调措施，并对消解后的计划进行再次冲突检测验证，确认所有冲突已消除。

**第三步（并行）：同步矩阵构建 + 态势图生成**
- 路径A：sync-matrix —— 调用`build_final_sync_matrix`将各参战力量行动汇编为同步矩阵，调用`validate_sync_matrix`进行多维度验证
- 路径B：situation-map —— 调用`generate_situation_map`构建全要素态势图数据集，调用`render_gis_global_situation`进行GIS渲染

两条路径均依赖冲突消解后的计划数据，可同步推进。

**第四步：作战命令拟制（order-drafting）**
Agent综合完整作战计划、同步矩阵和态势图，按军事文书格式规范撰写正式作战命令和协同命令，确保文书内容准确、格式规范，可直接供指挥员签发下达。

## 报告汇总模板

### 格式模板

# 计划综合集成报告

## 一、时空冲突检测

共检测[冲突数量]处时空冲突，涉及[计划对数量]对分计划交叉。按类型分：友军误伤风险[数量]处、航路交叉[数量]处、火力覆盖重叠[数量]处、电磁频谱互扰[数量]处。按严重程度分：致命[数量]处、严重[数量]处、一般[数量]处。

高危冲突清单：
1. [冲突编号]：[涉及计划A]与[涉及计划B]在[时空区域描述]存在[冲突类型]，严重程度[等级]
2. [同上格式]

## 二、冲突消解

时间冲突消解：[数量]处时间冲突已全部消解。[冲突A]调整方案为[调整描述]，调整幅度[幅度]。

空间冲突消解：[数量]处空间冲突已全部消解。[冲突B]调整方案为[调整描述]。

消解验证：经再次冲突检测，确认全部[原冲突总数]处冲突已完全消除，无新增冲突。

## 三、同步矩阵

最终同步矩阵覆盖[力量数量]个参战力量 × [阶段数量]个作战阶段。关键协同节点[数量]个。

同步矩阵验证结果：逻辑一致性[结果]、依赖关系[结果]、完整性[结果]。发现问题[数量]处，已全部修正。

## 四、全局态势图

态势图数据集包含[图层数量]个图层：[图层列表]。GIS渲染视口范围[经纬度范围]，比例尺[比例尺]。关键要素标绘完整性检查[结果]。

## 五、作战命令

正式作战命令文书编号[编号]，包含[要素数量]项命令要素。协同命令文书[数量]份。附件清单：[附件列表]。

---

### 报告示例

# 计划综合集成报告

## 一、时空冲突检测

共检测5处时空冲突，涉及4对分计划交叉。按类型分：友军误伤风险2处、火力覆盖重叠2处、电磁频谱互扰1处。按严重程度分：致命1处、严重2处、一般2处。

高危冲突清单：
1. CF-001（致命）：炮兵302团延伸射击与第195旅主攻群通过出发线在41.82°N/123.38°E区域存在友军误伤风险
2. CF-002（严重）：火箭炮营齐射覆盖区与主攻群前锋在41.80°N/123.39°E区域存在火力覆盖重叠

## 二、冲突消解

时间冲突消解：3处时间冲突已全部消解。CF-001炮兵延伸射击提前3分钟结束；CF-002火箭炮齐射前移至H-5min；CF-003助攻群佯攻推迟10分钟。

空间冲突消解：1处空间冲突已消解。CF-005空军航线调整为3500-4500m，防空射击上限3000m。

电磁冲突消解：1处电磁冲突已消解。CF-004指挥网频率更换为61.375MHz。

消解验证：全部5处冲突已完全消除，无新增冲突。

## 三、同步矩阵

最终同步矩阵覆盖6个参战力量 × 4个作战阶段。关键协同节点8个。验证结果全部通过。

## 四、全局态势图

态势图数据集包含5个图层，共105个地理要素。GIS渲染视口41.65°N-41.95°N/123.15°E-123.50°E，比例尺1:50000。完整性检查通过。

## 五、作战命令

正式作战命令文书编号OP-CMD-2024-0315-001，包含7项命令要素。协同命令2份。附件5份。
