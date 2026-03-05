---
name: 社会人文环境分析
description: 查询和分析作战区域内的民用设施分布与平民人口密度，评估受保护目标的安全缓冲要求和附带损伤风险。为作战方案中的目标选择、火力限制区划定和民事协调计划提供社会环境数据支撑，确保作战行动符合人道主义要求和国际法规定。
summary: 民用设施分布与人口密度分析(query_civilian_facilities/analyze_population_density)
---

# 社会人文环境分析

## 目的
查询和分析作战区域内的民用设施分布与平民人口密度，评估受保护目标的安全缓冲要求和附带损伤风险。为作战方案中的目标选择、火力限制区划定和民事协调计划提供社会环境数据支撑，确保作战行动符合人道主义要求和国际法规定。

## 前置条件
- 已明确作战区域地理范围
- 已了解适用的国际人道主义法和交战规则（ROE）
- 上级已明确附带损伤容忍度和敏感区域限制

## 输入
| 输入 | 来源 | 说明 |
|------|------|------|
| area | 上级任务指令 | 作战区域名称，如"北部战区" |
| 设施类别 | 任务需求 | 关注的民用设施类型（医院、学校等） |
| 交战规则 | 上级指令 | 附带损伤限制等级和敏感目标清单 |

## 工作流步骤

### 步骤 1: 查询民用设施分布
**工具**: `query_civilian_facilities`
**参数**: area — 作战区域名称
**调用示例**:
```
query_civilian_facilities(area="北部战区")
```
**预期返回**:
```json
{
  "area": "北部战区",
  "facilities": [
    {"facility_id": "CF-001", "type": "hospital", "name": "市中心医院", "position": {"lat": 41.15, "lon": 123.45}, "population": 2500, "protected_status": true, "description": "三甲医院，日均门诊量2500人"},
    {"facility_id": "CF-002", "type": "school", "name": "第一中学", "position": {"lat": 41.18, "lon": 123.50}, "population": 3000, "protected_status": true, "description": "在校师生约3000人"}
  ],
  "count": 8
}
```

### 步骤 2: 分析人口密度分布
**工具**: `analyze_population_density`
**参数**: area — 同步骤 1
**调用示例**:
```
analyze_population_density(area="北部战区")
```
**预期返回**:
```json
{
  "area": "北部战区",
  "total_population": 185000,
  "facility_count": 8,
  "protected_facilities": 5,
  "estimated_area_km2": 420.5,
  "population_density_per_km2": 440.0,
  "facilities_by_type": {
    "hospital": {"count": 2, "population": 4500},
    "school": {"count": 3, "population": 8500},
    "religious": {"count": 1, "population": 500},
    "power_plant": {"count": 1, "population": 200},
    "water_treatment": {"count": 1, "population": 150}
  }
}
```

### 步骤 3: Agent 保护区缓冲计算与风险评估
**执行方式**: Agent 推理

Agent 综合民用设施和人口密度数据，执行以下分析：

**缓冲区半径标准（按设施类型）**:
| 设施类型 | 最小缓冲半径 | 扩展缓冲半径 | 依据 |
|----------|-------------|-------------|------|
| 医院（hospital） | 500m | 1000m | 红十字/红新月标志保护区 |
| 学校（school） | 300m | 600m | 儿童保护优先 |
| 宗教场所（religious） | 200m | 400m | 文化财产保护 |
| 供水设施（water_treatment） | 400m | 800m | 民生基础设施 |
| 发电设施（power_plant） | 300m | 600m | 民生基础设施 |
| 文化遗产（cultural_heritage） | 200m | 500m | 海牙公约保护 |
| 难民营（refugee_camp） | 500m | 1000m | 平民集中保护 |

**附带损伤风险评估框架**:
| 风险等级 | 判定条件 | 行动限制 |
|----------|----------|----------|
| 高风险 | 人口密度 > 500人/km2 或距保护设施 < 最小缓冲半径 | 禁止使用面杀伤武器，仅限精确制导弹药 |
| 中风险 | 人口密度 200-500人/km2 或距保护设施在缓冲范围内 | 限制火力使用，需逐目标附带损伤评估 |
| 低风险 | 人口密度 < 200人/km2 且远离保护设施 | 常规火力使用，执行标准附带损伤评估 |

Agent 应完成：
1. 为每个受保护设施标定缓冲区范围
2. 识别缓冲区重叠区域（高敏感区）
3. 评估各区域的附带损伤风险等级
4. 划定火力禁区和火力限制区
5. 提出平民疏散走廊建议

## 产出规范

### 数据产出

