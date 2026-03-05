---
name: 力量同步协调
description: 设计多兵种力量同步协调方案，包括时间同步矩阵构建与冲突检测、作战区域划分与边界定义、火力目标分配与安全距离计算等多维协同措施
summary: 多兵种同步协调(时间/空间/火力/信息)(build_sync_matrix/detect_timing_conflicts/assign_fire_targets等)
---

# 力量同步协调

## 概述

力量同步协调是作战筹划流程中"协同设计"阶段的核心技能，负责在多套方案构建完成后，从时间、空间、火力和信息四个维度系统设计各参战力量之间的协同方案。同步协调的质量直接决定各兵种力量能否在统一的作战节奏下形成有效合力，是从"分计划汇编"到"一体化联合行动"的关键转化环节。

本技能包含4个子技能，其中time-coordination和fire-coordination采用Tool直接执行（调用`build_sync_matrix`/`detect_timing_conflicts`和`assign_fire_targets`/`calculate_safe_distances`），space-coordination采用Agent+Tool协作（调用`define_area_boundaries`），info-coordination采用Agent直接推理。执行模式为严格串行链：时间协同 → 空间协同 → 火力协同 → 信息协同，每个维度的协同设计依赖前序维度的产出。上游依赖方案资源分配（各编组任务区分、火力规划、信息作战方案）的全部产出；下游产出将直接输入计划综合集成技能，作为各分计划整合的协同基础。

## 子技能一览

| # | 子技能 | 详细文件 | 执行方式 | 使用工具 | 核心产出 |
|---|--------|----------|----------|----------|----------|
| 1 | 时间协同 (time-coordination) | [time-coordination.md](time-coordination.md) | Tool | `build_sync_matrix`、`detect_timing_conflicts` | 行动同步矩阵、时间冲突检测报告、时序调整方案 |
| 2 | 空间协同 (space-coordination) | [space-coordination.md](space-coordination.md) | Agent + Tool | `define_area_boundaries` | 作战区域划分方案、空间协调措施清单 |
| 3 | 火力协同 (fire-coordination) | [fire-coordination.md](fire-coordination.md) | Tool | `assign_fire_targets`、`calculate_safe_distances` | 火力目标分配表、安全距离计算结果 |
| 4 | 信息协同 (info-coordination) | [info-coordination.md](info-coordination.md) | Agent | 无（纯推理） | 情报共享机制、态势通报计划、通信联络计划 |

## 执行流程

### 依赖关系图

```
time-coordination ──→ space-coordination ──→ fire-coordination ──→ info-coordination
```

- 四个子技能严格串行执行，后者依赖前者的产出
- `time-coordination` 以各编组任务区分表和行动时间节点为输入，产出同步矩阵作为后续协同的时间基准
- `space-coordination` 依赖同步矩阵中的时间约束，设计各力量作战区域和协调线
- `fire-coordination` 依赖区域划分结果，在空间约束下进行目标分配和安全距离计算
- `info-coordination` 依赖前三维协同的全部产出，设计信息保障方案

### 标准执行步骤

1. **第一步：时间协同**。调用`build_sync_matrix`工具输入各参战力量行动时间节点数据，构建"力量×时间轴"行动同步矩阵；调用`detect_timing_conflicts`工具对同步矩阵进行冲突检测，输出冲突清单和调整建议；Agent审核调整建议并确认最终时序方案。

2. **第二步：空间协同**。调用`define_area_boundaries`工具输入各力量作战地域需求和地形数据，计算区域边界和缓冲区；Agent基于Tool输出设计火力分界线、协调线、限制线等空间协调措施，校验区域覆盖完整性。

3. **第三步：火力协同**。调用`assign_fire_targets`工具执行目标-火力单元最优匹配计算；调用`calculate_safe_distances`工具计算安全距离和约束条件；Agent综合审核分配合理性和安全约束可执行性，对不满足要求的射击任务提出调整方案。

4. **第四步：信息协同**。Agent设计情报共享机制、态势通报计划和通信联络计划，包括正常与降级条件下的信息保障方案。

5. **第五步：汇总产出**。整合四个维度协同成果，生成力量同步协调综合报告。

## 报告汇总模板

### 格式模板

# 力量同步协调报告

## 一、时间协同

行动同步矩阵覆盖[力量数量]个参战力量、[阶段数量]个作战阶段。矩阵以[时间起点]为H时，时间轴分辨率为[分辨率]分钟。

冲突检测共发现[冲突数量]处时间冲突。经时序调整，全部冲突已消解，调整后同步矩阵版本为[版本号]。

## 二、空间协同

作战区域划分为[区域数量]个责任区域。空间协调措施共设[措施数量]项。空间覆盖完整性检查：[结果]。

## 三、火力协同

火力目标分配涉及[火力单元数量]个火力单元、[目标数量]个目标。安全距离计算结果：[满足数量]项满足，[不满足数量]项需调整。

## 四、信息协同

情报共享机制：[渠道数量]条渠道。态势通报计划：[层级数量]级。通信联络计划：降级预案覆盖[场景数量]种故障场景。

## 五、综合协同评估

四维协同方案整体评价：[评价]。

---

### 报告示例

# 力量同步协调报告

## 一、时间协同

行动同步矩阵覆盖6个参战力量、4个作战阶段。矩阵以2024-03-15T06:00为H时，时间轴分辨率为15分钟。冲突检测共发现4处时间冲突，全部消解。版本V2.1。

## 二、空间协同

作战区域划分为3个责任区域。空间协调措施共设5项（FSCL、PL-ALPHA、PL-BRAVO、RFL、ACA-1）。覆盖完整性检查通过。

## 三、火力协同

火力目标分配涉及4个火力单元、12个目标。14项射击任务中12项满足安全距离要求，2项经调整后满足。

## 四、信息协同

3条共享渠道，3级通报体系，4种降级预案。

## 五、综合协同评估

四维协同方案整体评价：良好。各维度内部一致性通过，跨维度协调无矛盾。
