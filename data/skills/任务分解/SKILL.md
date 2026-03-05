---
name: 任务分解
description: 将上级赋予的总体作战任务按照时间阶段、空间方向和职能领域三个维度进行系统分解，构建三层级任务树结构，明确子任务之间的依赖关系与执行顺序
summary: 按时间-空间-职能三维度分解任务，构建三层级任务树与关键路径（纯Agent推理，无工具）
---

# 任务分解

## 目的

将上级赋予的总体作战任务按照时间阶段、空间方向和职能领域三个维度进行系统分解，构建三层级任务树结构（总体任务 - 阶段任务 - 具体子任务）。通过自顶向下的逐层细化，将宏观作战目标转化为可分配、可执行、可检验的子任务集合，并明确子任务之间的依赖关系与执行顺序，为后续优先级排序和时间规划提供结构化基础。

## 前置条件

- 已完成上级命令解析（command-parsing），获得结构化6W要素
- 已掌握我方参战力量基本编成信息（兵种构成、能力特点）
- 已获取作战区域基本地理特征和初步态势概况

## 输入

| 输入 | 来源 | 说明 |
|------|------|------|
| 上级命令结构化要素 | command-parsing产出 | SMEAC解析结果和6W要素清单，特别是任务(What)和执行(How)部分 |
| 参战力量编成信息 | 编制数据库 | 各下属单位番号、兵种类型、人员装备实力、作战能力特点 |
| 作战区域特征 | 态势获取阶段 | 地形要点、主要交通线、关键地物等影响任务划分的地理因素 |

## 工作流步骤

### 步骤 1: 确定分解维度与框架

Agent 分析总体任务的性质（进攻/防御/支援/特种作战等），确定适用的分解维度组合：

**时间维度（阶段划分）：**
- 根据作战性质确定典型阶段序列。以进攻战斗为例：战斗准备阶段 -> 火力准备阶段 -> 突破阶段 -> 纵深战斗阶段 -> 巩固阶段
- 每个阶段需有明确的开始条件、结束条件和预估持续时间

**空间维度（方向划分）：**
- 依据地形特征和敌情分布，划分主攻方向、助攻方向、牵制方向
- 考虑纵深梯次配置：第一梯队、第二梯队、预备队

**职能维度（领域划分）：**
- 地面突击、火力打击、防空掩护、电子对抗、工程保障、后勤保障、通信保障等
- 各职能领域在不同阶段的任务重点有所不同

### 步骤 2: 构建三层级任务树

Agent 按照确定的维度框架，自顶向下逐层分解：

**第一层（L0）—— 总体任务：** 直接来源于上级命令的任务陈述，是整个任务树的根节点。

**第二层（L1）—— 阶段任务：** 将总体任务按时间阶段拆分。每个阶段任务需描述：该阶段的作战目标、参与力量、起止条件。

**第三层（L2）—— 具体子任务：** 将每个阶段任务按空间方向和职能领域进一步细化。每个子任务需描述：具体行动内容、执行单位、前置条件、完成标准。

任务节点标准Schema：
```json
{
  "task_id": "T-1-2-3",
  "name": "子任务名称",
  "level": 2,
  "parent_id": "T-1-2",
  "type": "assault|support|maneuver|fire|defense|logistics|c2",
  "description": "具体行动描述",
  "assigned_unit": "执行单位",
  "dependencies": ["T-1-2-1", "T-1-2-2"],
  "dependency_type": "sequential|parallel|conditional",
  "start_condition": "触发条件描述",
  "completion_criteria": "完成标准描述",
  "estimated_duration_hours": 4,
  "priority_hint": "main|secondary|shaping"
}
```

### 步骤 3: 依赖关系分析

Agent 对所有子任务之间的逻辑关系进行系统梳理，标注三种依赖类型：

- **顺序依赖（sequential）**: A任务必须在B任务之前完成。例如：火力准备必须在步兵冲击之前完成
- **并行关系（parallel）**: A任务和B任务可同时执行，互不阻塞。例如：主攻方向突击与助攻方向牵制可同步实施
- **条件依赖（conditional）**: B任务是否启动取决于A任务的执行结果。例如：预备队投入取决于主攻方向是否突破成功

Agent 需识别关键路径——即决定整个任务完成时间的最长依赖链路，关键路径上的任何延迟都将直接影响总体任务完成时限。

## 产出规范

### 数据产出

#### 数据格式

