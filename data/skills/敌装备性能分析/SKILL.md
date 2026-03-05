---
name: 敌装备性能分析
description: 查询敌方主要武器装备的型号和详细性能参数，并与我方对应装备进行逐项技术性能对比，评估敌我双方在射程、机动性、防护力、火力和重量等维度的技术优劣势，为战斗力评估和作战方案制定提供装备层面的定量分析依据。
summary: 查询敌装备性能参数并与我方装备逐项对比技术优劣势(query_equipment_specs, compare_equipment)
---

# 敌装备性能分析

## 目的

查询敌方主要武器装备的型号和详细性能参数，并与我方对应装备进行逐项技术性能对比，评估敌我双方在射程、机动性、防护力、火力和重量等维度的技术优劣势，为战斗力评估和作战方案制定提供装备层面的定量分析依据。

## 前置条件

- enemy-deployment 已完成，获得敌方装备 ID 清单（equipment_ids）
- enemy-system-analysis 已完成，了解各体系装备配置
- 已有我方对标装备数据

## 输入

| 输入 | 来源 | 说明 |
|------|------|------|
| equipment_ids | enemy-deployment 产出 | 从 orbat 各 unit 提取的装备 ID 列表，如 `["EQ-T80", "EQ-BMP2"]` |
| own_equipment | 我方装备数据库 | 我方对标装备的性能参数 JSON |

## 工作流步骤

### 步骤 1: 查询敌方装备性能参数

**工具**: `query_equipment_specs`
**参数**:
- `equipment_ids`: 装备 ID 列表 JSON 字符串，从 enemy-deployment 产出中提取

**调用示例**:
```python
query_equipment_specs(equipment_ids='["EQ-T80", "EQ-BMP2", "EQ-2S19", "EQ-BM21", "EQ-D30"]')
```

**预期返回**:
```json
{
  "equipment": [
    {
      "equipment_id": "EQ-T80",
      "name": "T-80主战坦克",
      "max_range_km": 4.0,
      "speed_kmh": 70,
      "armor_mm": 550,
      "firepower_index": 82,
      "weight_tons": 46.0
    },
    {
      "equipment_id": "EQ-BMP2",
      "name": "BMP-2步兵战车",
      "max_range_km": 3.5,
      "speed_kmh": 65,
      "armor_mm": 33,
      "firepower_index": 45,
      "weight_tons": 14.3
    },
    {
      "equipment_id": "EQ-2S19",
      "name": "2S19自行榴弹炮",
      "max_range_km": 29.0,
      "speed_kmh": 60,
      "armor_mm": 15,
      "firepower_index": 78,
      "weight_tons": 42.0
    }
  ],
  "count": 3
}
```

### 步骤 2: 敌我装备技术对比

**工具**: `compare_equipment`
**参数**:
- `own_equipment`: 我方装备 JSON 字符串，包含 name、max_range_km、speed_kmh、armor_mm、firepower_index、weight_tons 字段
- `enemy_equipment`: 敌方装备 JSON 字符串，结构同上（来自步骤 1 返回）

**调用示例**:
```python
compare_equipment(
    own_equipment='[{"name": "99A主战坦克", "max_range_km": 4.5, "speed_kmh": 80, "armor_mm": 700, "firepower_index": 90, "weight_tons": 58.0}, {"name": "04A步兵战车", "max_range_km": 4.0, "speed_kmh": 75, "armor_mm": 45, "firepower_index": 52, "weight_tons": 24.0}]',
    enemy_equipment='[{"name": "T-80主战坦克", "max_range_km": 4.0, "speed_kmh": 70, "armor_mm": 550, "firepower_index": 82, "weight_tons": 46.0}, {"name": "BMP-2步兵战车", "max_range_km": 3.5, "speed_kmh": 65, "armor_mm": 33, "firepower_index": 45, "weight_tons": 14.3}]'
)
```

**预期返回**:
```json
{
  "comparisons": [
    {
      "own_name": "99A主战坦克",
      "enemy_name": "T-80主战坦克",
      "dimensions": {
        "max_range_km": {"own_value": 4.5, "enemy_value": 4.0, "ratio": 1.13, "assessment": "我方优势"},
        "speed_kmh": {"own_value": 80, "enemy_value": 70, "ratio": 1.14, "assessment": "我方优势"},
        "armor_mm": {"own_value": 700, "enemy_value": 550, "ratio": 1.27, "assessment": "我方优势"},
        "firepower_index": {"own_value": 90, "enemy_value": 82, "ratio": 1.1, "assessment": "基本持平"},
        "weight_tons": {"own_value": 58.0, "enemy_value": 46.0, "ratio": 1.26, "assessment": "我方优势"}
      }
    },
    {
      "own_name": "04A步兵战车",
      "enemy_name": "BMP-2步兵战车",
      "dimensions": {
        "max_range_km": {"own_value": 4.0, "enemy_value": 3.5, "ratio": 1.14, "assessment": "我方优势"},
        "speed_kmh": {"own_value": 75, "enemy_value": 65, "ratio": 1.15, "assessment": "我方优势"},
        "armor_mm": {"own_value": 45, "enemy_value": 33, "ratio": 1.36, "assessment": "我方优势"},
        "firepower_index": {"own_value": 52, "enemy_value": 45, "ratio": 1.16, "assessment": "我方优势"},
        "weight_tons": {"own_value": 24.0, "enemy_value": 14.3, "ratio": 1.68, "assessment": "我方优势"}
      }
    }
  ],
  "count": 2
}
```

