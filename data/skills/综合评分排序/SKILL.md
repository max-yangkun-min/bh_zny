---
name: 综合评分排序
description: 根据评估维度和权重构建多维度加权评估模型，对各方案执行标准化评分和加权排序
summary: 构建评估模型并执行加权评分排序(build_evaluation_model/score_and_rank_plans)
---

# 综合评分排序

## 目的

综合评分排序构建多维度综合评估指标体系，对各方案实施标准化量化评分与加权排序，为最终方案选定提供科学化决策依据。该子技能将效能、代价、风险、时间等各维度评估结果纳入统一的评估框架，通过权重分配和标准化计算消除维度间量纲差异，生成各方案的综合得分和排名。

在方案评估评分的整体工作流中，综合评分排序是四个维度评估的最终汇聚节点，必须等待效能评估、代价评估、风险评估和时间评估四个子技能全部完成后方可执行。其上游数据为四个维度评估的产出报告和评分数据，下游产出的评分排序结果将输入方案对比排序技能，为指挥员方案选定决策提供核心量化参考。

评分排序结果的科学性取决于评估模型的合理性和数据质量。权重分配方案反映指挥员对各维度重要性的判断偏好，标准化规则确保不同量纲的指标可以公平比较。敏感性分析则验证排序结论在权重变化下的鲁棒性，帮助指挥员理解结论的可靠程度。

## 前置条件

- 效能评估、代价评估、风险评估和时间评估四个子技能均已完成
- 各维度评估结果数据完整且格式一致
- 评估维度权重分配方案已确定（指挥员指定或采用默认权重）
- 评估指标标准化规则已明确
- 方案淘汰阈值已设定

## 输入

| 输入 | 来源 | 说明 |
|------|------|------|
| 效能评估结果 | effectiveness-eval子技能 | 各方案任务达成度和毁伤效果评估数据 |
| 代价评估结果 | cost-eval子技能 | 各方案人员伤亡和物资消耗估算数据 |
| 风险评估结果 | risk-eval子技能 | 各方案失败概率和不可控风险评估数据 |
| 时间评估结果 | time-eval子技能 | 各方案时间估算和时限符合性数据 |
| 权重分配方案 | 指挥员指定/默认配置 | 各维度在综合评分中的权重系数 |
| 标准化规则 | 评估模型配置 | 各指标的标准化计算方法和参照基准 |
| 方案淘汰阈值 | 上级指示 | 不可接受的最低标准（触发方案淘汰） |

## 工作流步骤

### 步骤 1: 构建综合评估指标体系

输入评估维度定义、权重分配和标准化规则，调用 `build_evaluation_model` 构建综合评估指标体系。

- 参数准备：构建 `dimensions`（评估维度层级定义，含一级维度和二级指标）、`weights`（各级指标权重分配表）和 `normalization_rules`（标准化规则，含各指标的归一化方法和参照基准值）
- 工具调用：`build_evaluation_model(dimensions, weights, normalization_rules)`
- 输出评估模型文档，明确各级指标的定义、计算公式和权重

评估指标体系示例：

| 一级维度 | 权重 | 二级指标 | 子权重 |
|----------|------|----------|--------|
| 效能 | 0.35 | 任务达成率 | 0.60 |
| 效能 | 0.35 | 毁伤效果 | 0.40 |
| 代价 | 0.25 | 人员伤亡率 | 0.55 |
| 代价 | 0.25 | 物资消耗率 | 0.45 |
| 风险 | 0.25 | 失败概率 | 0.70 |
| 风险 | 0.25 | 不可控风险 | 0.30 |
| 时间 | 0.15 | 时限符合性 | 0.60 |
| 时间 | 0.15 | 时间余量 | 0.40 |

### 步骤 2: 执行标准化评分与加权排序

输入评估模型与各方案在各维度的评估数据，调用 `score_and_rank_plans` 执行标准化计算和加权评分排序。

- 参数准备：构建 `model`（步骤1生成的评估模型）、`plan_eval_data`（各方案在各维度的原始评估数据）和 `elimination_threshold`（方案淘汰阈值）
- 工具调用：`score_and_rank_plans(model, plan_eval_data, elimination_threshold)`
- 对各指标数据进行标准化处理（消除量纲差异）
- 按权重分配方案计算各方案各维度得分和加权综合得分
- 按综合得分从高到低排序
- 检查是否有方案触发淘汰阈值

### 步骤 3: 差异显著性与敏感性分析

对排序结果进行差异显著性分析，判断方案间差距是否具有统计意义。

- 计算相邻排名方案间的综合得分差距
- 基于数据不确定性判断得分差距的统计显著性
- 进行权重敏感性分析：调整各维度权重比例，观察排序结果是否发生变化
- 识别排序结论对哪些维度权重最为敏感
- 形成评分排序结论的鲁棒性评估

## 产出规范

### 数据产出

