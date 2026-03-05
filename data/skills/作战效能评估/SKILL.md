---
name: 作战效能评估
description: 将仿真结果与作战目标对照，计算各方案任务达成度和毁伤效果，统计目标毁伤率和交换比
summary: 评估任务达成度与毁伤效果(evaluate_mission_accomplishment/evaluate_damage_effects)
---

# 作战效能评估

## 目的

作战效能评估对各备选方案在不同敌情条件下的任务达成程度与毁伤效果进行系统性定量评估，以客观衡量方案的作战效能水平。该子技能分别从任务完成度和毁伤效果两个维度进行独立评估，前者关注作战目标的达成率与达成质量，后者聚焦于对敌目标的物理毁伤与功能瘫痪效果。

在方案评估评分技能的整体工作流中，作战效能评估是四个并行维度评估之一，与代价评估、风险评估和时间评估同时执行。其上游数据来源于兵棋推演分析技能产出的仿真结果数据集和上级下达的作战目标体系，下游产出的效能评分数据将汇入综合评分排序子技能，作为多维度加权评分的效能维度基准数据。

效能评估结果的准确性和全面性直接影响综合评分排序的科学性。任务达成度评估为指挥员提供各方案完成上级意图的置信度判断，毁伤效果评估为判断各方案对敌作战体系打击效果的关键依据。两者共同构成方案横向比较的效能维度基准。

## 前置条件

- 兵棋推演分析技能已完成，各方案仿真结果数据集已生成
- 上级下达的作战目标与任务指标（含必须达成目标和期望达成目标）已明确
- 敌方目标清单及其价值权重已建立
- 毁伤效果判定标准已确定

## 输入

| 输入 | 来源 | 说明 |
|------|------|------|
| 各方案兵棋推演/仿真结果数据集 | 兵棋推演分析技能 | 包含各方案在不同敌情条件下的推演全过程数据 |
| 上级作战目标与任务指标 | 任务分析技能 | 含必须达成目标和期望达成目标及其达成标准 |
| 敌方目标清单及价值权重 | 敌情分析技能 | 各敌方目标的战术价值评级与权重系数 |
| 毁伤效果判定标准 | 作战方案框架 | 各类目标毁伤等级的判定门限与评估方法 |

## 工作流步骤

### 步骤 1: 任务达成度评估

输入仿真结果数据与作战目标指标体系，调用 `evaluate_mission_accomplishment` 逐目标评估各方案的任务达成度。

- 参数准备：构建 `simulation_results`（各方案推演数据）和 `mission_objectives`（目标指标体系，含各目标完成标准、权重和时限要求）
- 工具调用：`evaluate_mission_accomplishment(simulation_results, mission_objectives)`
- 逐目标计算各方案的完成率、达成质量和置信度区间
- 对未达成目标进行原因归类分析（兵力不足/时间不够/火力不够/协同失误等）

评估指标示例：

| 评估指标 | 说明 | 计算方法 |
|----------|------|----------|
| 目标完成率 | 单目标达成百分比 | 实际达成值/目标要求值 x 100% |
| 达成置信度 | 完成率的可靠程度 | 基于多次推演结果的统计置信区间 |
| 达成时间节点 | 目标完成的时间分布 | 各目标实际完成时刻与计划时限比较 |

### 步骤 2: 毁伤效果评估

输入仿真结果数据与毁伤判定标准，调用 `evaluate_damage_effects` 评估各方案对敌方目标体系的毁伤效果。

- 参数准备：构建 `simulation_results`（各方案推演数据）和 `damage_criteria`（毁伤判定标准，含各类目标毁伤等级门限）
- 工具调用：`evaluate_damage_effects(simulation_results, damage_criteria)`
- 统计各方案的总体毁伤率、毁伤类型分布（摧毁/严重毁伤/中度毁伤/轻度毁伤）
- 重点分析关键高价值目标（指挥所、炮兵阵地、防空阵地等）的毁伤情况
- 生成毁伤效果时序分布，分析各阶段的打击效率变化

### 步骤 3: 效能综合汇总

汇总两项评估结果，形成各方案作战效能综合评估数据。

- 将任务达成度评估报告和毁伤效果评估报告进行关联分析
- 构建各方案作战效能对比矩阵，按效能维度进行方案排序
- 标注效能最优方案的核心优势和各方案效能差异的关键因素

## 产出规范

### 数据产出

