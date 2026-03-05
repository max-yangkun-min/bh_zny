---
name: 态势快照生成
description: 将前序获取的各类态势数据综合整合，生成标准化的GeoJSON格式态势快照文件，供GIS系统渲染初始态势图，确保所有态势要素以统一格式呈现，满足军用态势标图规范
summary: 标准化GeoJSON态势快照生成(get_situation_snapshot)，整合兵力部署、地形和情报信息为多图层格式
---

# 态势快照生成

## 目的

态势快照生成负责将前序获取的各类态势数据综合整合，生成标准化的GeoJSON格式态势快照文件，供GIS系统渲染初始态势图。该子技能是态势获取阶段的数据汇聚和格式化输出环节，确保所有态势要素以统一格式呈现，满足军用态势标图规范。

在战场态势获取技能的整体工作流中，态势快照生成是最后执行的子技能，依赖全局概览获取、部队位置获取和情报综合摘要获取三个子技能的全部产出。其输出的GeoJSON态势快照是整个战场态势获取技能的最终标准化产物，将直接供给"地理态势标绘"技能进行可视化渲染，同时也作为后续各分析技能的空间数据底图。

态势快照的格式规范性和要素完整性决定了后续GIS渲染和空间分析的质量。图层分层不当将导致态势图可读性差，坐标精度不足将导致空间分析结果偏差，要素属性缺失将导致后续按条件筛选和查询功能失效。

## 前置条件

- battlefield-overview 子技能已完成，全局态势概览数据已获取
- unit-positions 子技能已完成，各级部队位置数据集已获取
- intelligence-summary 子技能已完成，情报综合摘要数据已获取
- GeoJSON输出参数配置已确定（坐标系、图层规则、符号标准）

## 输入

| 输入 | 来源 | 说明 |
|------|------|------|
| 战场全局态势概览数据 | battlefield-overview子技能 | 战线、控制区域、兵力集团部署概况 |
| 各级部队位置数据集 | unit-positions子技能 | 敌我双方各级部队的精确坐标和状态 |
| 情报综合摘要数据 | intelligence-summary子技能 | 敌方动态、异常事件、关键情报要素 |
| 环境数据 | 战场环境分析/系统数据 | 地形、气象、电磁等背景图层数据 |
| GeoJSON输出参数配置 | 系统配置 | 坐标系、图层分层规则、军标符号标准 |

## 工作流步骤

### 步骤 1: 数据整合与快照生成

调用 `get_situation_snapshot` 将所有已获取的态势数据整合为统一的GeoJSON格式态势快照。

- 参数准备：汇总前序三个子技能的全部产出数据，构建统一的输入数据包
- 工具调用：`get_situation_snapshot(overview_data, unit_positions, intelligence_data, env_data, output_config)`
- 将兵力部署、装备状态、环境条件等异构数据转换为GeoJSON Feature对象
- 为每个Feature附加完整的properties属性（单位名称、阵营、兵种、状态、时间戳等）
- 将战线、控制区域等线面要素转换为LineString和Polygon几何类型

### 步骤 2: 图层分层组织

按照军用态势标图规范对各类要素进行图层分层。

- 标准图层划分：
  - 敌方兵力层：敌方各级部队位置、运动方向、已知装备配置
  - 我方兵力层：我方各级部队位置、展开态势、指挥所位置
  - 战线控制层：前沿战线、控制区域边界、争夺地带
  - 地形层：关键高地、河流、道路网、桥梁等地形要素
  - 气象层：当前天气条件、能见度、风向风速
  - 电磁层：已知电磁信号源、干扰区域、通信覆盖
- 各图层独立存储，支持按需加载和叠加显示
- 确保图层间的空间参考统一

图层结构示例：

| 图层名称 | 要素类型 | 要素数量 | 几何类型 |
|----------|----------|---------|---------|
| 敌方兵力 | 部队位置 | 12 | Point |
| 我方兵力 | 部队位置 | 18 | Point |
| 战线控制 | 战线/区域 | 5 | Line/Polygon |
| 地形 | 地形要素 | 80 | Mixed |
| 气象 | 气象格点 | 25 | Polygon |
| 电磁 | 信号源 | 6 | Point/Polygon |

### 步骤 3: 格式校验与元数据生成

对生成的GeoJSON快照执行格式校验，生成快照元数据。

- 校验GeoJSON格式规范性：FeatureCollection结构完整、各Feature的geometry和properties字段合规
- 校验坐标精度：经纬度小数位数满足要求（通常至少5位小数）
- 校验要素属性完整性：所有必填属性字段无空值
- 生成快照元数据：生成时间、数据来源列表、覆盖范围、各图层要素统计
- 执行空间拓扑校验：检查是否存在自相交多边形、重复节点等拓扑错误

## 产出规范

### 数据产出

