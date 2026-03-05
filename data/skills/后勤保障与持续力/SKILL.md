---
name: 后勤保障与持续力
description: 评估我方参战部队的后勤保障能力，包括装备完好率、油料储备与补给能力、弹药和医疗物资保障状况，并根据各类物资的当前库存和战时消耗速率计算持续作战时间，识别保障瓶颈和限制因素，为作战方案的持续性评估和后勤保障计划编制提供数据支撑。
summary: 评估后勤保障能力并计算持续作战时间(assess_logistics_capability, calculate_sustainment_duration)
---

# 后勤保障与持续作战能力分析

## 目的

评估我方参战部队的后勤保障能力，包括装备完好率、油料储备与补给能力、弹药和医疗物资保障状况，并根据各类物资的当前库存和战时消耗速率计算持续作战时间，识别保障瓶颈和限制因素，为作战方案的持续性评估和后勤保障计划编制提供数据支撑。

## 前置条件

- friendly-orbat 子技能已完成，已获取全部 unit_ids 列表
- equipment-status 和 friendly-capability 已完成（本子技能位于依赖图下游）
- equipment-status 的装备完好率数据可作为交叉验证参考

## 输入

| 输入 | 来源 | 说明 |
|------|------|------|
| unit_ids | friendly-orbat 产出 | 部队 ID 列表，如 `["F-BDE-01", "F-BDE-02", "F-LOG-01"]` |
| consumption_rate | 作战计划参数 | 各物资类别每小时消耗速率，需根据作战强度预估 |

## 工作流步骤

### 步骤 1: 评估各类保障能力

**工具**: `assess_logistics_capability`
**参数**:
- `unit_ids`: 部队 ID 列表 JSON 字符串

**调用示例**:
```python
assess_logistics_capability(unit_ids='["F-BDE-01", "F-BDE-02", "F-BDE-03", "F-ARTY-01", "F-AD-01", "F-HELO-01", "F-LOG-01"]')
```

**预期返回**:
```json
{
  "unit_ids": ["F-BDE-01", "F-BDE-02", "F-BDE-03", "F-ARTY-01", "F-AD-01", "F-HELO-01", "F-LOG-01"],
  "equipment_readiness": 0.891,
  "equipment_total": 458,
  "equipment_operational": 408,
  "fuel_stock_liters": 535000,
  "fuel_capacity_liters": 700000,
  "fuel_fill_rate": 0.764,
  "depots": [
    {
      "depot_id": "FD-001",
      "name": "后方主油库",
      "position": {"lat": 40.00, "lon": 116.75},
      "capacity_liters": 500000,
      "current_stock_liters": 380000,
      "fuel_types": ["diesel", "aviation_kerosene"]
    },
    {
      "depot_id": "FD-002",
      "name": "前沿油料点A",
      "position": {"lat": 40.15, "lon": 117.00},
      "capacity_liters": 50000,
      "current_stock_liters": 35000,
      "fuel_types": ["diesel"]
    },
    {
      "depot_id": "FD-003",
      "name": "前沿油料点B",
      "position": {"lat": 40.10, "lon": 116.90},
      "capacity_liters": 50000,
      "current_stock_liters": 42000,
      "fuel_types": ["diesel"]
    },
    {
      "depot_id": "FD-004",
      "name": "航空油料站",
      "position": {"lat": 40.08, "lon": 116.85},
      "capacity_liters": 100000,
      "current_stock_liters": 78000,
      "fuel_types": ["aviation_kerosene"]
    }
  ],
  "fuel_specs": [
    {"vehicle_type": "tank", "fuel_type": "diesel", "tank_capacity_liters": 1200, "consumption_rate_lph": 180, "consumption_rate_lpkm": 4.5, "max_range_km": 450, "refuel_time_min": 30},
    {"vehicle_type": "ifv", "fuel_type": "diesel", "tank_capacity_liters": 500, "consumption_rate_lph": 80, "consumption_rate_lpkm": 2.2, "max_range_km": 600, "refuel_time_min": 15},
    {"vehicle_type": "helicopter", "fuel_type": "aviation_kerosene", "tank_capacity_liters": 1600, "consumption_rate_lph": 250, "consumption_rate_lpkm": 0, "max_range_km": 800, "refuel_time_min": 25}
  ]
}
```

