---
name: 敌综合作战能力评估
description: 从攻击、防御、机动、持续作战和信息作战五个维度综合量化评估敌军整体作战能力，生成战斗力指数（CPI）和多维能力雷达图数据。通过对各维度评分及其构成因素的深入分析，识别敌方能力优势领域和能力短板，为作战方案制定和兵力对比分析提供定量化依据。
summary: 五维量化评估敌综合作战能力，生成CPI和能力雷达图(calculate_combat_power_index, assess_combat_capability)
---

# 敌综合作战能力评估

## 目的

从攻击、防御、机动、持续作战和信息作战五个维度综合量化评估敌军整体作战能力，生成战斗力指数（CPI）和多维能力雷达图数据。通过对各维度评分及其构成因素的深入分析，识别敌方能力优势领域和能力短板，为作战方案制定和兵力对比分析提供定量化依据。

## 前置条件

- enemy-deployment 已完成，获得敌方部队编制数据
- enemy-equipment 已完成，获得敌方装备性能数据
- 各部队的 training_level、morale、logistics_readiness 等属性数据可用

## 输入

| 输入 | 来源 | 说明 |
|------|------|------|
| unit_data | enemy-deployment 产出 | 部队数据 JSON，含 unit_id, name, strength, equipment_count, training_level, morale, logistics_readiness |
| dimensions | 分析需求 | 评估维度列表，标准五维: `["attack", "defense", "maneuver", "sustainment", "information"]` |

## 工作流步骤

### 步骤 1: 计算各部队战斗力指数

**工具**: `calculate_combat_power_index`
**参数**:
- `unit_data`: 部队数据 JSON 字符串，需包含 unit_id、name、strength、equipment_count、training_level、morale、logistics_readiness 字段

**调用示例**（对每个敌方部队分别调用）:
```python
calculate_combat_power_index(
    unit_data='{"unit_id": "EN-INF-01", "name": "第1机步旅", "strength": 3200, "equipment_count": 120, "training_level": 72, "morale": 68, "logistics_readiness": 65}'
)
```

**预期返回**:
```json
{
  "total_index": 71.4,
  "firepower": 78.2,
  "maneuver": 68.5,
  "protection": 70.1,
  "command": 72.0,
  "logistics": 65.0
}
```

对多个部队依次调用:
```python
# 第2摩步旅
calculate_combat_power_index(
    unit_data='{"unit_id": "EN-INF-02", "name": "第2摩步旅", "strength": 2800, "equipment_count": 95, "training_level": 65, "morale": 62, "logistics_readiness": 60}'
)

# 预备队第1旅
calculate_combat_power_index(
    unit_data='{"unit_id": "EN-RES-01", "name": "预备队第1旅", "strength": 2500, "equipment_count": 88, "training_level": 70, "morale": 66, "logistics_readiness": 58}'
)
```

### 步骤 2: 多维度作战能力评估

**工具**: `assess_combat_capability`
**参数**:
- `unit_data`: 部队数据 JSON 字符串
- `dimensions`: 评估维度列表 JSON 字符串，使用标准五维 `["attack", "defense", "maneuver", "sustainment", "information"]`

**调用示例**:
```python
assess_combat_capability(
    unit_data='{"unit_id": "EN-INF-01", "name": "第1机步旅", "strength": 3200, "equipment_count": 120, "training_level": 72, "morale": 68, "logistics_readiness": 65}',
    dimensions='["attack", "defense", "maneuver", "sustainment", "information"]'
)
```

**预期返回**:
```json
{
  "unit_id": "EN-INF-01",
  "unit_name": "第1机步旅",
  "combat_power": {
    "total_index": 71.4,
    "firepower": 78.2,
    "maneuver": 68.5,
    "protection": 70.1,
    "command": 72.0,
    "logistics": 65.0
  },
  "dimension_assessment": {
    "attack": {"score": 74.3, "grade": "中"},
    "defense": {"score": 71.5, "grade": "中"},
    "maneuver": {"score": 68.5, "grade": "中"},
    "sustainment": {"score": 55.6, "grade": "中"},
    "information": {"score": 72.0, "grade": "中"}
  },
  "overall_score": 68.4,
  "overall_grade": "中"
}
```

### 步骤 3: Agent 综合各部队评估形成整体能力研判

