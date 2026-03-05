---
name: 作战代价评估
description: 从仿真结果提取伤亡和物资消耗数据，按兵种统计人员伤亡，按武器类型统计弹药消耗和燃料消耗
summary: 估算人员伤亡与物资消耗代价(estimate_casualties/estimate_material_cost)
---

# 作战代价评估

## 目的

作战代价评估系统估算各方案实施过程中我方预计承受的人员伤亡和物资装备消耗，全面量化方案的作战代价。该子技能从人员伤亡和物资消耗两个维度分别建立代价评估模型，以仿真推演数据为基础进行科学估算，避免主观臆断。

在方案评估评分的整体工作流中，代价评估与效能评估、风险评估和时间评估并行执行，同属四个独立维度评估之一。其上游数据来源于兵棋推演分析的仿真结果以及我方参战兵力编成和装备配置数据，下游产出的代价评分将汇入综合评分排序子技能，作为加权评分的代价维度基准。

代价评估结果是衡量方案经济性和可承受性的核心指标，直接影响方案选定决策。准确的伤亡估算帮助指挥员判断方案对部队战斗力的消耗程度，物资消耗评估则揭示后勤补给压力和持续作战能力。两者共同为判断方案的综合可承受性提供关键依据。

## 前置条件

- 兵棋推演分析技能已完成，各方案仿真结果数据集已生成
- 我方参战兵力编成及人员编制数据已明确
- 我方装备清单及弹药基数配置数据已获取
- 伤亡评估模型参数（含战场救护能力系数）已确定

## 输入

| 输入 | 来源 | 说明 |
|------|------|------|
| 各方案兵棋推演/仿真结果数据集 | 兵棋推演分析技能 | 包含各方案推演全过程的战斗损耗数据 |
| 我方参战兵力编成及人员编制数据 | 我情分析技能 | 各建制单位人员编制、岗位和专业分布 |
| 我方装备清单及弹药基数配置 | 我情分析技能 | 主战装备数量、弹药基数和配置标准 |
| 伤亡评估模型参数 | 作战方案框架 | 含战场救护能力系数、历史伤亡率参考 |

## 工作流步骤

### 步骤 1: 人员伤亡估算

输入仿真结果数据与兵力编成信息，调用 `estimate_casualties` 基于战斗损耗模型估算各方案我方人员伤亡。

- 参数准备：构建 `simulation_results`（各方案推演数据的战斗接触记录）和 `force_structure`（兵力编成，含各单位人员数量、岗位分布和救护能力系数）
- 工具调用：`estimate_casualties(simulation_results, force_structure)`
- 区分伤亡类别：阵亡、重伤（失去战斗力）、轻伤（可继续战斗）
- 按建制单位统计损失分布，识别伤亡集中的单位和阶段
- 计算关键岗位和专业人员（如坦克驾驶员、通信员、卫生员）的损失对战斗力的影响
- 绘制各方案的战斗力衰减曲线

### 步骤 2: 物资消耗估算

输入仿真结果数据与装备弹药配置，调用 `estimate_material_cost` 估算各方案弹药消耗量和装备损耗率。

- 参数准备：构建 `simulation_results`（各方案火力使用和装备损耗记录）和 `equipment_inventory`（装备弹药配置清单，含各型弹药基数和装备数量）
- 工具调用：`estimate_material_cost(simulation_results, equipment_inventory)`
- 逐型号统计弹药消耗量与消耗率，标注消耗量超过库存预警线的弹种
- 统计主战装备损耗数量与损耗率（击毁、严重受损、轻度受损）
- 评估后勤补给需求峰值（最大单位时间消耗量）与累计量
- 分析各阶段消耗强度变化趋势

### 步骤 3: 代价综合汇总

综合人员伤亡与物资消耗数据，形成各方案全口径代价评估。

- 将人员伤亡和物资消耗两个维度进行归一化处理
- 构建各方案代价对比汇总表，按代价从低到高排序
- 分析代价最低方案的节约来源（兵力运用方式、火力运用策略等）
- 标注各方案代价是否在可承受范围内

## 产出规范

### 数据产出

