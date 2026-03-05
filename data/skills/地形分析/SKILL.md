---
name: 地形分析
description: 对作战区域的地貌特征、关键地形要素和车辆通行能力进行系统化分析。基于 OCOKA 框架（观察与射界、遮蔽与隐蔽、障碍物、关键地形、接近路线）从军事地形学视角评估地形对攻防双方行动的影响，为兵力部署和机动路线规划提供地形依据。
summary: 地形DEM查询与OCOKA框架分析(query_terrain_data/analyze_key_terrain/analyze_trafficability)
---

# 地形分析

## 目的
对作战区域的地貌特征、关键地形要素和车辆通行能力进行系统化分析。基于 OCOKA 框架（观察与射界、遮蔽与隐蔽、障碍物、关键地形、接近路线）从军事地形学视角评估地形对攻防双方行动的影响，为兵力部署和机动路线规划提供地形依据。

## 前置条件
- 已明确作战区域地理范围（区域标识或坐标边界）
- 已确定需要评估通行能力的车辆类型清单
- 上级作战任务已下达，明确进攻或防御方向

## 输入
| 输入 | 来源 | 说明 |
|------|------|------|
| area | 上级任务指令 | 作战区域名称，如"北部战区" |
| vehicle_types | 部队编成数据 | 需评估的车辆类型 JSON 列表 |
| 分析重点 | 任务需求 | 通行能力、制高点、隘口渡口等 |

## 工作流步骤

### 步骤 1: 查询地形基础数据
**工具**: `query_terrain_data`
**参数**: area — 作战区域名称
**调用示例**:
```
query_terrain_data(area="北部战区")
```
**预期返回**:
```json
{
  "area": "北部战区",
  "cells": [
    {
      "cell_id": "C001",
      "terrain_type": "山地",
      "elevation": 850,
      "slope": 25,
      "vegetation": "dense_forest",
      "trafficability": 0.35,
      "concealment": 0.8
    }
  ],
  "count": 12
}
```

### 步骤 2: 识别关键地形要素
**工具**: `analyze_key_terrain`
**参数**: area — 同步骤 1
**调用示例**:
```
analyze_key_terrain(area="北部战区")
```
**预期返回**:
```json
{
  "area": "北部战区",
  "key_terrain": [
    {
      "terrain_id": "KT001",
      "type": "制高点",
      "name": "凤凰岭",
      "position": {"lat": 41.2, "lon": 123.5},
      "elevation": 1050,
      "military_value": "高",
      "control_difficulty": "中"
    }
  ],
  "count": 5
}
```
关键地形类型包括：制高点、山隘口、河流渡口、桥梁、城镇要点、交通枢纽。

### 步骤 3: 分析车辆通行能力
**工具**: `analyze_trafficability`
**参数**: area, vehicle_types (JSON 字符串)
**调用示例**:
```
analyze_trafficability(area="北部战区", vehicle_types='["tank","ifv","apc","truck","jeep","artillery_sp","helicopter"]')
```
**预期返回**:
```json
{
  "area": "北部战区",
  "vehicle_trafficability": {
    "tank": {"passable_cells": 8, "impassable_cells": 4, "passability_rate": 0.67, "avg_trafficability": 0.62, "avg_concealment": 0.55},
    "ifv": {"passable_cells": 9, "impassable_cells": 3, "passability_rate": 0.75, "avg_trafficability": 0.62, "avg_concealment": 0.55},
    "helicopter": {"passable_cells": 12, "impassable_cells": 0, "passability_rate": 1.0, "avg_trafficability": 0.62, "avg_concealment": 0.55}
  },
  "total_cells": 12
}
```

### 步骤 4: Agent OCOKA 框架综合分析
**执行方式**: Agent 推理

Agent 基于以上三步工具返回数据，按 OCOKA 框架逐项分析：

1. **Observation and Fields of Fire（观察与射界）**: 根据高程和植被数据评估各区域的观察条件和射击覆盖范围，识别良好观察阵地
2. **Cover and Concealment（遮蔽与隐蔽）**: 利用 `concealment` 值评估各区域的隐蔽条件，识别适合隐蔽集结和机动的区域
3. **Obstacles（障碍物）**: 识别天然障碍物（河流、峡谷、陡坡），评估对机动的阻碍程度
4. **Key Terrain（关键地形）**: 综合 `analyze_key_terrain` 结果，评估各关键地形的战术价值和优先夺控顺序
5. **Avenues of Approach（接近路线）**: 结合通行能力数据规划可能的进攻和撤退路线

**通行能力分级标准**:
| 等级 | passability_rate 范围 | 含义 |
|------|----------------------|------|
| GO（可通行） | > 0.7 | 该车辆类型可自由机动 |
| SLOW-GO（限制通行） | 0.4 - 0.7 | 可通过但速度受限，需工程保障 |
| NO-GO（不可通行） | < 0.4 | 该车辆类型无法通过，需绕行或架桥 |

## 产出规范

### 数据产出

