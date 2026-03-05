---
name: 时间可行性评估
description: 从仿真结果提取时间数据，分析各阶段耗时和关键路径瓶颈，检查是否满足上级时限要求
summary: 估算作战时间并检查时限符合性(estimate_operation_duration/check_timeline_compliance)
---

# 时间可行性评估

## 目的

时间可行性评估精确估算各方案全流程所需作战时间，并与上级规定的时限要求进行符合性检查，确保方案的时间可行性。该子技能对方案各作战阶段进行独立时间估算，采用三点估计法（乐观/最可能/悲观）生成时间需求分布，识别关键路径和时间瓶颈，并判断是否存在超时风险。

在方案评估评分的整体工作流中，时间评估与效能评估、代价评估和风险评估并行执行。其上游数据来源于兵棋推演分析的仿真结果、方案各阶段行动序列以及上级规定的关键时限节点，下游产出的时间评分将汇入综合评分排序子技能，作为加权评分的时间维度基准。

时间评估结果直接决定方案能否满足上级作战节奏要求，是方案可行性的刚性约束条件之一。超出时限的方案可能面临淘汰，时间余量的大小影响方案在突发情况下的应变弹性。准确的时间评估帮助指挥员在时间紧迫场景下做出正确的方案取舍。

## 前置条件

- 兵棋推演分析技能已完成，各方案仿真结果数据集已生成
- 各方案各阶段作战行动序列已明确
- 上级规定的关键时限节点已下达（含最迟发起时间、阶段完成时限、最终达成时限）
- 影响作战速度的环境因素数据已获取（气象、地形、昼夜条件）

## 输入

| 输入 | 来源 | 说明 |
|------|------|------|
| 各方案兵棋推演/仿真结果数据集 | 兵棋推演分析技能 | 各方案推演全过程的时间轴和阶段耗时数据 |
| 方案各阶段作战行动序列 | 作战方案框架 | 各方案的阶段划分和行动步骤序列 |
| 上级关键时限节点 | 任务分析技能/上级指示 | 最迟发起时间、阶段完成时限、最终达成时限 |
| 环境影响因素 | 战场环境分析技能 | 气象、地形、昼夜条件对作战速度的影响系数 |

## 工作流步骤

### 步骤 1: 作战时间估算

输入仿真结果与行动序列，调用 `estimate_operation_duration` 对各方案各阶段作战行动进行时间估算。

- 参数准备：构建 `simulation_results`（各方案推演时间轴数据）、`action_sequence`（各阶段行动序列定义）和 `env_factors`（环境影响因素，含气象修正系数、地形修正系数和昼夜修正系数）
- 工具调用：`estimate_operation_duration(simulation_results, action_sequence, env_factors)`
- 对各阶段生成三点估计值（乐观、最可能、悲观）
- 识别全流程的关键路径（最长耗时路径）
- 标注时间瓶颈环节（单阶段耗时占比最大或不确定性最高的环节）
- 计算各阶段时间余量（可用时间 - 预计耗时）

时间估算示例结构：

| 作战阶段 | 乐观(h) | 最可能(h) | 悲观(h) | 关键路径 |
|----------|---------|-----------|---------|----------|
| 火力准备 | 1.0 | 1.5 | 2.0 | 否 |
| 突破阶段 | 4.0 | 6.0 | 10.0 | 是 |
| 纵深作战 | 6.0 | 8.0 | 12.0 | 是 |

### 步骤 2: 时限符合性检查

输入时间估算结果与上级时限要求，调用 `check_timeline_compliance` 对各关键时限节点进行逐项符合性检查。

- 参数准备：构建 `duration_estimate`（步骤1的时间估算结果）和 `timeline_requirements`（上级时限节点列表，含各节点名称、时限值和优先级）
- 工具调用：`check_timeline_compliance(duration_estimate, timeline_requirements)`
- 逐项检查各时限节点：在乐观、最可能和悲观情况下分别判定达标/超时
- 对超时节点计算超时量和超时概率
- 标注超时风险等级（高/中/低）
- 提出加速措施建议及其对代价和风险的影响评估

### 步骤 3: 时间可行性综合分析

综合分析时间余量分布和瓶颈环节，评估各方案的时间可行性。

- 汇总各方案时间估算和符合性检查结果
- 分析时间余量在各阶段的分布，识别余量最紧张的环节
- 评估瓶颈环节的可压缩性（通过增加兵力、改变战法等手段压缩时间的可能性）
- 形成各方案时间可行性结论（完全可行/基本可行/存在风险/不可行）

## 产出规范

### 数据产出