### 步骤 3: Agent 归纳技术优劣势

**执行方式**: Agent 推理

Agent 基于 compare_equipment 返回的对比矩阵，完成以下分析：

1. **逐维度汇总**: 统计各维度敌方优势/我方优势/持平的装备对数量
2. **关键差距识别**: 标注 ratio 偏离 1.0 最大的维度，识别敌方最突出的技术优势领域
3. **战术影响评估**: 将装备技术差距转化为战术层面影响（如射程优势意味着先敌开火能力，防护劣势意味着生存力不足）
4. **对策建议**: 基于技术优劣势提出装备运用对策

## 产出规范

### 数据产出

#### 输出格式
```json
{
  "enemy_equipment_summary": [
    {"equipment_id": "EQ-T80", "name": "T-80主战坦克", "category": "主战坦克", "max_range_km": 4.0, "firepower_index": 82}
  ],
  "comparison_matrix": [
    {
      "own_name": "99A主战坦克",
      "enemy_name": "T-80主战坦克",
      "dimensions": {
        "max_range_km": {"ratio": 1.13, "assessment": "我方优势"},
        "speed_kmh": {"ratio": 1.14, "assessment": "我方优势"},
        "armor_mm": {"ratio": 1.27, "assessment": "我方优势"},
        "firepower_index": {"ratio": 1.10, "assessment": "基本持平"},
        "weight_tons": {"ratio": 1.26, "assessment": "我方优势"}
      }
    }
  ],
  "advantage_summary": {
    "own_advantages": ["防护力", "机动速度", "射程"],
    "enemy_advantages": ["装备重量轻便"],
    "parity": ["火力指数"],
    "tactical_impact": "我方在装甲对抗中具有防护和射程优势，可利用先敌开火能力；敌装备较轻便，野战机动部署灵活性更高"
  }
}
```

#### 输出示例
```json
{
  "enemy_equipment_summary": [
    {"equipment_id": "EQ-T80", "name": "T-80主战坦克", "category": "主战坦克", "max_range_km": 4.0, "speed_kmh": 70, "armor_mm": 550, "firepower_index": 82, "weight_tons": 46.0},
    {"equipment_id": "EQ-BMP2", "name": "BMP-2步兵战车", "category": "步兵战车", "max_range_km": 3.5, "speed_kmh": 65, "armor_mm": 33, "firepower_index": 45, "weight_tons": 14.3},
    {"equipment_id": "EQ-2S19", "name": "2S19自行榴弹炮", "category": "自行火炮", "max_range_km": 29.0, "speed_kmh": 60, "armor_mm": 15, "firepower_index": 78, "weight_tons": 42.0}
  ],
  "comparison_matrix": [
    {
      "own_name": "99A主战坦克",
      "enemy_name": "T-80主战坦克",
      "dimensions": {
        "max_range_km": {"own_value": 4.5, "enemy_value": 4.0, "ratio": 1.13, "assessment": "我方优势"},
        "speed_kmh": {"own_value": 80, "enemy_value": 70, "ratio": 1.14, "assessment": "我方优势"},
        "armor_mm": {"own_value": 700, "enemy_value": 550, "ratio": 1.27, "assessment": "我方优势"},
        "firepower_index": {"own_value": 90, "enemy_value": 82, "ratio": 1.10, "assessment": "基本持平"},
        "weight_tons": {"own_value": 58.0, "enemy_value": 46.0, "ratio": 1.26, "assessment": "我方优势"}
      }
    },
    {
      "own_name": "04A步兵战车",
      "enemy_name": "BMP-2步兵战车",
      "dimensions": {
        "max_range_km": {"own_value": 4.0, "enemy_value": 3.5, "ratio": 1.14, "assessment": "我方优势"},
        "speed_kmh": {"own_value": 75, "enemy_value": 65, "ratio": 1.15, "assessment": "我方优势"},
        "armor_mm": {"own_value": 45, "enemy_value": 33, "ratio": 1.36, "assessment": "我方优势"},
        "firepower_index": {"own_value": 52, "enemy_value": 45, "ratio": 1.16, "assessment": "我方优势"},
        "weight_tons": {"own_value": 24.0, "enemy_value": 14.3, "ratio": 1.68, "assessment": "我方优势"}
      }
    }
  ],
  "advantage_summary": {
    "own_advantages": ["装甲防护力（均高于敌27%-36%）", "机动速度（均高于敌14%-15%）", "射程（均高于敌13%-14%）"],
    "enemy_advantages": ["装备重量轻便（敌坦克轻12吨，步战车轻近10吨），战术机动部署灵活"],
    "parity": ["火力指数（坦克火力基本持平）"],
    "tactical_impact": "我方装甲力量在正面对抗中具有显著防护和射程优势，应发挥先敌开火能力实施远距交战；敌装备轻便特点使其在复杂地形和快速部署中更灵活，需注意敌方利用地形实施侧翼迂回"
  }
}
```