#### 数据格式
```json
{
  "civilian_assessment": {
    "area": "北部战区",
    "population_summary": {
      "total_population": 185000,
      "density_per_km2": 440.0,
      "protected_facilities_count": 5,
      "high_density_zones": ["城区中心", "工业区北侧"]
    },
    "buffer_zones": [
      {
        "facility": "市中心医院",
        "type": "hospital",
        "center": {"lat": 41.15, "lon": 123.45},
        "min_buffer_m": 500,
        "extended_buffer_m": 1000
      }
    ],
    "risk_assessment": {
      "high_risk_areas": ["城区中心 3km 范围"],
      "medium_risk_areas": ["工业区周边"],
      "low_risk_areas": ["北部山区", "西部开阔地"]
    },
    "fire_restrictions": {
      "no_fire_zones": ["医院周边 500m", "学校周边 300m"],
      "restricted_fire_zones": ["城区中心 — 仅限精确制导弹药"]
    },
    "recommendations": "建议在城区中心设立火力禁区，主攻方向避开人口密集区"
  }
}
```

#### 数据示例
```json
{
  "civilian_assessment": {
    "area": "北部战区",
    "population_summary": {
      "total_population": 185000,
      "density_per_km2": 440.0,
      "estimated_area_km2": 420.5,
      "protected_facilities_count": 5,
      "total_facilities_count": 8,
      "high_density_zones": ["城区中心", "工业区北侧"],
      "facilities_by_type": {"hospital": 2, "school": 3, "religious": 1, "power_plant": 1, "water_treatment": 1}
    },
    "buffer_zones": [
      {"facility": "市中心医院", "type": "hospital", "center": {"lat": 41.15, "lon": 123.45}, "min_buffer_m": 500, "extended_buffer_m": 1000},
      {"facility": "第一中学", "type": "school", "center": {"lat": 41.18, "lon": 123.50}, "min_buffer_m": 300, "extended_buffer_m": 600}
    ],
    "risk_assessment": {
      "high_risk_areas": ["城区中心3km范围（人口密度>500人/km2）"],
      "medium_risk_areas": ["工业区周边（人口密度200-500人/km2）"],
      "low_risk_areas": ["北部山区", "西部开阔地"]
    },
    "fire_restrictions": {
      "no_fire_zones": ["医院周边500m", "学校周边300m"],
      "restricted_fire_zones": ["城区中心 — 仅限精确制导弹药"]
    },
    "recommendations": "建议在城区中心设立火力禁区，主攻方向避开人口密集区，必要时开辟平民疏散走廊"
  }
}
```

### 报告产出

#### 格式模板

作战区域内分布有[总数]处重要民用设施，其中受保护设施[数量]处，按类型分布为医院[数量]处、学校[数量]处、宗教场所[数量]处、基础设施[数量]处。区域总人口约[人口数]，面积[面积]平方公里，人口密度约[密度]人/平方公里，高密度区域集中在[区域]。

主要敏感设施包括[设施1]（[位置]，[描述]）和[设施2]（[位置]，[描述]）。依据缓冲区标准，需划定禁火区[数量]处：[设施名称]周边[距离]范围为绝对禁火区，[设施名称]周边[距离]范围为火力限制区。

附带损伤风险评估：[高风险区域]为高风险区（[原因]），[中风险区域]为中风险区，[低风险区域]为低风险区。总体附带损伤风险等级为[等级]，作战行动须[约束要求]。建议[建议]。

#### 报告示例

作战区域内分布有8处重要民用设施，其中受保护设施5处，按类型分布为医院2处、学校3处、宗教场所1处、供水设施1处、发电设施1处。区域总人口约18.5万，面积420.5平方公里，人口密度约440人/平方公里，高密度区域集中在城区中心和工业区北侧。

主要敏感设施包括市中心医院（41.15°N/123.45°E，三甲医院，日均门诊量2500人，受保护）和第一中学（41.18°N/123.50°E，在校师生约3000人，受保护）。依据缓冲区标准，需划定禁火区2处：医院周边500米范围和学校周边300米范围为绝对禁火区，扩展至医院周边1000米和学校周边600米为火力限制区（仅限精确制导弹药）。

附带损伤风险评估：城区中心3公里范围为高风险区（人口密度超过500人/平方公里且多处受保护设施密集分布），工业区周边为中风险区，北部山区和西部开阔地为低风险区。总体附带损伤风险等级为中等，作战行动须避免对受保护设施造成直接损害，在高风险区禁止使用面杀伤武器，火力运用需逐目标进行附带损伤评估。建议主攻方向避开城区人口密集区，必要时提前开辟平民疏散走廊。

## 质量检查清单
- [ ] 已查询所有类型的民用设施（医院、学校、宗教场所、基础设施等）
- [ ] 人口密度数据已覆盖完整作战区域
- [ ] 每个受保护设施均已标定缓冲区半径
- [ ] 附带损伤风险等级划分与人口密度、设施距离数据一致
- [ ] 火力禁区和限制区边界明确可执行
- [ ] 已考虑缓冲区重叠形成的高敏感区域
- [ ] 平民疏散走廊建议避开预计交战区域
- [ ] 评估结论符合国际人道主义法基本原则
