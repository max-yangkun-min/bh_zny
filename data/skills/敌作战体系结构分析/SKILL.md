---
name: 敌作战体系结构分析
description: 对敌指挥、火力、信息、保障、防护五大作战体系实施系统化结构分析，识别各体系的构成要素、兵力装备配置和能力水平。通过分析体系间的信息流、指挥链和保障依赖关系，构建体系关联矩阵，定位关键节点并评估其功能权重，为后续弱点识别和打击规划奠定基础。
summary: 分析敌五大作战体系结构与能力，构建关联矩阵并识别关键节点(analyze_enemy_system)
---

# 敌作战体系结构分析

## 目的

对敌指挥、火力、信息、保障、防护五大作战体系实施系统化结构分析，识别各体系的构成要素、兵力装备配置和能力水平。通过分析体系间的信息流、指挥链和保障依赖关系，构建体系关联矩阵，定位关键节点并评估其功能权重，为后续弱点识别和打击规划奠定基础。

## 前置条件

- 已明确分析区域范围或敌方部队标识
- 已掌握基础敌方情报数据（信号情报、侦察情报等）

## 输入

| 输入 | 来源 | 说明 |
|------|------|------|
| area | 上级任务指示 | 作战区域标识，如 `"北部战区"` |
| system_type | 分析需求 | 五大体系类别：command/firepower/info/logistics/protection |
| 已有情报 | 情报系统 | 辅助 Agent 进行关联分析和关键节点识别 |

## 工作流步骤

### 步骤 1: 逐体系调用 analyze_enemy_system 获取五大体系数据

**工具**: `analyze_enemy_system`
**参数**:
- `area`: 作战区域标识，示例 `"北部战区"`
- `system_type`: 依次传入 `"command"`, `"firepower"`, `"info"`, `"logistics"`, `"protection"`

**调用示例**:
```python
# 依次对五大体系执行调用
analyze_enemy_system(area="北部战区", system_type="command")
analyze_enemy_system(area="北部战区", system_type="firepower")
analyze_enemy_system(area="北部战区", system_type="info")
analyze_enemy_system(area="北部战区", system_type="logistics")
analyze_enemy_system(area="北部战区", system_type="protection")
```

**预期返回**（以 command 体系为例）:
```json
{
  "area": "北部战区",
  "system_type": "command",
  "units": [
    {"unit_id": "EN-CMD-01", "type": "signal", "strength": 120, "equipment_count": 35, "training_level": 78, "morale": 72},
    {"unit_id": "EN-CMD-02", "type": "electronic_warfare", "strength": 85, "equipment_count": 22, "training_level": 80, "morale": 70}
  ],
  "unit_count": 2,
  "total_strength": 205,
  "total_equipment": 57,
  "avg_training_level": 79.0,
  "avg_morale": 71.0,
  "assessment": "强"
}
```

### 步骤 2: Agent 构建体系能力评级与关联矩阵

**执行方式**: Agent 推理

Agent 基于五次工具调用返回的数据，完成以下分析：

1. **体系能力评级**: 根据每个体系的 `assessment`（强/中/弱）、`avg_training_level`、`avg_morale`、`total_strength` 综合判定各体系能力等级
2. **体系关联矩阵**: 分析五大体系之间的依赖关系，构建如下矩阵：

| 支撑体系 \ 受支撑体系 | 指挥 | 火力 | 信息 | 保障 | 防护 |
|------------------------|------|------|------|------|------|
| 指挥 | - | 高 | 高 | 中 | 中 |
| 火力 | 低 | - | 低 | 低 | 中 |
| 信息 | 高 | 高 | - | 低 | 中 |
| 保障 | 中 | 高 | 中 | - | 高 |
| 防护 | 中 | 低 | 中 | 高 | - |

3. **信息流与指挥链路**: 标注各体系之间的信息传递方向和指挥隶属关系

### 步骤 3: Agent 识别关键节点并计算功能权重

**执行方式**: Agent 推理

Agent 从各体系 units 列表中识别关键节点，按以下方法计算功能权重：

- **关联度权重** (40%): 该节点被其他体系依赖的程度
- **不可替代性** (30%): 该节点功能是否有冗余备份
- **被毁影响度** (30%): 节点被摧毁后对体系整体效能的降级幅度

节点权重 = 关联度 x 0.4 + 不可替代性 x 0.3 + 被毁影响度 x 0.3

## 产出规范

### 数据产出

#### 输出格式
```json
{
  "systems": {
    "command": {"assessment": "强", "unit_count": 2, "total_strength": 205, "avg_training_level": 79.0},
    "firepower": {"assessment": "中", "unit_count": 5, "total_strength": 680, "avg_training_level": 68.0},
    "info": {"assessment": "强", "unit_count": 3, "total_strength": 240, "avg_training_level": 76.0},
    "logistics": {"assessment": "中", "unit_count": 4, "total_strength": 350, "avg_training_level": 62.0},
    "protection": {"assessment": "弱", "unit_count": 2, "total_strength": 180, "avg_training_level": 55.0}
  },
  "association_matrix": {
    "command->firepower": "高", "command->info": "高",
    "info->command": "高", "info->firepower": "高",
    "logistics->firepower": "高", "logistics->protection": "高"
  },
  "key_nodes": [
    {"unit_id": "EN-CMD-01", "system": "command", "function": "主指挥通信节点", "weight": 0.87, "destroy_impact": "指挥体系效能下降60%"},
    {"unit_id": "EN-INFO-02", "system": "info", "function": "核心电子战单元", "weight": 0.79, "destroy_impact": "信息体系效能下降45%"}
  ]
}
```