**关键指标说明**:
- `equipment_readiness`: 装备综合完好率
- `fuel_stock_liters`: 当前油料总库存（升）
- `fuel_capacity_liters`: 油料总库容（升）
- `fuel_fill_rate`: 油料充盈率 = 库存 / 库容
- `depots`: 油料库点分布，含位置和库存详情
- `fuel_specs`: 各车型油料消耗参数，供计算持续时间参考

### 步骤 2: 计算持续作战时间

**工具**: `calculate_sustainment_duration`
**参数**:
- `logistics`: 当前保障资源 JSON，键为物资类别，值为当前库存量
- `consumption_rate`: 消耗速率 JSON，键为物资类别，值为每小时消耗量

**消耗速率参考值（中等强度作战）**:
| 物资类别 | 参考消耗速率 | 单位 | 说明 |
|----------|-------------|------|------|
| fuel_diesel | 8000 | 升/小时 | 装甲/机械化部队柴油消耗 |
| fuel_aviation | 2000 | 升/小时 | 陆航直升机航空煤油消耗 |
| ammo_main_gun | 120 | 发/小时 | 坦克主炮弹药消耗 |
| ammo_artillery | 200 | 发/小时 | 炮兵弹药消耗 |
| ammo_small_arms | 5000 | 发/小时 | 轻武器弹药消耗 |
| medical_supplies | 50 | 套/小时 | 战伤救治耗材消耗 |

**调用示例**:
```python
calculate_sustainment_duration(
    logistics='{"fuel_diesel": 457000, "fuel_aviation": 78000, "ammo_main_gun": 2400, "ammo_artillery": 4800, "ammo_small_arms": 180000, "medical_supplies": 1200}',
    consumption_rate='{"fuel_diesel": 8000, "fuel_aviation": 2000, "ammo_main_gun": 120, "ammo_artillery": 200, "ammo_small_arms": 5000, "medical_supplies": 50}'
)
```

**预期返回**:
```json
{
  "durations_hours": {
    "fuel_diesel": 57.1,
    "fuel_aviation": 39.0,
    "ammo_main_gun": 20.0,
    "ammo_artillery": 24.0,
    "ammo_small_arms": 36.0,
    "medical_supplies": 24.0
  },
  "limiting_factor": "ammo_main_gun",
  "max_sustainment_hours": 20.0
}
```

**返回字段说明**:
- `durations_hours`: 各物资类别按当前库存和消耗速率可持续的小时数
- `limiting_factor`: 最先耗尽的物资类别，即保障瓶颈
- `max_sustainment_hours`: 整体最大持续作战时间（受限于 limiting_factor）

### 步骤 3: Agent 保障态势综合分析

**执行方式**: Agent 推理

Agent 基于步骤 1 和步骤 2 的返回数据完成以下分析：

1. **油料保障评估**:
   - 分析 fuel_fill_rate 判断油料储备充足度（>= 0.80 充足，0.50-0.79 一般，< 0.50 不足）
   - 结合 depots 分布评估前沿补给能力（前沿油料点距作战区域的距离）
   - 根据 fuel_specs 估算各型车辆在当前油料下的最大行程

2. **弹药保障评估**:
   - 对比各弹药类型的持续时间，识别最短板
   - 评估弹药消耗与作战计划时间线的匹配度
   - 建议弹药补给优先级

3. **瓶颈因素分析**:
   - 分析 limiting_factor 对作战行动的具体影响
   - 评估是否需要调整作战方案以延长持续时间
   - 提出缓解措施建议（如调整消耗强度、请求补给、调配物资）