### 报告产出

#### 格式模板

敌装备性能分析报告：经对敌方[数量]型主要武器装备的性能参数查询及敌我技术对比分析，现将装备性能评估情况报告如下。

敌方主要装备概况：敌方编配[装备类别1]型号为[名称]，最大射程[射程]公里，最大速度[速度]公里/时，装甲防护[防护]毫米，火力指数[指数]，战斗全重[重量]吨；[装备类别2]型号为[名称]，[参数描述]；[其他装备类似描述]。

敌我装备技术对比：在主战坦克领域，我方[我方型号]与敌方[敌方型号]对比，射程比为[比值]（[评估]），机动速度比为[比值]（[评估]），装甲防护比为[比值]（[评估]），火力指数比为[比值]（[评估]），重量比为[比值]（[评估]）。在步兵战车领域，[类似对比描述]。

综合技术优劣势评估：我方在[优势维度列举]方面具有明显优势，优势幅度在[范围]之间。敌方在[敌优势维度]方面占优，[具体描述]。在[持平维度]方面双方基本持平。上述装备技术差距在战术层面意味着[战术影响分析]，建议[对策建议]。

#### 报告示例

敌装备性能分析报告：经对敌方3型主要武器装备的性能参数查询及敌我技术对比分析，现将装备性能评估情况报告如下。

敌方主要装备概况：敌方编配主战坦克型号为T-80，最大射程4.0公里，最大速度70公里/时，装甲防护550毫米，火力指数82，战斗全重46.0吨；步兵战车型号为BMP-2，最大射程3.5公里，最大速度65公里/时，装甲防护33毫米，火力指数45，战斗全重14.3吨；自行火炮型号为2S19自行榴弹炮，最大射程29.0公里，最大速度60公里/时，装甲防护15毫米，火力指数78，战斗全重42.0吨。

敌我装备技术对比：在主战坦克领域，我方99A与敌方T-80对比，射程比为1.13（我方优势，4.5km对4.0km），机动速度比为1.14（我方优势，80km/h对70km/h），装甲防护比为1.27（我方优势，700mm对550mm），火力指数比为1.10（基本持平，90对82），重量比为1.26（我方较重，58.0吨对46.0吨）。在步兵战车领域，我方04A与敌方BMP-2对比，射程比1.14、机动速度比1.15、装甲防护比1.36、火力指数比1.16均为我方优势，重量比1.68显示我方车辆明显更重（24.0吨对14.3吨）。

综合技术优劣势评估：我方在装甲防护力（均高于敌27%-36%）、机动速度（均高于敌14%-15%）和射程（均高于敌13%-14%）方面具有明显优势。敌方在装备重量轻便方面占优，敌坦克较我方轻12吨，步战车轻近10吨，使其在野战条件下机动部署灵活性更高。在火力指数方面双方坦克基本持平。上述装备技术差距在战术层面意味着我方装甲力量在正面对抗中具有显著防护和射程优势，应充分发挥先敌开火能力实施远距交战；同时敌装备轻便特点使其在复杂地形和快速部署中更灵活，需高度注意敌方利用地形优势实施侧翼迂回和快速转移。

## 质量检查清单

- [ ] equipment_ids 覆盖 enemy-deployment 中所有 unit 的装备清单
- [ ] query_equipment_specs 返回的装备数量与请求 ID 数量一致
- [ ] compare_equipment 的我方和敌方装备均包含全部 5 个对比维度（max_range_km, speed_kmh, armor_mm, firepower_index, weight_tons）
- [ ] 对比 assessment 值与 ratio 阈值一致（>1.1 我方优势，<0.9 敌方优势，其余持平）
- [ ] 技术优劣势归纳覆盖所有对比维度，无遗漏
- [ ] 战术影响评估将技术数据转化为可操作的战术建议