```json
{
  "mission_id": "MSN-2024-0316-001",
  "overall_mission": "突破敌第3机步旅防御前沿，夺控103高地",
  "decomposition_dimensions": ["temporal", "spatial", "functional"],
  "task_tree": [
    {
      "task_id": "T-0",
      "name": "突破敌防御夺控103高地",
      "level": 0,
      "parent_id": null,
      "type": "assault",
      "description": "第195旅对敌第3机步旅防御前沿发起进攻，突破后夺控103高地",
      "assigned_unit": "第195旅",
      "dependencies": [],
      "completion_criteria": "103高地被我控制，敌被歼1个营以上"
    },
    {
      "task_id": "T-1",
      "name": "战斗准备",
      "level": 1,
      "parent_id": "T-0",
      "type": "support",
      "description": "完成进攻前各项准备工作",
      "assigned_unit": "全旅",
      "dependencies": [],
      "dependency_type": "sequential",
      "start_condition": "接到上级命令",
      "completion_criteria": "各部队进入进攻出发阵地，弹药补给到位",
      "estimated_duration_hours": 8
    },
    {
      "task_id": "T-2",
      "name": "火力准备",
      "level": 1,
      "parent_id": "T-0",
      "type": "fire",
      "description": "对敌前沿阵地和纵深目标实施火力打击",
      "assigned_unit": "炮兵群",
      "dependencies": ["T-1"],
      "dependency_type": "sequential",
      "start_condition": "H时",
      "completion_criteria": "敌前沿工事破坏率达60%以上",
      "estimated_duration_hours": 0.5
    },
    {
      "task_id": "T-3",
      "name": "正面突破",
      "level": 1,
      "parent_id": "T-0",
      "type": "assault",
      "description": "突破敌前沿防御，向纵深发展",
      "assigned_unit": "第1营(主攻)、第3营(助攻)",
      "dependencies": ["T-2"],
      "dependency_type": "sequential",
      "start_condition": "火力准备结束，徐进弹幕开始",
      "completion_criteria": "突破敌前沿阵地，前进至PL-1线",
      "estimated_duration_hours": 3
    },
    {
      "task_id": "T-3-1",
      "name": "主攻方向突击",
      "level": 2,
      "parent_id": "T-3",
      "type": "assault",
      "description": "第1营沿公路轴线对敌前沿主阵地实施突击",
      "assigned_unit": "第1营",
      "dependencies": ["T-2"],
      "dependency_type": "sequential",
      "start_condition": "火力延伸射击开始",
      "completion_criteria": "夺控敌前沿主阵地，打开突破口宽度不少于800米",
      "estimated_duration_hours": 2
    },
    {
      "task_id": "T-3-2",
      "name": "助攻方向牵制",
      "level": 2,
      "parent_id": "T-3",
      "type": "assault",
      "description": "第3营在右翼对敌xx阵地实施助攻，牵制守敌",
      "assigned_unit": "第3营",
      "dependencies": ["T-2"],
      "dependency_type": "parallel",
      "start_condition": "与主攻同时发起",
      "completion_criteria": "牵制敌至少1个连兵力，使其无法向主攻方向增援",
      "estimated_duration_hours": 3
    },
    {
      "task_id": "T-3-3",
      "name": "火力支援与压制",
      "level": 2,
      "parent_id": "T-3",
      "type": "fire",
      "description": "炮兵群对突击方向实施伴随火力支援，压制敌纵深火力点",
      "assigned_unit": "炮兵群",
      "dependencies": ["T-2"],
      "dependency_type": "parallel",
      "start_condition": "步兵冲击发起",
      "completion_criteria": "敌纵深火力点被有效压制",
      "estimated_duration_hours": 3
    },
    {
      "task_id": "T-4",
      "name": "纵深夺控",
      "level": 1,
      "parent_id": "T-0",
      "type": "assault",
      "description": "向纵深发展进攻，夺控103高地",
      "assigned_unit": "第1营+预备队",
      "dependencies": ["T-3"],
      "dependency_type": "sequential",
      "start_condition": "突破敌前沿阵地，通过PL-1线",
      "completion_criteria": "夺控103高地并建立防御",
      "estimated_duration_hours": 3
    }
  ],
  "critical_path": ["T-1", "T-2", "T-3-1", "T-4"],
  "critical_path_duration_hours": 14.5,
  "dependency_summary": {
    "sequential_count": 5,
    "parallel_count": 3,
    "conditional_count": 0
  }
}
```

#### 数据示例