#### 数据格式
```json
{
  "situation_snapshot": {
    "geojson": {
      "type": "FeatureCollection",
      "features": [
        {
          "type": "Feature",
          "geometry": {
            "type": "string — Point/LineString/Polygon",
            "coordinates": "array — 坐标数组"
          },
          "properties": {
            "layer": "string — 所属图层",
            "unit_id": "string — 单位标识(如适用)",
            "name": "string — 要素名称",
            "side": "string — 阵营",
            "type": "string — 要素类型",
            "status": "string — 状态",
            "timestamp": "string — 数据时间"
          }
        }
      ]
    },
    "layers": [
      {
        "layer_name": "string — 图层名称",
        "feature_count": "number — 要素数量",
        "geometry_types": ["string — 几何类型列表"]
      }
    ],
    "metadata": {
      "generated_at": "string — 生成时间",
      "crs": "string — 坐标参考系",
      "bounds": {"north": "number", "south": "number", "east": "number", "west": "number"},
      "total_features": "number — 总要素数",
      "data_sources": ["string — 数据来源列表"],
      "feature_summary": {
        "enemy_units": "number",
        "friendly_units": "number",
        "environment_features": "number"
      }
    }
  }
}
```

#### 数据示例
```json
{
  "situation_snapshot": {
    "geojson": {
      "type": "FeatureCollection",
      "features": [
        {
          "type": "Feature",
          "geometry": {
            "type": "Point",
            "coordinates": [123.45, 41.28]
          },
          "properties": {
            "layer": "敌方兵力",
            "unit_id": "EN-3MECHBDE",
            "name": "敌第3机步旅",
            "side": "enemy",
            "type": "mechanized_infantry",
            "status": "展开",
            "timestamp": "2024-03-15T05:30:00+08:00"
          }
        },
        {
          "type": "Feature",
          "geometry": {
            "type": "Point",
            "coordinates": [123.42, 41.20]
          },
          "properties": {
            "layer": "我方兵力",
            "unit_id": "FR-195BDE",
            "name": "第195合成旅",
            "side": "friendly",
            "type": "combined_arms",
            "status": "展开",
            "timestamp": "2024-03-15T05:45:00+08:00"
          }
        }
      ]
    },
    "layers": [
      {"layer_name": "敌方兵力", "feature_count": 12, "geometry_types": ["Point"]},
      {"layer_name": "我方兵力", "feature_count": 18, "geometry_types": ["Point"]},
      {"layer_name": "战线控制", "feature_count": 5, "geometry_types": ["LineString", "Polygon"]},
      {"layer_name": "地形", "feature_count": 80, "geometry_types": ["Point", "LineString", "Polygon"]},
      {"layer_name": "气象", "feature_count": 25, "geometry_types": ["Polygon"]},
      {"layer_name": "电磁", "feature_count": 6, "geometry_types": ["Point", "Polygon"]}
    ],
    "metadata": {
      "generated_at": "2024-03-15T06:00:00+08:00",
      "crs": "WGS84/EPSG:4326",
      "bounds": {"north": 41.45, "south": 41.00, "east": 123.80, "west": 123.20},
      "total_features": 146,
      "data_sources": ["battlefield_overview", "unit_positions", "intelligence_summary", "terrain_db", "weather_service"],
      "feature_summary": {
        "enemy_units": 12,
        "friendly_units": 18,
        "environment_features": 116
      }
    }
  }
}
```

### 报告产出

#### 格式模板

已生成标准化GeoJSON态势快照，包含[数量]个图层：[图层列表]。快照要素统计：总要素数[数量]，其中敌方单位[数量]、我方单位[数量]、环境要素[数量]。快照元数据：坐标系[坐标系]，覆盖范围[边界坐标]，生成时间[时间]。

#### 报告示例

已生成标准化GeoJSON态势快照，包含6个图层：敌方兵力层、我方兵力层、战线控制层、地形层、气象层、电磁层。快照要素统计：总要素数146，其中敌方单位12（含敌第3机步旅41.28°N/123.45°E、敌第12装甲旅41.38°N/123.65°E等）、我方单位18（含第195旅41.20°N/123.42°E、炮兵302团41.15°N/123.40°E等）、环境要素116。快照元数据：坐标系WGS84/EPSG:4326，覆盖范围41.00°N-41.45°N/123.20°E-123.80°E，生成时间2024-03-15T06:00:00+08:00。

## 质量检查清单
- [ ] 前序三个子技能的数据全部纳入快照
- [ ] GeoJSON格式通过规范性校验
- [ ] 坐标系统一为WGS84/EPSG:4326
- [ ] 所有Feature的geometry和properties字段完整
- [ ] 图层分层符合军用态势标图规范
- [ ] 各图层要素数量统计正确
- [ ] 坐标精度满足要求（至少5位小数）
- [ ] 快照元数据完整（生成时间、数据来源、覆盖范围）
- [ ] 无拓扑错误（自相交多边形、重复节点等）
- [ ] 快照文件可被标准GIS工具正确加载和渲染