**执行方式**: Agent 推理

Agent 汇总所有部队的评估结果，完成以下分析：

1. **整体战斗力汇总**: 计算所有部队 CPI 加权平均值（按 strength 加权），得出敌方整体战斗力水平
2. **维度能力分析**: 汇总各维度评分的分布，识别敌方整体最强和最弱的能力维度
3. **雷达图数据生成**: 构建五维雷达图数据，用于可视化呈现
4. **能力短板识别**: 标注 grade 为"弱"的维度及其成因，评估可利用程度
5. **综合研判结论**: 结合装备对比数据，形成敌方作战能力综合评估意见

维度评分解读:
- 攻击(attack) = firepower x 0.6 + maneuver x 0.4
- 防御(defense) = protection x 0.5 + firepower x 0.3 + command x 0.2
- 机动(maneuver) = maneuver 原值
- 持续作战(sustainment) = logistics x 0.6 + command x 0.2 + morale x 0.2
- 信息作战(information) = training_level x 0.5 + command x 0.5

## 产出规范

### 数据产出

#### 输出格式
```json
{
  "unit_assessments": [
    {
      "unit_id": "EN-INF-01",
      "unit_name": "第1机步旅",
      "total_index": 71.4,
      "dimension_scores": {"attack": 74.3, "defense": 71.5, "maneuver": 68.5, "sustainment": 55.6, "information": 72.0},
      "overall_score": 68.4,
      "overall_grade": "中"
    }
  ],
  "aggregate": {
    "weighted_cpi": 68.7,
    "overall_grade": "中",
    "strongest_dimension": "attack",
    "weakest_dimension": "sustainment"
  },
  "radar_chart_data": {
    "dimensions": ["attack", "defense", "maneuver", "sustainment", "information"],
    "values": [72.1, 68.3, 66.8, 54.2, 69.5]
  },
  "capability_assessment": {
    "strengths": ["攻击能力较强，火力指数和机动能力构成主要攻击优势"],
    "weaknesses": ["持续作战能力偏弱，后勤保障就绪率不足，士气中等"],
    "conclusion": "敌方整体战斗力中等，攻击能力为其最强维度，但持续作战能力存在明显短板，长时间作战后战斗力衰减较快"
  }
}
```

#### 输出示例
```json
{
  "unit_assessments": [
    {
      "unit_id": "EN-INF-01",
      "unit_name": "第1机步旅",
      "total_index": 71.4,
      "dimension_scores": {"attack": 74.3, "defense": 71.5, "maneuver": 68.5, "sustainment": 55.6, "information": 72.0},
      "overall_score": 68.4,
      "overall_grade": "中"
    },
    {
      "unit_id": "EN-INF-02",
      "unit_name": "第2摩步旅",
      "total_index": 63.8,
      "dimension_scores": {"attack": 66.1, "defense": 63.2, "maneuver": 61.0, "sustainment": 50.8, "information": 65.0},
      "overall_score": 61.2,
      "overall_grade": "中"
    },
    {
      "unit_id": "EN-RES-01",
      "unit_name": "预备队第1旅",
      "total_index": 66.2,
      "dimension_scores": {"attack": 69.8, "defense": 67.0, "maneuver": 64.5, "sustainment": 49.6, "information": 68.0},
      "overall_score": 63.8,
      "overall_grade": "中"
    }
  ],
  "aggregate": {
    "weighted_cpi": 67.6,
    "overall_grade": "中",
    "strongest_dimension": "attack",
    "weakest_dimension": "sustainment"
  },
  "radar_chart_data": {
    "dimensions": ["attack", "defense", "maneuver", "sustainment", "information"],
    "values": [70.1, 67.2, 64.7, 52.0, 68.3]
  },
  "capability_assessment": {
    "strengths": [
      "攻击能力为最强维度（加权均分70.1），第1机步旅火力指数78.2为全军最高",
      "信息作战能力中等偏上（68.3），训练水平整体尚可"
    ],
    "weaknesses": [
      "持续作战能力为最弱维度（52.0），后勤就绪率普遍不足65%",
      "机动能力相对一般（64.7），部分部队装备老旧影响机动性"
    ],
    "conclusion": "敌方三个旅级单位整体战斗力中等（加权CPI 67.6），攻击能力为核心优势但持续作战能力为明显短板。建议利用其后勤薄弱环节，采取持久消耗策略削弱其战斗力。第1机步旅为敌最强作战力量，应作为重点打击对象。"
  }
}
```

