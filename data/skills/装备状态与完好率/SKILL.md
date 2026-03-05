---
name: 装备状态与完好率
description: 查询我方参战部队的主要装备数量、类型、性能状态（在用/受损/毁坏），并计算各类装备的完好率和整体战备率，按装备类别进行分类统计，依据完好率阈值判定装备战备等级，为作战能力评估和后勤保障规划提供装备态势基础数据。
summary: 查询装备状态并计算完好率与战备等级(query_equipment_status, calculate_equipment_readiness)
---

# 装备状态与完好率分析

## 目的

查询我方参战部队的主要装备数量、类型、性能状态（在用/受损/毁坏），并计算各类装备的完好率和整体战备率，按装备类别进行分类统计，依据完好率阈值判定装备战备等级，为作战能力评估和后勤保障规划提供装备态势基础数据。

## 前置条件

- friendly-orbat 子技能已完成，已获取全部 unit_ids 列表
- unit_ids 来自 query_friendly_orbat 返回的 units 中各 unit 的 unit_id 字段

## 输入

| 输入 | 来源 | 说明 |
|------|------|------|
| unit_ids | friendly-orbat 产出 | 部队 ID 列表，如 `["F-BDE-01", "F-BDE-02", "F-BDE-03"]` |

## 工作流步骤

### 步骤 1: 查询装备状态

**工具**: `query_equipment_status`
**参数**:
- `unit_ids`: 部队 ID 列表 JSON 字符串

**调用示例**:
```python
query_equipment_status(unit_ids='["F-BDE-01", "F-BDE-02", "F-BDE-03", "F-ARTY-01", "F-AD-01"]')
```

**预期返回**:
```json
{
  "equipment_status": [
    {
      "equipment_id": "EQ-T96B",
      "unit_id": "F-BDE-01",
      "name": "96B主战坦克",
      "type": "tank",
      "total": 22,
      "operational": 20,
      "damaged": 2,
      "destroyed": 0,
      "readiness_rate": 0.91
    },
    {
      "equipment_id": "EQ-ZBD04",
      "unit_id": "F-BDE-01",
      "name": "04式步战车",
      "type": "ifv",
      "total": 60,
      "operational": 52,
      "damaged": 6,
      "destroyed": 2,
      "readiness_rate": 0.87
    },
    {
      "equipment_id": "EQ-T99A",
      "unit_id": "F-BDE-03",
      "name": "99A主战坦克",
      "type": "tank",
      "total": 44,
      "operational": 38,
      "damaged": 4,
      "destroyed": 2,
      "readiness_rate": 0.86
    },
    {
      "equipment_id": "EQ-PLZ05",
      "unit_id": "F-ARTY-01",
      "name": "05式155自行榴弹炮",
      "type": "self_propelled_howitzer",
      "total": 18,
      "operational": 16,
      "damaged": 2,
      "destroyed": 0,
      "readiness_rate": 0.89
    },
    {
      "equipment_id": "EQ-HQ9",
      "unit_id": "F-AD-01",
      "name": "红旗-9防空导弹",
      "type": "sam",
      "total": 8,
      "operational": 7,
      "damaged": 1,
      "destroyed": 0,
      "readiness_rate": 0.88
    }
  ],
  "count": 5
}
```

**关键字段说明**:
- `total`: 编制装备总数
- `operational`: 在用（可作战）数量
- `damaged`: 受损（可修复）数量
- `destroyed`: 毁坏（不可修复）数量
- `readiness_rate`: 单项完好率 = operational / total

### 步骤 2: 计算装备完好率

**工具**: `calculate_equipment_readiness`
**参数**:
- `status`: 步骤 1 返回的 equipment_status 列表 JSON 字符串，或完整返回对象 `{"equipment_status": [...]}`

**调用示例**:
```python
calculate_equipment_readiness(status='{"equipment_status": [{"unit_id": "F-BDE-01", "type": "tank", "total": 22, "operational": 20, "damaged": 2, "destroyed": 0}, {"unit_id": "F-BDE-01", "type": "ifv", "total": 60, "operational": 52, "damaged": 6, "destroyed": 2}, {"unit_id": "F-BDE-03", "type": "tank", "total": 44, "operational": 38, "damaged": 4, "destroyed": 2}, {"unit_id": "F-ARTY-01", "type": "self_propelled_howitzer", "total": 18, "operational": 16, "damaged": 2, "destroyed": 0}, {"unit_id": "F-AD-01", "type": "sam", "total": 8, "operational": 7, "damaged": 1, "destroyed": 0}]}')
```

**预期返回**:
```json
{
  "total_equipment": 152,
  "operational": 133,
  "damaged": 15,
  "destroyed": 4,
  "overall_readiness_rate": 0.875,
  "readiness_by_type": {
    "tank": 0.879,
    "ifv": 0.867,
    "self_propelled_howitzer": 0.889,
    "sam": 0.875
  }
}
```

### 步骤 3: Agent 战备等级判定与分析

**执行方式**: Agent 推理

Agent 基于步骤 2 返回的完好率数据完成以下分析：

1. **整体战备等级判定**: 依据 overall_readiness_rate 判定等级
   - **绿色（战备充分）**: 完好率 >= 0.85
   - **黄色（战备受限）**: 完好率 0.70 - 0.84
   - **红色（战备不足）**: 完好率 < 0.70