```json
{
  "mission_id": "MSN-2024-0316-001",
  "overall_mission": "突破敌第3机步旅防御前沿，夺控103高地",
  "task_tree": [
    {"task_id": "T-0", "name": "突破敌防御夺控103高地", "level": 0, "children": ["T-1","T-2","T-3","T-4"]},
    {"task_id": "T-1", "name": "战斗准备", "level": 1, "estimated_duration_hours": 8},
    {"task_id": "T-2", "name": "火力准备", "level": 1, "estimated_duration_hours": 0.5},
    {"task_id": "T-3", "name": "正面突破", "level": 1, "children": ["T-3-1","T-3-2","T-3-3"]},
    {"task_id": "T-3-1", "name": "主攻方向突击", "level": 2, "assigned_unit": "第1营"},
    {"task_id": "T-3-2", "name": "助攻方向牵制", "level": 2, "assigned_unit": "第3营"},
    {"task_id": "T-3-3", "name": "火力支援与压制", "level": 2, "assigned_unit": "炮兵群"},
    {"task_id": "T-4", "name": "纵深夺控", "level": 1, "estimated_duration_hours": 3}
  ],
  "critical_path": ["T-1", "T-2", "T-3-1", "T-4"],
  "critical_path_duration_hours": 14.5
}
```

### 报告产出

#### 格式模板

根据上级命令要素，将总体任务"[总体任务描述]"按时间-空间-职能三维度分解为[阶段数]个阶段、[子任务总数]项具体子任务，构建三层级任务树（L0总体任务—L1阶段任务—L2具体子任务）。

[阶段1名称]阶段：自[起始条件]至[结束条件]，预估耗时[时长]，包含[子任务数]项子任务——[子任务1名称]（执行单位[单位]，完成标准[标准]）、[子任务2名称]（执行单位[单位]）。
[阶段2名称]阶段：自[起始条件]至[结束条件]，预估耗时[时长]，包含[子任务数]项子任务——[子任务列表及概述]。
[阶段3名称]阶段：自[起始条件]至[结束条件]，预估耗时[时长]，包含[子任务列表及概述]。

依赖关系方面，顺序依赖[数量]组、并行关系[数量]组、条件依赖[数量]组。关键路径为"[关键路径节点序列]"，路径总时长约[时长]。关键路径上需重点关注的衔接节点为[关键衔接描述]。

#### 报告示例

根据上级命令要素，将总体任务"突破敌第3机步旅防御前沿、夺控103高地"按时间-空间-职能三维度分解为3个阶段、8项具体子任务，构建三层级任务树。

战斗准备阶段：自接到上级命令至各部队进入进攻出发阵地，预估耗时8小时，包含2项子任务——战斗侦察与敌前沿确认（侦察分队执行）、弹药补给与战斗编组（全旅各部队执行）。
正面突破阶段：自H时火力准备至突破敌前沿通过PL-1线，预估耗时3.5小时，包含4项子任务——火力准备（炮兵群执行，30分钟摧毁敌前沿工事破坏率达60%以上）、主攻方向突击（第1营沿公路轴线突击，打开突破口宽度不少于800米）、助攻方向牵制（第3营在右翼牵制敌至少1个连兵力）、火力支援与压制（炮兵群持续压制敌纵深火力点）。
纵深夺控阶段：自通过PL-1线至夺控103高地并建立防御，预估耗时3小时，包含2项子任务——向103高地攻击前进（第1营加预备队执行）、夺控103高地转入防御。

依赖关系方面，顺序依赖5组、并行关系3组、条件依赖0组。关键路径为"战斗准备→火力准备→主攻方向突击→纵深夺控"，路径总时长约14.5小时。关键路径上需重点关注火力准备结束到步兵冲击发起的衔接窗口，以及突破敌前沿后向纵深发展的连贯性。

## 质量检查清单

- [ ] 总体任务与上级命令的任务陈述完全一致
- [ ] 分解维度选取合理，覆盖时间、空间、职能三个维度
- [ ] 任务树层级不超过3层（L0-L2），每个节点信息完整
- [ ] 每个L2子任务均有明确的执行单位和完成标准
- [ ] 所有下属单位均被分配到至少一项具体任务
- [ ] 依赖关系标注完整，无遗漏的顺序约束
- [ ] 关键路径已识别，路径上的任务重点标注
- [ ] 无孤立任务节点（每个子任务至少与一个其他任务存在依赖关系或并行关系）
- [ ] 子任务的完成标准总和能覆盖上级任务的成功标准