#### 数据格式
```json
{
  "duration_estimate": {
    "plan_id": "string — 方案标识",
    "phases": [
      {
        "phase_id": "string",
        "phase_name": "string — 阶段名称",
        "optimistic_hours": "number — 乐观耗时(小时)",
        "most_likely_hours": "number — 最可能耗时(小时)",
        "pessimistic_hours": "number — 悲观耗时(小时)",
        "is_critical_path": "boolean — 是否为关键路径",
        "time_margin_hours": "number — 时间余量(小时)"
      }
    ],
    "total_duration": {
      "optimistic": "number",
      "most_likely": "number",
      "pessimistic": "number"
    },
    "critical_path_description": "string — 关键路径描述",
    "bottleneck_phase": "string — 时间瓶颈阶段"
  },
  "compliance_report": {
    "plan_id": "string — 方案标识",
    "deadline": "string — 上级最终时限",
    "checkpoints": [
      {
        "checkpoint_name": "string — 时限节点名称",
        "required_time": "string — 要求完成时间",
        "optimistic_status": "string — 乐观情况达标状态",
        "most_likely_status": "string — 最可能情况达标状态",
        "pessimistic_status": "string — 悲观情况达标状态",
        "overtime_risk_level": "string — 超时风险等级(高/中/低)",
        "overtime_probability": "number — 超时概率(%)"
      }
    ],
    "acceleration_measures": [
      {
        "measure": "string — 加速措施描述",
        "time_saved_hours": "number — 可压缩时间(小时)",
        "additional_cost": "string — 额外代价描述"
      }
    ]
  },
  "feasibility_conclusion": "string — 时间可行性结论"
}
```

#### 数据示例
```json
{
  "duration_estimate": {
    "plan_id": "plan-alpha",
    "phases": [
      {
        "phase_id": "PH-01",
        "phase_name": "火力准备阶段",
        "optimistic_hours": 1.0,
        "most_likely_hours": 1.5,
        "pessimistic_hours": 2.5,
        "is_critical_path": false,
        "time_margin_hours": 1.5
      },
      {
        "phase_id": "PH-02",
        "phase_name": "突破阶段",
        "optimistic_hours": 5.0,
        "most_likely_hours": 7.0,
        "pessimistic_hours": 11.0,
        "is_critical_path": true,
        "time_margin_hours": 2.0
      },
      {
        "phase_id": "PH-03",
        "phase_name": "纵深作战阶段",
        "optimistic_hours": 8.0,
        "most_likely_hours": 9.5,
        "pessimistic_hours": 12.5,
        "is_critical_path": true,
        "time_margin_hours": 3.5
      }
    ],
    "total_duration": {
      "optimistic": 14,
      "most_likely": 18,
      "pessimistic": 26
    },
    "critical_path_description": "突破阶段→纵深作战阶段为关键路径，决定全流程最短完成时间",
    "bottleneck_phase": "突破阶段（时间不确定性最大，悲观与乐观差距6小时）"
  },
  "compliance_report": {
    "plan_id": "plan-alpha",
    "deadline": "2024-03-16T12:00:00+08:00（H+30小时）",
    "checkpoints": [
      {
        "checkpoint_name": "突破阶段完成",
        "required_time": "2024-03-16T04:00:00+08:00（H+10小时）",
        "optimistic_status": "达标（余量5小时）",
        "most_likely_status": "达标（余量3小时）",
        "pessimistic_status": "超时1小时",
        "overtime_risk_level": "中",
        "overtime_probability": 22.5
      },
      {
        "checkpoint_name": "最终达成时限",
        "required_time": "2024-03-16T12:00:00+08:00（H+30小时）",
        "optimistic_status": "达标（余量16小时）",
        "most_likely_status": "达标（余量12小时）",
        "pessimistic_status": "达标（余量4小时）",
        "overtime_risk_level": "低",
        "overtime_probability": 5.3
      }
    ],
    "acceleration_measures": [
      {
        "measure": "增调第201旅1个合成营加入突破方向",
        "time_saved_hours": 2.0,
        "additional_cost": "第201旅牵制敌预备队能力下降，风险评估需上调3-5个百分点"
      }
    ]
  },
  "feasibility_conclusion": "基本可行——最可能情况下满足所有时限要求，悲观情况下突破阶段存在超时风险（概率22.5%）"
}
```

### 报告产出

#### 格式模板

方案[方案名]预计作战时间：乐观[时间]/最可能[时间]/悲观[时间]。关键路径：[关键路径描述]，时间瓶颈为[瓶颈阶段]。时限符合性：[时限节点1][达标/超时]（余量[时间]），[时限节点2][达标/超时]。各方案时间可行性结论：[结论]。

#### 报告示例

方案甲"中央突破"预计作战时间：乐观14小时/最可能18小时/悲观26小时。关键路径：突破阶段至纵深作战阶段，时间瓶颈为第195旅对103高地的突破阶段（时间不确定性最大，悲观与乐观差距6小时）。时限符合性（上级最终时限30小时）：达标（余量4小时/悲观），突破阶段时限悲观超时1小时（概率22.5%）。方案乙"两翼包抄"悲观情况超时（余量-2小时），时间瓶颈为两翼部队在103高地南侧包抄合围阶段（需12小时）。方案丙"佯攻+主攻"时间可行性最优（悲观余量6小时）。

## 质量检查清单
- [ ] 三点估计法（乐观/最可能/悲观）的参数来源有据可查
- [ ] 环境修正系数（气象/地形/昼夜）应用正确
- [ ] 关键路径识别准确且与阶段依赖关系一致
- [ ] 时间瓶颈环节标注正确且分析了原因
- [ ] 上级时限节点引用准确无遗漏
- [ ] 各时限节点在三种情况下均进行了达标判定
- [ ] 超时风险等级评定与超时概率数值匹配
- [ ] 加速措施建议具体可行且评估了副作用
- [ ] 时间余量计算在各阶段均覆盖
- [ ] 可行性结论与定量数据一致无矛盾