#### 数据格式
```json
{
  "casualty_report": {
    "plan_id": "string — 方案标识",
    "total_casualties": "number — 总伤亡人数",
    "casualty_rate": "number — 总伤亡率(%)",
    "casualty_breakdown": {
      "killed": "number — 阵亡人数",
      "severely_wounded": "number — 重伤人数",
      "lightly_wounded": "number — 轻伤人数"
    },
    "unit_distribution": [
      {
        "unit_id": "string",
        "unit_name": "string",
        "casualties": "number",
        "casualty_rate": "number"
      }
    ],
    "key_personnel_losses": [
      {"role": "string — 关键岗位", "lost_count": "number", "impact_level": "string"}
    ],
    "combat_power_curve": [
      {"time_point": "string", "remaining_power_pct": "number"}
    ]
  },
  "material_cost_report": {
    "plan_id": "string — 方案标识",
    "ammo_consumption": [
      {
        "ammo_type": "string — 弹药型号",
        "consumed": "number — 消耗数量",
        "consumption_rate": "number — 消耗率(%)",
        "stock_warning": "boolean — 是否超过库存预警线"
      }
    ],
    "equipment_losses": [
      {
        "equipment_type": "string — 装备类型",
        "destroyed": "number",
        "severely_damaged": "number",
        "lightly_damaged": "number",
        "loss_rate": "number — 损耗率(%)"
      }
    ],
    "peak_supply_demand": "number — 后勤补给需求峰值(吨/小时)",
    "total_supply_demand": "number — 累计补给需求(吨)"
  }
}
```

#### 数据示例
```json
{
  "casualty_report": {
    "plan_id": "plan-alpha",
    "total_casualties": 538,
    "casualty_rate": 5.7,
    "casualty_breakdown": {
      "killed": 89,
      "severely_wounded": 167,
      "lightly_wounded": 282
    },
    "unit_distribution": [
      {
        "unit_id": "195-1BN",
        "unit_name": "第195旅第1合成营",
        "casualties": 213,
        "casualty_rate": 8.2
      },
      {
        "unit_id": "195-2BN",
        "unit_name": "第195旅第2合成营",
        "casualties": 156,
        "casualty_rate": 6.0
      }
    ],
    "key_personnel_losses": [
      {"role": "坦克驾驶员", "lost_count": 7, "impact_level": "高"},
      {"role": "通信员", "lost_count": 4, "impact_level": "中"}
    ],
    "combat_power_curve": [
      {"time_point": "2024-03-16T00:00+08:00", "remaining_power_pct": 100.0},
      {"time_point": "2024-03-16T04:00+08:00", "remaining_power_pct": 89.3},
      {"time_point": "2024-03-16T08:00+08:00", "remaining_power_pct": 78.6}
    ]
  },
  "material_cost_report": {
    "plan_id": "plan-alpha",
    "ammo_consumption": [
      {
        "ammo_type": "152毫米杀爆弹",
        "consumed": 216,
        "consumption_rate": 72.0,
        "stock_warning": false
      },
      {
        "ammo_type": "雷霆-2型制导弹药",
        "consumed": 8,
        "consumption_rate": 80.0,
        "stock_warning": true
      }
    ],
    "equipment_losses": [
      {
        "equipment_type": "99A主战坦克",
        "destroyed": 2,
        "severely_damaged": 3,
        "lightly_damaged": 4,
        "loss_rate": 21.4
      },
      {
        "equipment_type": "04A步兵战车",
        "destroyed": 3,
        "severely_damaged": 5,
        "lightly_damaged": 8,
        "loss_rate": 19.0
      }
    ],
    "peak_supply_demand": 12.5,
    "total_supply_demand": 86.3
  }
}
```

### 报告产出

#### 格式模板

方案[方案名]预计人员伤亡[人数]人（伤亡率[百分比]%），其中阵亡[人数]人、重伤[人数]人、轻伤[人数]人，伤亡集中于[单位名]（伤亡率[百分比]%）。物资消耗：弹药消耗[基数]个基数，其中[弹种]消耗[数量]发；主战装备损耗[数量]件。代价维度排序：[排序结果]。代价最低方案为[方案名]，节约主要体现在[节约方向]。

#### 报告示例

方案甲"中央突破"预计人员伤亡538人（伤亡率5.7%），其中阵亡89人、重伤167人、轻伤282人，伤亡集中于第195旅第1合成营（伤亡率8.2%），该营承担103高地正面突破任务损耗最大。物资消耗：弹药消耗6.8个基数，其中152毫米杀爆弹216发、雷霆-2型制导弹药8枚（库存预警）；主战装备损耗47件，99A坦克损耗率21.4%。方案丙"佯攻+主攻"预计伤亡367人（伤亡率3.9%），代价最低，节约主要体现在佯攻吸引敌第3机步旅火力后主攻方向遭遇抵抗减弱、装备损耗最少。

## 质量检查清单
- [ ] 仿真结果数据集中的战斗损耗记录完整无遗漏
- [ ] 伤亡分类（阵亡/重伤/轻伤）标准统一且合理
- [ ] 各建制单位伤亡分布统计与总数一致
- [ ] 关键岗位人员损失对战斗力影响评估合理
- [ ] 各型弹药消耗量统计与火力使用记录吻合
- [ ] 装备损耗分类（击毁/严重受损/轻度受损）标准明确
- [ ] 后勤补给需求峰值和累计量计算正确
- [ ] 库存预警标识准确（消耗率超过80%的弹种已标注）
- [ ] 代价对比汇总表中各方案数据口径一致
- [ ] 战斗力衰减曲线数据点覆盖全作战周期