#### 数据格式
```json
{
  "evaluation_model": {
    "dimensions": [
      {
        "dimension_name": "string — 维度名称",
        "weight": "number — 维度权重",
        "sub_indicators": [
          {
            "indicator_name": "string — 指标名称",
            "sub_weight": "number — 子权重",
            "normalization_method": "string — 标准化方法",
            "formula": "string — 计算公式"
          }
        ]
      }
    ]
  },
  "scoring_result": {
    "plan_rankings": [
      {
        "rank": "number — 排名",
        "plan_id": "string — 方案标识",
        "plan_name": "string — 方案名称",
        "dimension_scores": {
          "effectiveness": "number — 效能得分",
          "cost": "number — 代价得分",
          "risk": "number — 风险得分",
          "time": "number — 时间得分"
        },
        "weighted_total": "number — 加权综合得分",
        "eliminated": "boolean — 是否被淘汰"
      }
    ],
    "gap_analysis": [
      {
        "rank_pair": "string — 排名对(如1-2)",
        "score_gap": "number — 得分差距",
        "statistically_significant": "boolean — 是否具有统计显著性"
      }
    ],
    "sensitivity_analysis": {
      "robust": "boolean — 排序是否鲁棒",
      "most_sensitive_dimension": "string — 最敏感维度",
      "description": "string — 敏感性分析结论描述"
    }
  }
}
```

#### 数据示例
```json
{
  "evaluation_model": {
    "dimensions": [
      {
        "dimension_name": "效能",
        "weight": 0.35,
        "sub_indicators": [
          {
            "indicator_name": "任务达成率",
            "sub_weight": 0.60,
            "normalization_method": "百分比直接映射",
            "formula": "score = accomplishment_rate"
          },
          {
            "indicator_name": "毁伤效果",
            "sub_weight": 0.40,
            "normalization_method": "百分比直接映射",
            "formula": "score = overall_damage_rate"
          }
        ]
      }
    ]
  },
  "scoring_result": {
    "plan_rankings": [
      {
        "rank": 1,
        "plan_id": "plan-gamma",
        "plan_name": "方案丙「佯攻+主攻」",
        "dimension_scores": {
          "effectiveness": 88.3,
          "cost": 85.6,
          "risk": 87.5,
          "time": 82.1
        },
        "weighted_total": 86.3,
        "eliminated": false
      },
      {
        "rank": 2,
        "plan_id": "plan-beta",
        "plan_name": "方案乙「两翼包抄」",
        "dimension_scores": {
          "effectiveness": 82.7,
          "cost": 78.4,
          "risk": 72.3,
          "time": 64.8
        },
        "weighted_total": 75.8,
        "eliminated": false
      },
      {
        "rank": 3,
        "plan_id": "plan-alpha",
        "plan_name": "方案甲「中央突破」",
        "dimension_scores": {
          "effectiveness": 68.5,
          "cost": 62.1,
          "risk": 66.8,
          "time": 78.5
        },
        "weighted_total": 68.1,
        "eliminated": false
      }
    ],
    "gap_analysis": [
      {
        "rank_pair": "1-2",
        "score_gap": 10.5,
        "statistically_significant": true
      },
      {
        "rank_pair": "2-3",
        "score_gap": 7.7,
        "statistically_significant": true
      }
    ],
    "sensitivity_analysis": {
      "robust": true,
      "most_sensitive_dimension": "效能",
      "description": "即使效能权重下调至0.25、风险权重上调至0.35，方案丙仍保持排名第一（综合得分85.1），评分结论鲁棒性良好"
    }
  }
}
```

### 报告产出

#### 格式模板

权重分配：效能[权重]、代价[权重]、风险[权重]、时间[权重]。综合评分排序结果：第1名[方案名]（综合得分[分数]分），第2名[方案名]（[分数]分），第3名[方案名]（[分数]分）。方案间差异分析：第1名与第2名差距[分差]分，[具有/不具有]统计显著性。敏感性分析：[结论描述]。

#### 报告示例

权重分配：效能0.35、代价0.25、风险0.25、时间0.15。综合评分排序结果：第1名方案丙"佯攻+主攻"（综合得分86.3分，效能88.3/代价85.6/风险87.5/时间82.1），第2名方案乙"两翼包抄"（75.8分），第3名方案甲"中央突破"（68.1分）。方案间差异分析：第1名与第2名差距10.5分，具有统计显著性（p<0.05），方案丙在四个维度中三个维度排名第一。敏感性分析：即使效能权重下调至0.25、风险权重上调至0.35，方案丙仍保持排名第一，评分结论鲁棒性良好。建议选定方案丙作为首选方案，方案甲作为预备方案（时间可行性最高，适用于北部战区时间紧迫场景）。

## 质量检查清单
- [ ] 四个维度评估结果数据完整且口径一致
- [ ] 权重分配方案来源明确（指挥员指定/默认）
- [ ] 各级指标权重之和等于1.0
- [ ] 标准化方法对各指标适用且消除了量纲差异
- [ ] 综合得分计算过程可追溯
- [ ] 排序结果与各维度得分数据逻辑一致
- [ ] 差异显著性分析方法合理且结论正确
- [ ] 敏感性分析覆盖了主要维度权重变化场景
- [ ] 淘汰阈值检查无遗漏
- [ ] 排序结论和方案推荐与定量数据一致
- [ ] 已标注最敏感维度及其对结论的影响