### 报告产出

#### 格式模板

敌综合作战能力评估报告：经对敌方[数量]个旅级作战单位实施五维能力量化评估，现将敌方综合作战能力情况报告如下。

各部队战斗力指数方面，[最强单位名称]战斗力指数（CPI）为[数值]，综合评分[分数]分，评级为[等级]，其攻击能力[分数]分、防御能力[分数]分、机动能力[分数]分、持续作战能力[分数]分、信息作战能力[分数]分，是敌方作战能力最强的单元。[第二单位名称]CPI为[数值]，综合评分[分数]分，[评级特点描述]。[第三单位名称]CPI为[数值]，综合评分[分数]分，[评级特点描述]。

整体能力汇总方面，敌方加权战斗力指数为[数值]，综合评级为[等级]。五维能力雷达图显示，攻击维度[分数]分、防御维度[分数]分、机动维度[分数]分、持续作战维度[分数]分、信息作战维度[分数]分。

能力优势与短板分析：敌方最强维度为[维度名称]（[分数]分），[原因分析]。敌方最弱维度为[维度名称]（[分数]分），[原因分析]。

综合研判结论：[综合评估意见，包括整体战斗力水平、核心优势、明显短板、建议对策及重点打击对象]。

#### 报告示例

敌综合作战能力评估报告：经对敌方3个旅级作战单位实施五维能力量化评估，现将敌方综合作战能力情况报告如下。

各部队战斗力指数方面，第1机步旅战斗力指数（CPI）为71.4，综合评分68.4分，评级为"中"，其攻击能力74.3分、防御能力71.5分、机动能力68.5分、持续作战能力55.6分、信息作战能力72.0分，是敌方作战能力最强的单元，火力指数78.2为全军最高。预备队第1旅CPI为66.2，综合评分63.8分，各维度表现均衡但持续作战能力仅49.6分，后勤就绪率偏低制约了其持续作战潜力。第2摩步旅CPI为63.8，综合评分61.2分，各维度评分均为三个旅中最低，尤其持续作战能力仅50.8分，训练水平和士气均不理想。

整体能力汇总方面，敌方加权战斗力指数为67.6，综合评级为"中"。五维能力雷达图显示，攻击维度70.1分、防御维度67.2分、机动维度64.7分、持续作战维度52.0分、信息作战维度68.3分，呈现攻击突出、持续作战严重偏弱的不均衡态势。

能力优势与短板分析：敌方最强维度为攻击能力（加权均分70.1分），主要得益于第1机步旅火力指数78.2为全军最高，整体火力和机动能力构成较强的攻击合力，具备发起局部突击的能力。敌方最弱维度为持续作战能力（加权均分52.0分），三个旅后勤就绪率普遍不足65%，弹药和油料储备仅能支撑有限时间的高强度作战，长时间消耗后战斗力将出现显著衰减。此外机动能力相对一般（64.7分），部分部队装备老旧影响了整体机动性。

综合研判结论：敌方三个旅级单位整体战斗力处于中等水平（加权CPI 67.6），攻击能力为其核心优势，具备一定的正面突击能力，但持续作战能力为明显短板，一旦战斗进入消耗阶段其战斗力衰减将十分显著。建议我方利用其后勤保障薄弱环节，采取持久消耗策略通过多波次打击拉长战斗时间，迫使敌后勤保障体系超负荷运转直至崩溃。第1机步旅为敌最强作战力量，应作为我方火力打击和能力削弱的首要重点对象。

## 质量检查清单

- [ ] 所有敌方部队均完成 calculate_combat_power_index 和 assess_combat_capability 评估
- [ ] 五个评估维度（attack/defense/maneuver/sustainment/information）全部覆盖
- [ ] 各维度 grade 与 score 阈值一致（>=75 强，>=50 中，<50 弱）
- [ ] overall_score 为各维度 score 的算术平均值
- [ ] 雷达图数据的 dimensions 和 values 数组长度一致且对应正确
- [ ] 综合研判结论明确指出最强和最弱维度及其成因
- [ ] 加权 CPI 计算使用 strength 作为权重