#### 数据格式
```json
{
  "terrain_assessment": {
    "area": "北部战区",
    "ocoka": {
      "observation": "区域西侧山脊线提供良好观察条件，东侧密林区视野受限",
      "cover_concealment": "平均隐蔽系数 0.55，密林区域达 0.8 以上",
      "obstacles": "两条主要河流构成天然障碍，南部峡谷不可通行",
      "key_terrain": ["凤凰岭（制高点，军事价值高）", "红石桥（渡口，控制难度中）"],
      "avenues_of_approach": ["北侧公路轴线（GO级别）", "东侧山间通道（SLOW-GO级别）"]
    },
    "trafficability_summary": {
      "tank": "SLOW-GO",
      "ifv": "GO",
      "truck": "GO",
      "helicopter": "GO"
    },
    "recommendations": "建议主攻方向选择东侧通道，利用密林隐蔽接近"
  }
}
```

#### 数据示例
```json
{
  "terrain_assessment": {
    "area": "北部战区",
    "ocoka": {
      "observation": "西侧山脊线海拔850-1050m，提供10km视野覆盖；东侧密林区concealment达0.8，视野受限至200m以内",
      "cover_concealment": "12个地形单元平均隐蔽系数0.55，其中4个密林单元达0.8以上，3个开阔地单元仅0.2",
      "obstacles": "两条东西走向主要河流（主河道宽度约50m）构成天然障碍，南部峡谷坡度超过45°不可通行",
      "key_terrain": ["凤凰岭（制高点，海拔1050m，军事价值高，控制难度中）", "红石桥（渡口，军事价值中，南北交通咽喉）", "303高地（观察哨位，军事价值中）"],
      "avenues_of_approach": ["北侧公路轴线（GO级别，通行率0.82）", "东侧山间通道（SLOW-GO级别，通行率0.58）"]
    },
    "trafficability_summary": {
      "tank": "SLOW-GO (0.58)",
      "ifv": "GO (0.75)",
      "truck": "GO (0.82)",
      "helicopter": "GO (1.0)"
    },
    "recommendations": "建议主攻方向选择北侧公路轴线，辅攻利用东侧山间通道密林隐蔽接近"
  }
}
```

### 报告产出

#### 格式模板

[area]作战区域地形以[地形类型]为主。经地形数据查询和关键地形识别，区域内共有[数量]处关键地形要素。其中[关键地形1]为[类型]，军事价值[评级]，位于[位置描述]；[关键地形2]为[类型]，[描述]。

通行能力方面，主战坦克通行等级为[GO/SLOW-GO/NO-GO]（通行率[数值]），步战车为[等级]（通行率[数值]），轮式卡车为[等级]（通行率[数值]），直升机[说明]。主要通行障碍为[障碍描述]。

基于OCOKA分析框架：观察条件方面[结论]；遮蔽隐蔽条件方面[结论]；障碍物方面[结论]；关键地形方面建议优先夺控[地形名称]；接近路线方面推荐[路线描述]。

综合评估：[地形对作战的总体影响评估和建议]。

#### 报告示例

北部战区作战区域地形以山地丘陵为主，间有河谷平原地带。经地形数据查询和关键地形识别，区域内共有6处关键地形要素。其中凤凰岭为制高点，海拔1050米，军事价值高，位于区域西北部，控制周边10公里视野；红石桥为渡口，军事价值中等，是南北交通的咽喉要道；303高地为观察哨位，军事价值中等。

通行能力方面，主战坦克通行等级为SLOW-GO（通行率0.58），步战车为GO（通行率0.75），轮式卡车为GO（通行率0.82），直升机不受地形限制（通行率1.0）。主要通行障碍为南侧峡谷（坡度超过45°）和两条东西走向河流（主河道宽约50米）。

基于OCOKA分析框架：观察条件方面，西侧山脊线海拔850-1050米，提供良好观察条件和10公里视野覆盖，东侧密林区视野受限至200米以内；遮蔽隐蔽条件方面，12个地形单元平均隐蔽系数0.55，密林区域达0.8以上，适合隐蔽集结；障碍物方面，两条主要河流构成天然障碍，南部峡谷不可通行；关键地形方面建议优先夺控凤凰岭制高点，控制该点即可获得区域制高优势；接近路线方面推荐北侧公路轴线（GO级别，通行率0.82）和东侧山间通道（SLOW-GO级别，可利用密林隐蔽）。

综合评估：地形总体有利于防御一方，进攻需充分利用北侧公路轴线的通行优势，辅攻方向可利用东侧密林区隐蔽接近，降低被敌方观察发现的概率。建议主攻方向选择北侧公路轴线，优先夺控凤凰岭制高点。

## 质量检查清单
- [ ] 已查询完整地形基础数据（cells 数量与区域范围匹配）
- [ ] 已识别所有关键地形要素并评估军事价值
- [ ] 已对所有指定车辆类型完成通行能力评估
- [ ] OCOKA 五项分析均有明确结论
- [ ] 通行能力分级（GO/SLOW-GO/NO-GO）与 passability_rate 阈值一致
- [ ] 关键地形按战术价值排列优先级
- [ ] 接近路线建议与通行能力数据一致
