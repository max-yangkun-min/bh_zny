---
name: 综合作战能力评估
description: 对我方参战部队进行多维度综合作战能力评估，涵盖火力打击、机动突击、防护抗毁、指挥控制和后勤保障五个核心维度，生成量化评分和能力等级报告，识别部队的能力优势和薄弱环节，为作战方案拟制中的兵力运用和任务分配提供能力依据。
summary: 多维度评估我方综合作战能力并生成能力报告(assess_friendly_combat_power, generate_capability_report)
---

# 综合作战能力评估

## 目的

对我方参战部队进行多维度综合作战能力评估，涵盖火力打击、机动突击、防护抗毁、指挥控制和后勤保障五个核心维度，生成量化评分和能力等级报告，识别部队的能力优势和薄弱环节，为作战方案拟制中的兵力运用和任务分配提供能力依据。

## 前置条件

- friendly-orbat 子技能已完成，已获取全部 unit_ids 列表
- 本子技能可与 equipment-status 并行执行，两者均仅依赖 friendly-orbat 产出

## 输入

| 输入 | 来源 | 说明 |
|------|------|------|
| unit_ids | friendly-orbat 产出 | 部队 ID 列表，如 `["F-BDE-01", "F-BDE-02", "F-BDE-03"]` |

## 工作流步骤

### 步骤 1: 评估各部队综合作战能力

**工具**: `assess_friendly_combat_power`
**参数**:
- `unit_ids`: 部队 ID 列表 JSON 字符串

**调用示例**:
```python
assess_friendly_combat_power(unit_ids='["F-BDE-01", "F-BDE-02", "F-BDE-03", "F-ARTY-01", "F-AD-01", "F-RECON-01"]')
```

**预期返回**:
```json
{
  "assessments": [
    {
      "unit_id": "F-BDE-01",
      "unit_name": "蓝方第1合成旅",
      "firepower": 85.9,
      "maneuver": 73.1,
      "protection": 62.0,
      "command": 79.6,
      "logistics": 74.0,
      "total_index": 76.1,
      "grade": "B"
    },
    {
      "unit_id": "F-BDE-03",
      "unit_name": "蓝方装甲旅",
      "firepower": 91.5,
      "maneuver": 78.9,
      "protection": 75.5,
      "command": 81.2,
      "logistics": 75.0,
      "total_index": 81.4,
      "grade": "A"
    },
    {
      "unit_id": "F-ARTY-01",
      "unit_name": "蓝方炮兵旅",
      "firepower": 73.1,
      "maneuver": 60.3,
      "protection": 46.5,
      "command": 77.0,
      "logistics": 68.0,
      "total_index": 65.7,
      "grade": "B"
    },
    {
      "unit_id": "F-RECON-01",
      "unit_name": "蓝方侦察营",
      "firepower": 55.5,
      "maneuver": 68.3,
      "protection": 41.0,
      "command": 85.4,
      "logistics": 78.0,
      "total_index": 64.3,
      "grade": "B"
    }
  ],
  "count": 4
}
```

**五维能力评分说明**:
- **firepower（火力打击）**: 基于装备数量和训练水平计算，权重 0.30
- **maneuver（机动突击）**: 基于训练水平、士气和装备计算，权重 0.20
- **protection（防护抗毁）**: 基于装备数量和兵力规模计算，权重 0.15
- **command（指挥控制）**: 基于训练水平和士气计算，权重 0.15
- **logistics（后勤保障）**: 基于后勤保障就绪度计算，权重 0.20
- **total_index**: 五维加权总分（0-100 分制）
- **grade**: 基于 total_index 的等级（A/B/C/D/E）

### 步骤 2: 生成作战能力评估报告

**工具**: `generate_capability_report`
**参数**:
- `assessment`: 步骤 1 返回的 assessments 列表 JSON 字符串，或完整返回对象 `{"assessments": [...]}`

**调用示例**:
```python
generate_capability_report(assessment='{"assessments": [{"unit_id": "F-BDE-01", "firepower": 85.9, "maneuver": 73.1, "protection": 62.0, "command": 79.6, "logistics": 74.0, "total_index": 76.1}, {"unit_id": "F-BDE-03", "firepower": 91.5, "maneuver": 78.9, "protection": 75.5, "command": 81.2, "logistics": 75.0, "total_index": 81.4}, {"unit_id": "F-ARTY-01", "firepower": 73.1, "maneuver": 60.3, "protection": 46.5, "command": 77.0, "logistics": 68.0, "total_index": 65.7}, {"unit_id": "F-RECON-01", "firepower": 55.5, "maneuver": 68.3, "protection": 41.0, "command": 85.4, "logistics": 78.0, "total_index": 64.3}]}')
```

**预期返回**:
```json
{
  "report": {
    "unit_count": 4,
    "average_scores": {
      "firepower": 76.5,
      "maneuver": 70.2,
      "protection": 56.3,
      "command": 80.8,
      "logistics": 73.8
    },
    "average_total_index": 71.9,
    "overall_grade": "B",
    "strengths": ["command", "firepower"],
    "weaknesses": ["protection", "maneuver"]
  },
  "unit_details": [
    {
      "unit_id": "F-BDE-01",
      "firepower": 85.9,
      "maneuver": 73.1,
      "protection": 62.0,
      "command": 79.6,
      "logistics": 74.0,
      "total_index": 76.1
    }
  ]
}
```