#### 输出示例
```json
{
  "systems": {
    "command": {"assessment": "强", "unit_count": 2, "total_strength": 205, "avg_training_level": 79.0, "avg_morale": 71.0},
    "firepower": {"assessment": "中", "unit_count": 5, "total_strength": 680, "avg_training_level": 68.0, "avg_morale": 65.0},
    "info": {"assessment": "强", "unit_count": 3, "total_strength": 240, "avg_training_level": 76.0, "avg_morale": 73.0},
    "logistics": {"assessment": "中", "unit_count": 4, "total_strength": 350, "avg_training_level": 62.0, "avg_morale": 60.0},
    "protection": {"assessment": "弱", "unit_count": 2, "total_strength": 180, "avg_training_level": 55.0, "avg_morale": 52.0}
  },
  "association_matrix": {
    "command->firepower": "高", "command->info": "高", "command->logistics": "中", "command->protection": "中",
    "firepower->command": "低", "firepower->protection": "中",
    "info->command": "高", "info->firepower": "高", "info->protection": "中",
    "logistics->command": "中", "logistics->firepower": "高", "logistics->info": "中", "logistics->protection": "高",
    "protection->command": "中", "protection->logistics": "高", "protection->info": "中"
  },
  "key_nodes": [
    {"unit_id": "EN-CMD-01", "system": "command", "function": "主指挥通信节点", "weight": 0.87, "destroy_impact": "指挥体系效能下降60%，火力和信息体系联动能力瘫痪"},
    {"unit_id": "EN-INFO-02", "system": "info", "function": "核心电子战单元", "weight": 0.79, "destroy_impact": "信息体系效能下降45%，指挥体系态势感知能力受损"},
    {"unit_id": "EN-LOG-01", "system": "logistics", "function": "主保障枢纽", "weight": 0.72, "destroy_impact": "保障体系效能下降50%，火力体系持续作战能力削弱"}
  ]
}
```

### 报告产出

#### 格式模板

敌作战体系分析报告：经对敌[区域]方向五大作战体系的系统分析，现将各体系结构与能力评估情况报告如下。

指挥体系能力评级为[评级]，由[数量]个单位、[兵力]人构成，平均训练水平[分数]分，士气[分数]分，[能力特点描述]。火力体系能力评级为[评级]，由[数量]个单位、[兵力]人构成，[能力特点描述]。信息体系能力评级为[评级]，由[数量]个单位、[兵力]人构成，[能力特点描述]。保障体系能力评级为[评级]，由[数量]个单位、[兵力]人构成，[能力特点描述]。防护体系能力评级为[评级]，由[数量]个单位、[兵力]人构成，[能力特点描述]。

体系关联分析方面，[体系A]对[体系B]的支撑关系为[等级]，[描述主要关联]。五大体系中，[最强体系]和[次强体系]构成敌方作战体系的核心支撑，[最弱体系]为明显短板。

关键节点识别方面，共识别[数量]个关键节点。首要关键节点为[节点名称]（[节点ID]），功能权重[权重值]，承担[功能描述]，被毁后[影响描述]。其次为[第二节点描述]。再次为[第三节点描述]。

#### 报告示例

敌作战体系分析报告：经对敌北部战区方向五大作战体系的系统分析，现将各体系结构与能力评估情况报告如下。

指挥体系能力评级为"强"，由2个单位、205人构成，平均训练水平79.0分，士气71.0分，具备较完善的指挥通信和电子战能力，是敌方体系运转的核心枢纽。火力体系能力评级为"中"，由5个单位、680人构成，兵力规模为各体系之最，但训练水平（68.0分）和士气（65.0分）均低于指挥和信息体系，整体火力输出能力受限于人员素质。信息体系能力评级为"强"，由3个单位、240人构成，训练水平76.0分、士气73.0分，电子侦察和态势感知能力较为突出，是敌方维持战场信息优势的关键。保障体系能力评级为"中"，由4个单位、350人构成，训练水平62.0分、士气60.0分，基本保障能力尚可但就绪率和人员素质偏低。防护体系能力评级为"弱"，由2个单位、180人构成，训练水平仅55.0分、士气52.0分，防护能力存在明显不足，是敌方体系中最薄弱的环节。

体系关联分析方面，指挥体系对火力和信息体系的支撑关系均为"高"，信息体系对指挥和火力体系的支撑同样为"高"，保障体系对火力和防护体系的支撑为"高"。五大体系中，指挥体系和信息体系构成敌方作战体系的核心支撑，二者相互依赖程度最高；防护体系为明显短板，一旦遭受打击将连带影响保障体系的安全运转。

关键节点识别方面，共识别3个关键节点。首要关键节点为主指挥通信节点（EN-CMD-01），功能权重0.87，承担全军指挥通信枢纽功能，被毁后指挥体系效能下降60%，火力和信息体系联动能力瘫痪。其次为核心电子战单元（EN-INFO-02），功能权重0.79，被毁后信息体系效能下降45%，指挥体系态势感知能力严重受损。再次为主保障枢纽（EN-LOG-01），功能权重0.72，被毁后保障体系效能下降50%，火力体系持续作战能力明显削弱。

## 质量检查清单

- [ ] 五大体系（command/firepower/info/logistics/protection）全部完成分析调用
- [ ] 各体系 assessment 评级值为"强"/"中"/"弱"之一，与 avg_training_level 阈值一致
- [ ] 体系关联矩阵覆盖所有有意义的跨体系依赖关系
- [ ] 关键节点识别不少于 3 个，权重计算方法一致
- [ ] 关键节点的被毁影响评估具体到体系效能下降百分比