#### 数据格式
```json
{
  "mission_eval_report": {
    "plan_id": "string — 方案标识",
    "objectives": [
      {
        "objective_id": "string — 目标编号",
        "objective_name": "string — 目标名称",
        "completion_rate": "number — 完成率(0-100%)",
        "achievement_quality": "string — 达成质量等级(优秀/良好/合格/不合格)",
        "confidence_interval": {"lower": "number", "upper": "number"},
        "completion_time": "string — ISO8601时间戳",
        "failure_reason": "string|null — 未达成原因分析"
      }
    ],
    "overall_accomplishment_rate": "number — 总体任务达成率"
  },
  "damage_eval_report": {
    "plan_id": "string — 方案标识",
    "overall_damage_rate": "number — 总体毁伤率(0-100%)",
    "damage_distribution": {
      "destroyed": "number — 摧毁数量",
      "severe": "number — 严重毁伤数量",
      "moderate": "number — 中度毁伤数量",
      "light": "number — 轻度毁伤数量"
    },
    "high_value_targets": [
      {
        "target_id": "string",
        "target_name": "string",
        "damage_level": "string — 毁伤等级",
        "value_weight": "number — 价值权重"
      }
    ],
    "damage_timeline": [
      {"phase": "string", "cumulative_damage_rate": "number"}
    ]
  }
}
```

#### 数据示例
```json
{
  "mission_eval_report": {
    "plan_id": "plan-alpha",
    "objectives": [
      {
        "objective_id": "OBJ-01",
        "objective_name": "夺控103高地",
        "completion_rate": 88.7,
        "achievement_quality": "良好",
        "confidence_interval": {"lower": 82.0, "upper": 95.4},
        "completion_time": "2024-03-16T04:30:00+08:00",
        "failure_reason": null
      },
      {
        "objective_id": "OBJ-02",
        "objective_name": "歼灭敌第3机步旅前沿防御力量",
        "completion_rate": 75.2,
        "achievement_quality": "合格",
        "confidence_interval": {"lower": 68.5, "upper": 81.9},
        "completion_time": "2024-03-16T06:15:00+08:00",
        "failure_reason": null
      }
    ],
    "overall_accomplishment_rate": 82.0
  },
  "damage_eval_report": {
    "plan_id": "plan-alpha",
    "overall_damage_rate": 71.2,
    "damage_distribution": {
      "destroyed": 8,
      "severe": 12,
      "moderate": 15,
      "light": 7
    },
    "high_value_targets": [
      {
        "target_id": "HVT-01",
        "target_name": "敌第3机步旅指挥所(41.32°N/123.48°E)",
        "damage_level": "严重毁伤",
        "value_weight": 0.25
      },
      {
        "target_id": "HVT-02",
        "target_name": "敌炮兵阵地(41.30°N/123.45°E)",
        "damage_level": "摧毁",
        "value_weight": 0.20
      }
    ],
    "damage_timeline": [
      {"phase": "火力准备阶段", "cumulative_damage_rate": 35.6},
      {"phase": "突破阶段", "cumulative_damage_rate": 58.4},
      {"phase": "纵深作战阶段", "cumulative_damage_rate": 71.2}
    ]
  }
}
```

### 报告产出

#### 格式模板

方案[方案名]任务达成度：总体达成率[百分比]（置信度[百分比]区间），其中[目标1]达成率[百分比]，[目标2]达成率[百分比]。毁伤效果：总体毁伤率[百分比]，关键高价值目标[描述毁伤情况]。效能维度排序：[排序结果]。效能最优方案为[方案名]，核心优势在于[优势描述]。

#### 报告示例

方案甲"中央突破"任务达成度：总体达成率82.0%（置信度75%区间），其中夺控103高地达成率88.7%，歼灭敌第3机步旅前沿防御力量达成率75.2%。毁伤效果：总体毁伤率71.2%，关键高价值目标中敌第3机步旅指挥所(41.32°N/123.48°E)达到严重毁伤，敌炮兵阵地(41.30°N/123.45°E)达到摧毁等级。方案丙"佯攻+主攻"任务达成率88.7%、毁伤率84.3%，效能最优，核心优势在于佯攻有效分散敌第3机步旅防御力量后，第195旅主攻方向在103高地形成局部3.2:1优势。

## 质量检查清单
- [ ] 仿真结果数据集覆盖所有备选方案且数据完整
- [ ] 所有必须达成目标和期望达成目标均已逐项评估
- [ ] 任务完成率计算方法与标准一致
- [ ] 置信度区间计算基于有效统计方法
- [ ] 毁伤效果判定标准应用一致无遗漏
- [ ] 关键高价值目标毁伤情况逐一详述
- [ ] 毁伤类型分布统计与总体毁伤率数据自洽
- [ ] 各方案效能对比矩阵维度完整且可比
- [ ] 未达成目标的原因分析具体可追溯
- [ ] 效能排序结论与定量数据一致
