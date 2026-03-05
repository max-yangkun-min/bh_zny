---
name: 敌兵力编制与部署分析
description: 查询和分析当面敌军的编制序列（ORBAT）、兵力规模和部署位置，结合地形数据研判部署态势，揭示敌军兵力重心、防御纵深、梯次配置和预备队部署等关键部署特征，为后续装备分析和战斗力评估提供基础数据支撑。
summary: 查询敌编制序列并分析部署态势、兵力重心与配置意图(query_enemy_orbat, analyze_deployment_pattern)
---

# 敌兵力编制与部署分析

## 目的

查询和分析当面敌军的编制序列（ORBAT）、兵力规模和部署位置，结合地形数据研判部署态势，揭示敌军兵力重心、防御纵深、梯次配置和预备队部署等关键部署特征，为后续装备分析和战斗力评估提供基础数据支撑。

## 前置条件

- 已明确查询区域范围
- 有可用的地形数据（用于部署态势分析）
- enemy-system-analysis 已完成（可并行执行）

## 输入

| 输入 | 来源 | 说明 |
|------|------|------|
| area | 上级任务指示 | 作战区域标识，如 `"北部战区"` |
| orbat | 步骤 1 返回 | query_enemy_orbat 返回的编制序列 JSON |
| terrain | 外部数据 | 地形格网数据 JSON，含 terrain_type 等字段 |

## 工作流步骤

### 步骤 1: 查询敌编制序列

**工具**: `query_enemy_orbat`
**参数**:
- `area`: 作战区域标识，示例 `"北部战区"`

**调用示例**:
```python
query_enemy_orbat(area="北部战区")
```

**预期返回**:
```json
{
  "area": "北部战区",
  "units": [
    {
      "unit_id": "EN-INF-01",
      "name": "第1机步旅",
      "type": "armor",
      "strength": 3200,
      "equipment_count": 120,
      "position": {"lat": 41.85, "lon": 123.40},
      "status": "deployed",
      "training_level": 72,
      "morale": 68,
      "equipment_ids": ["EQ-T80", "EQ-BMP2", "EQ-2S19"]
    },
    {
      "unit_id": "EN-INF-02",
      "name": "第2摩步旅",
      "type": "artillery",
      "strength": 2800,
      "equipment_count": 95,
      "position": {"lat": 41.60, "lon": 123.55},
      "status": "deployed",
      "training_level": 65,
      "morale": 62,
      "equipment_ids": ["EQ-BM21", "EQ-D30"]
    },
    {
      "unit_id": "EN-RES-01",
      "name": "预备队第1旅",
      "type": "armor",
      "strength": 2500,
      "equipment_count": 88,
      "position": {"lat": 41.30, "lon": 123.45},
      "status": "reserve",
      "training_level": 70,
      "morale": 66,
      "equipment_ids": ["EQ-T72", "EQ-BMP1"]
    }
  ],
  "count": 3
}
```

### 步骤 2: 分析部署态势

**工具**: `analyze_deployment_pattern`
**参数**:
- `orbat`: 步骤 1 返回的 units 列表 JSON 字符串
- `terrain`: 地形格网数据 JSON 字符串

**调用示例**:
```python
analyze_deployment_pattern(
    orbat='[{"unit_id": "EN-INF-01", "position": {"lat": 41.85, "lon": 123.40}, "status": "deployed", "strength": 3200}, {"unit_id": "EN-INF-02", "position": {"lat": 41.60, "lon": 123.55}, "status": "deployed", "strength": 2800}, {"unit_id": "EN-RES-01", "position": {"lat": 41.30, "lon": 123.45}, "status": "reserve", "strength": 2500}]',
    terrain='[{"terrain_type": "mountain", "elevation": 450}, {"terrain_type": "urban", "elevation": 120}, {"terrain_type": "plain", "elevation": 80}]'
)
```

**预期返回**:
```json
{
  "deployment_depth_km": 61.1,
  "deployment_width_km": 12.8,
  "pattern": "纵深梯次配置",
  "first_echelon_count": 2,
  "second_echelon_count": 1,
  "first_echelon_strength": 6000,
  "second_echelon_strength": 2500,
  "terrain_distribution": {
    "mountain": 1,
    "urban": 1,
    "plain": 1
  },
  "total_units": 3
}
```

### 步骤 3: Agent 提取装备 ID 清单并研判兵力重心

**执行方式**: Agent 推理

Agent 基于步骤 1 和步骤 2 的返回数据完成以下分析：

1. **装备 ID 提取**: 从每个 unit 的 `equipment_ids` 字段汇总全部装备 ID，供后续 enemy-equipment 子技能使用
2. **兵力重心研判**: 综合以下因素判断敌兵力重心方向：
   - 第一梯队兵力密度最高的方向
   - 主要装甲和火力部队的集中区域
   - 预备队位置指向的增援方向
3. **配置意图分析**: 根据 `pattern` 类型和梯次配置比例，推断敌方配置意图（进攻/防御/迟滞）

## 产出规范

### 数据产出