**等级判定标准**:
- **A 级（优秀）**: total_index >= 80，部队具备全面作战能力
- **B 级（良好）**: total_index 60-79，部队具备基本作战能力，部分维度需加强
- **C 级（一般）**: total_index 40-59，部队作战能力受限，需重点补强
- **D 级（不足）**: total_index < 40，部队作战能力严重不足，不宜独立执行主攻任务

### 步骤 3: Agent 能力优劣势深度分析

**执行方式**: Agent 推理

Agent 基于步骤 2 的报告数据完成以下分析：

1. **优势能力分析**: 解读 strengths 字段中的优势维度
   - 分析优势维度的得分分布和来源（哪些部队贡献了该维度的高分）
   - 评估优势能力可支撑的作战行动类型（如火力优势支撑火力突击）

2. **薄弱环节分析**: 解读 weaknesses 字段中的劣势维度
   - 分析劣势维度的具体短板（哪些部队拉低了均分）
   - 评估薄弱环节对作战行动的制约影响
   - 提出针对性补强建议（如加强防护措施、调整任务分配）

3. **部队差异分析**: 对比各部队的 total_index 和 grade
   - 识别能力最强部队（适合主攻方向）
   - 识别能力最弱部队（适合辅助或防御任务）
   - 评估部队间能力差距是否影响协同作战

4. **任务适配建议**: 基于各部队能力特点建议任务分配
   - 火力优势部队适合突击/压制任务
   - 机动优势部队适合迂回/穿插任务
   - 防护优势部队适合阵地防御任务
   - 指挥优势部队适合担任协调/主指挥角色

## 产出规范

### 数据产出

#### 数据格式
```json
{
  "capability_summary": {
    "unit_count": 4,
    "average_total_index": 71.9,
    "overall_grade": "B",
    "average_scores": {
      "firepower": 76.5,
      "maneuver": 70.2,
      "protection": 56.3,
      "command": 80.8,
      "logistics": 73.8
    }
  },
  "strengths": ["command", "firepower"],
  "weaknesses": ["protection", "maneuver"],
  "unit_ranking": [
    {"unit_id": "F-BDE-03", "total_index": 81.4, "grade": "A"},
    {"unit_id": "F-BDE-01", "total_index": 76.1, "grade": "B"},
    {"unit_id": "F-ARTY-01", "total_index": 65.7, "grade": "B"},
    {"unit_id": "F-RECON-01", "total_index": 64.3, "grade": "B"}
  ],
  "task_recommendations": {
    "F-BDE-03": "能力A级，火力和机动评分最高，适合担任主攻方向突击力量",
    "F-BDE-01": "能力B级，火力评分突出，适合担任辅攻方向或火力支援",
    "F-ARTY-01": "能力B级，适合在后方提供火力支援，防护能力较弱需避免前出",
    "F-RECON-01": "能力B级，指挥评分最高，适合担任前沿侦察和目标指示任务"
  }
}
```

### 报告产出

#### 格式模板

我方参战力量综合作战能力评分为[分数]分，总体评级[等级]级（[等级描述]）。共评估[数量]个作战单位，五维能力中优势维度为[维度1]和[维度2]，薄弱环节为[维度1]和[维度2]。

各维度具体评分：火力[分数]分、机动[分数]分、防护[分数]分、指挥[分数]分、保障[分数]分。其中[最高维度]得分最高，表明我方在[能力描述]方面具备较强实力；[最低维度]得分最低，[影响分析]。

各部队能力差异方面，[最强部队]综合评分最高（[分数]分，[等级]级），适合担任[任务建议]；[最弱部队]综合评分相对较低（[分数]分，[等级]级），[使用建议]。整体部队间能力差距[评估]，[协同作战影响]。

#### 报告示例

我方参战力量综合作战能力评分为68.5分，总体评级B级（良好）。共评估24个作战单位，五维能力中优势维度为火力和防护，薄弱环节为保障和指挥。

各维度具体评分：火力76.2分、机动65.8分、防护71.5分、指挥62.3分、保障58.7分。其中火力得分最高，表明我方在火力打击方面具备较强实力，可发挥火力压制优势；保障得分最低，反映后勤保障能力存在短板，可能制约持续作战能力。

各部队能力差异方面，蓝方装甲旅综合评分最高（81.4分，A级），火力和机动评分突出，适合担任主攻方向突击力量；蓝方侦察营综合评分相对较低（64.3分，B级），但指挥维度评分最高（85.4分），适合担任前沿侦察和目标指示任务。整体部队间能力差距处于可接受范围，不影响协同作战的组织实施。

## 质量检查清单

- [ ] assess_friendly_combat_power 的 unit_ids 包含需评估的全部部队
- [ ] 返回的 assessments 数量与 count 一致
- [ ] 每个 unit 的五维评分（firepower/maneuver/protection/command/logistics）均在 0-100 范围内
- [ ] total_index 为五维加权总分，权重 0.30/0.20/0.15/0.15/0.20
- [ ] generate_capability_report 的 assessment 参数包含全部 assessments 数据
- [ ] overall_grade 与 average_total_index 对应正确（A>=80, B>=60, C>=40, D<40）
- [ ] strengths 和 weaknesses 分别包含得分最高和最低的两个维度
- [ ] 任务适配建议与各部队实际能力特点匹配