4. **持续作战时间线**:
   - 绘制各物资类别的耗尽时间线
   - 标注关键节点（如半量消耗点、紧急补给线）
   - 建议补给节奏和时间窗口

## 产出规范

### 数据产出

#### 数据格式
```json
{
  "logistics_overview": {
    "equipment_readiness": 0.891,
    "fuel_fill_rate": 0.764,
    "fuel_stock_liters": 535000,
    "fuel_adequacy": "一般"
  },
  "sustainment": {
    "max_hours": 20.0,
    "limiting_factor": "ammo_main_gun",
    "durations_by_category": {
      "fuel_diesel": 57.1,
      "fuel_aviation": 39.0,
      "ammo_main_gun": 20.0,
      "ammo_artillery": 24.0,
      "ammo_small_arms": 36.0,
      "medical_supplies": 24.0
    }
  },
  "bottleneck_analysis": "坦克主炮弹药为保障瓶颈，仅可持续20小时；航空煤油39小时；需在H+10前完成首次弹药补给",
  "resupply_recommendations": [
    "优先补给坦克主炮弹药，提升至48小时保障量",
    "协调航空煤油前送至前沿油料点",
    "在H+16前启动第二轮全品类补给"
  ]
}
```

### 报告产出

#### 格式模板

后勤保障方面，当前油料储备[数量]升（充盈率[比率]），油料储备充足度评定为"[等级]"。共有[数量]个保障节点，分布在[分布描述]。弹药储备方面，[弹药情况概述]。

以当前消耗速率（中等强度作战）计算，最大持续作战时间约为[小时]小时，受限于[limiting_factor]。各物资类别持续时间分别为：[物资1][时间]小时、[物资2][时间]小时、[物资3][时间]小时。[limiting_factor]将最先耗尽，成为保障瓶颈。

保障态势综合评估：[评估结论]。建议在[时间节点]前完成[补给措施1]，同时[补给措施2]，以延长持续作战能力至[目标时间]。油料补给网络方面，[前沿补给评估]，需[改进措施]。

#### 报告示例

后勤保障方面，当前油料储备535000升（充盈率76.4%），油料储备充足度评定为"一般"。共有4个保障节点，分布在后方主油库1个、前沿油料点2个、航空油料站1个。弹药储备方面，坦克主炮弹药2400发、炮兵弹药4800发、轻武器弹药180000发，医疗耗材1200套。

以当前消耗速率（中等强度作战）计算，最大持续作战时间约为20小时，受限于坦克主炮弹药。各物资类别持续时间分别为：柴油57.1小时、航空煤油39.0小时、坦克主炮弹药20.0小时、炮兵弹药24.0小时、轻武器弹药36.0小时、医疗耗材24.0小时。坦克主炮弹药将最先耗尽，成为保障瓶颈。

保障态势综合评估：油料储备尚可但弹药保障时间偏短，整体持续力受限于坦克主炮弹药仅20小时。建议在战斗发起前（H-6）完成首批坦克主炮弹药前送补给，将储备提升至48小时保障量，同时协调航空煤油前送至前沿油料点。油料补给网络方面，前沿油料点距主战方向约15公里，补给线路通畅，但需预置野战加油点以缩短补给周转时间。

## 质量检查清单

- [ ] assess_logistics_capability 的 unit_ids 包含全部需评估部队
- [ ] 返回的 equipment_readiness、fuel_stock_liters、fuel_fill_rate 数值合理
- [ ] depots 信息完整，包含所有油库/油料点
- [ ] calculate_sustainment_duration 的 logistics 参数中各物资类别库存数据来源可靠
- [ ] consumption_rate 参数中各消耗速率与预期作战强度匹配
- [ ] durations_hours 中各物资持续时间计算正确（库存 / 消耗速率）
- [ ] limiting_factor 确为持续时间最短的物资类别
- [ ] 保障瓶颈分析与作战计划时间要求对照一致