2. **分类装备分析**: 逐项检查 readiness_by_type 中各装备类型的完好率
   - 识别完好率低于 0.85 的装备类型，标记为需关注项
   - 识别完好率低于 0.70 的装备类型，标记为紧急修复项
   - 统计受损可修复数量，评估修复后可提升的完好率

3. **关键装备短板识别**: 重点关注以下类型装备的完好率
   - 主战装备（坦克、步战车）: 直接影响突击能力
   - 火力装备（自行火炮、火箭炮）: 直接影响火力打击能力
   - 防空装备（防空导弹、高炮）: 直接影响防空能力
   - 指挥通信装备: 直接影响指挥控制能力

## 产出规范

### 数据产出

#### 数据格式
```json
{
  "equipment_overview": {
    "total_equipment": 152,
    "operational": 133,
    "damaged": 15,
    "destroyed": 4,
    "overall_readiness_rate": 0.875,
    "readiness_grade": "绿色"
  },
  "readiness_by_type": {
    "tank": {"total": 66, "operational": 58, "readiness": 0.879, "grade": "绿色"},
    "ifv": {"total": 60, "operational": 52, "readiness": 0.867, "grade": "绿色"},
    "self_propelled_howitzer": {"total": 18, "operational": 16, "readiness": 0.889, "grade": "绿色"},
    "sam": {"total": 8, "operational": 7, "readiness": 0.875, "grade": "绿色"}
  },
  "attention_items": ["ifv 完好率 0.867 接近黄色阈值"],
  "critical_items": []
}
```

#### 数据示例
```json
{
  "equipment_overview": {
    "total_equipment": 508,
    "operational": 456,
    "damaged": 39,
    "destroyed": 13,
    "overall_readiness_rate": 0.898,
    "readiness_grade": "绿色"
  },
  "readiness_by_type": {
    "tank": {"total": 88, "operational": 78, "readiness": 0.886, "grade": "绿色"},
    "ifv": {"total": 115, "operational": 102, "readiness": 0.887, "grade": "绿色"},
    "self_propelled_howitzer": {"total": 36, "operational": 33, "readiness": 0.917, "grade": "绿色"},
    "mlrs": {"total": 12, "operational": 11, "readiness": 0.917, "grade": "绿色"},
    "sam": {"total": 20, "operational": 18, "readiness": 0.900, "grade": "绿色"},
    "spaag": {"total": 24, "operational": 23, "readiness": 0.958, "grade": "绿色"},
    "attack_helicopter": {"total": 18, "operational": 15, "readiness": 0.833, "grade": "黄色"},
    "scout_helicopter": {"total": 12, "operational": 11, "readiness": 0.917, "grade": "绿色"},
    "utility_helicopter": {"total": 12, "operational": 10, "readiness": 0.833, "grade": "黄色"}
  },
  "attention_items": [
    "attack_helicopter 完好率 0.833 处于黄色等级，2架受损、1架毁坏",
    "utility_helicopter 完好率 0.833 处于黄色等级，2架受损"
  ],
  "critical_items": []
}
```

### 报告产出

#### 格式模板

参战部队装备总量[数量]件（套），其中在用[数量]件，受损[数量]件，报废[数量]件。整体装备完好率为[比率]，战备等级评定为"[等级]"（[等级描述]）。

分类型看，[装备型号1]完好率[数值]（[等级]），[装备型号2]完好率[数值]（[等级]），[装备型号3]完好率[数值]（[等级]）。其中[关注装备]完好率偏低，处于[等级]等级，主要原因为[原因分析]。

需重点关注的装备短板为[关注项]，当前[数量]件处于受损状态，建议[处置建议]。整体装备战备状态[总结评估]，能够支撑[作战能力评估]。

#### 报告示例

参战部队装备总量508件（套），其中在用456件，受损39件，报废13件。整体装备完好率为89.8%，战备等级评定为"绿色"（良好）。

分类型看，96B主战坦克完好率88.6%（绿色），04式步战车完好率88.7%（绿色），PLZ-05自行火炮完好率91.7%（绿色），红旗-9防空导弹完好率90.0%（绿色），直-10武装直升机完好率83.3%（黄色），通用直升机完好率83.3%（黄色）。其中直升机类完好率偏低，处于黄色等级，主要原因为2架武装直升机和2架通用直升机处于维修状态、1架武装直升机已报废。

需重点关注航空装备短板，当前4架直升机处于受损待修状态，建议加快修复进度或从其他单位调配备份机组。整体装备战备状态良好，主战装备完好率均达绿色标准，能够支撑合成作战任务的遂行。

## 质量检查清单

- [ ] query_equipment_status 的 unit_ids 参数包含了 friendly-orbat 产出的全部部队 ID
- [ ] 返回的 equipment_status 记录数与 count 一致
- [ ] calculate_equipment_readiness 的 status 参数包含步骤 1 返回的全部装备记录
- [ ] overall_readiness_rate 计算正确：operational / total_equipment
- [ ] readiness_by_type 中所有装备类型均已覆盖，无遗漏
- [ ] 战备等级判定与完好率阈值对应正确（绿 >= 0.85, 黄 0.70-0.84, 红 < 0.70）
- [ ] 已识别所有低于绿色阈值的装备类型并列入关注项