#### 输出格式
```json
{
  "orbat_summary": {
    "area": "北部战区",
    "total_units": 3,
    "total_strength": 8500,
    "unit_types": {"armor": 2, "artillery": 1}
  },
  "deployment": {
    "pattern": "纵深梯次配置",
    "depth_km": 61.1,
    "width_km": 12.8,
    "first_echelon": {"count": 2, "strength": 6000},
    "second_echelon": {"count": 1, "strength": 2500},
    "terrain_distribution": {"mountain": 1, "urban": 1, "plain": 1}
  },
  "equipment_ids": ["EQ-T80", "EQ-BMP2", "EQ-2S19", "EQ-BM21", "EQ-D30", "EQ-T72", "EQ-BMP1"],
  "center_of_gravity": "北部正面，以第1机步旅为核心的装甲突击力量",
  "disposition_intent": "纵深梯次防御，预备队位于纵深用于反击或增援"
}
```

#### 输出示例
```json
{
  "orbat_summary": {
    "area": "北部战区",
    "total_units": 3,
    "total_strength": 8500,
    "unit_types": {"armor": 2, "artillery": 1}
  },
  "deployment": {
    "pattern": "纵深梯次配置",
    "depth_km": 61.1,
    "width_km": 12.8,
    "first_echelon": {"count": 2, "strength": 6000},
    "second_echelon": {"count": 1, "strength": 2500},
    "terrain_distribution": {"mountain": 1, "urban": 1, "plain": 1}
  },
  "equipment_ids": ["EQ-T80", "EQ-BMP2", "EQ-2S19", "EQ-BM21", "EQ-D30", "EQ-T72", "EQ-BMP1"],
  "center_of_gravity": "北部正面41.85N/123.40E一线，以第1机步旅装甲集群为核心",
  "disposition_intent": "采用纵深梯次防御配置，前沿兵力比(71%)远高于纵深(29%)，预备队位于纵深41.30N用于机动反击"
}
```

### 报告产出

#### 格式模板

敌编制部署分析报告：当面敌军在[区域]方向展开[数量]个作战单位，总兵力约[人数]人，编制构成包括[类型及数量]。

部署态势方面，敌采取[部署模式]，防御纵深约[纵深]公里，正面宽度约[宽度]公里。第一梯队配置[数量]个单位，兵力约[人数]人，占总兵力的[百分比]，部署于[位置描述]一线；第二梯队（预备队）配置[数量]个单位，兵力约[人数]人，位于纵深[位置描述]地域。各部队地形利用情况为[地形分布描述]。

兵力重心研判：敌兵力重心位于[方向及坐标]，以[核心力量描述]为主要突击或防御支撑。预备队位置指向[增援方向]，具有[增援能力描述]。

配置意图分析：综合部署模式和梯次兵力比例判断，敌方配置意图为[意图研判]。从装备配置角度，敌方共编配[装备ID数量]类主要武器装备型号，其中[重点装备描述]，显示[装备配置意图]。

#### 报告示例

敌编制部署分析报告：当面敌军在北部战区方向展开3个旅级作战单位，总兵力约8500人，编制构成包括装甲部队2个旅（第1机步旅3200人、预备队第1旅2500人）和炮兵部队1个旅（第2摩步旅2800人）。

部署态势方面，敌采取纵深梯次配置，防御纵深约61.1公里，正面宽度约12.8公里。第一梯队配置2个单位（第1机步旅和第2摩步旅），兵力约6000人，占总兵力的71%，部署于41.85N至41.60N一线；第二梯队（预备队）配置1个单位（预备队第1旅），兵力约2500人，位于纵深41.30N/123.45E地域。各部队地形利用情况为山地、城市和平原各占据1个单位，形成多地形综合防御态势。

兵力重心研判：敌兵力重心位于北部正面41.85N/123.40E一线，以第1机步旅装甲集群为主要突击力量核心。该旅兵力3200人、装备120件，训练水平72分，是敌方战斗力最强的作战单元。预备队位于纵深41.30N，位置指向前沿与纵深之间，具备向第一梯队任一方向实施机动反击的能力。

配置意图分析：综合部署模式和梯次兵力比例判断，敌方采用纵深梯次防御配置，前沿兵力比（71%）远高于纵深（29%），显示其重点在于前沿防御、以预备队保障纵深反击弹性。从装备配置角度，敌方共编配7类主要武器装备型号（EQ-T80、EQ-BMP2、EQ-2S19、EQ-BM21、EQ-D30、EQ-T72、EQ-BMP1），其中第一梯队集中了T-80主战坦克和2S19自行榴弹炮等主战装备，显示前沿部队具备较强的装甲突击和火力支援能力。

## 质量检查清单

- [ ] query_enemy_orbat 返回的 units 列表完整记录
- [ ] analyze_deployment_pattern 的 orbat 参数包含所有 unit 的 position 和 status 字段
- [ ] 部署模式（pattern）与实际纵深/宽度数据逻辑一致
- [ ] 装备 ID 从所有 unit 中完整提取，无遗漏
- [ ] 兵力重心研判结合了兵力密度、装备类型和地理位置
- [ ] 第一梯队与第二梯队兵力比例计算正确
