---
name: 部队位置信息获取
description: 精确查询作战区域内各级部队的实时位置坐标、运动方向及展开状态等空间信息，为态势图标绘和后续兵力分析提供关键的空间定位数据基础
summary: 部队实时位置数据查询(get_unit_positions)，含坐标、运动方向、展开状态
---

# 部队位置信息获取

## 目的

部队位置信息获取负责精确查询作战区域内各级部队的实时位置坐标、运动方向及展开状态等空间信息。该子技能为态势图标绘和后续兵力分析提供关键的空间定位数据基础，是战场态势获取中精度要求最高的数据采集环节。

在战场态势获取技能的整体工作流中，部队位置获取与全局概览获取和情报综合摘要获取并行执行，互不依赖。其产出数据是态势快照生成子技能的核心输入之一，所有部队位置将被转换为GeoJSON格式的空间要素。同时，位置数据也是下游"敌情分析"（敌方位置和运动趋势）、"我情分析"（我方部署态势）和"地理态势标绘"（态势图绘制）等技能的关键数据源。

位置数据的精确性和实时性对后续作战筹划具有重大影响。位置偏差可能导致火力打击坐标错误、机动路线规划失误或兵力部署判断偏差。特别是敌方部队位置的准确获取，直接关系到威胁评估和作战方案的针对性。

## 前置条件

- 查询部队范围已明确（全部或按编制层级/兵种筛选）
- 作战区域地理范围边界坐标已确定
- 位置信息精度要求已明确（精确至营级或连级）
- 战场信息系统位置数据链路正常

## 输入

| 输入 | 来源 | 说明 |
|------|------|------|
| 查询部队范围 | 任务需求/筛选条件 | 全部部队或按编制层级、兵种类型筛选 |
| 作战区域地理范围 | 上级指示/任务分析 | 边界坐标限定查询范围 |
| 位置精度要求 | 任务需求 | 精确至营级（默认）或连级 |

## 工作流步骤

### 步骤 1: 位置数据查询

调用 `get_unit_positions` 查询指定范围内所有已知部队的实时位置数据。

- 参数准备：构建查询范围（边界坐标）、部队筛选条件（阵营、兵种、编制层级）和精度要求
- 工具调用：`get_unit_positions(area_bounds, filter_criteria, precision_level)`
- 获取数据包括：
  - 敌我双方各级单位的精确经纬度坐标
  - 运动矢量（运动方向和速度，静止单位标注为0）
  - 展开状态（展开/机动/集结/后撤等）
  - 单位基本属性（编号、名称、阵营、兵种、编制层级）

### 步骤 2: 数据清洗与分类

对返回位置数据进行去重、去噪处理，按编制层级和阵营归属进行分类归整。

- 去重处理：同一单位可能从多个数据源获得位置报告，取最新或最高可信度的记录
- 去噪处理：过滤明显异常的位置数据（如超出作战区域的坐标、不合理的速度值等）
- 按阵营分类：我方部队、敌方部队、不明/中立方
- 按兵种分类：步兵、装甲、炮兵、防空、工兵、通信、后勤等
- 按编制层级分类：师级、旅/团级、营级、连级

分类统计示例：

| 分类维度 | 类别 | 数量 |
|----------|------|------|
| 阵营 | 我方 | 18个单位 |
| 阵营 | 敌方 | 12个单位 |
| 编制层级 | 师级 | 2 |
| 编制层级 | 旅/团级 | 8 |
| 编制层级 | 营级 | 20 |
| 兵种 | 步兵/合成 | 12 |
| 兵种 | 装甲 | 6 |
| 兵种 | 炮兵 | 5 |

### 步骤 3: 坐标格式标准化

将部队位置数据转换为标准地理坐标格式，为后续GeoJSON态势快照生成做好准备。

- 统一坐标系为WGS84 (EPSG:4326)
- 将各类坐标表示（军事坐标、UTM等）统一转换为经纬度格式
- 为每个单位位置数据附加完整属性字段，满足GeoJSON Feature要求
- 生成部队位置分类索引，支持后续按阵营、兵种、层级的快速检索

## 产出规范

### 数据产出

#### 数据格式
```json
{
  "unit_positions": {
    "query_metadata": {
      "area_bounds": "string — 查询范围",
      "timestamp": "string — 查询时间",
      "total_units_found": "number — 查询到的单位总数"
    },
    "friendly_units": [
      {
        "unit_id": "string — 部队标识编号",
        "unit_name": "string — 部队名称",
        "side": "string — 阵营(friendly)",
        "branch": "string — 兵种",
        "echelon": "string — 编制层级",
        "position": {
          "latitude": "number — 纬度",
          "longitude": "number — 经度"
        },
        "heading_deg": "number — 运动方向(度)",
        "speed_kmh": "number — 运动速度(km/h)",
        "status": "string — 展开/机动/集结/后撤",
        "last_updated": "string — 最后更新时间"
      }
    ],
    "enemy_units": [
      {
        "unit_id": "string",
        "unit_name": "string",
        "side": "string — 阵营(enemy)",
        "branch": "string",
        "echelon": "string",
        "position": {"latitude": "number", "longitude": "number"},
        "heading_deg": "number",
        "speed_kmh": "number",
        "status": "string",
        "confidence": "string — 位置可信度(高/中/低)",
        "last_updated": "string"
      }
    ],
    "classification_index": {
      "by_echelon": {"division": "number", "brigade": "number", "battalion": "number"},
      "by_branch": {"infantry": "number", "armor": "number", "artillery": "number", "air_defense": "number", "engineer": "number"}
    }
  }
}
```

#### 数据示例
```json
{
  "unit_positions": {
    "query_metadata": {
      "area_bounds": "41.00°N-41.45°N/123.20°E-123.80°E",
      "timestamp": "2024-03-15T05:50:00+08:00",
      "total_units_found": 30
    },
    "friendly_units": [
      {
        "unit_id": "FR-195BDE",
        "unit_name": "第195合成旅",
        "side": "friendly",
        "branch": "合成",
        "echelon": "旅",
        "position": {"latitude": 41.20, "longitude": 123.42},
        "heading_deg": 15,
        "speed_kmh": 0,
        "status": "展开",
        "last_updated": "2024-03-15T05:45:00+08:00"
      },
      {
        "unit_id": "FR-302ARTY",
        "unit_name": "炮兵302团",
        "side": "friendly",
        "branch": "炮兵",
        "echelon": "团",
        "position": {"latitude": 41.15, "longitude": 123.40},
        "heading_deg": 0,
        "speed_kmh": 0,
        "status": "展开",
        "last_updated": "2024-03-15T05:40:00+08:00"
      }
    ],
    "enemy_units": [
      {
        "unit_id": "EN-3MECHBDE",
        "unit_name": "敌第3机步旅",
        "side": "enemy",
        "branch": "机械化步兵",
        "echelon": "旅",
        "position": {"latitude": 41.28, "longitude": 123.45},
        "heading_deg": 0,
        "speed_kmh": 0,
        "status": "展开",
        "confidence": "高",
        "last_updated": "2024-03-15T05:30:00+08:00"
      },
      {
        "unit_id": "EN-12ARMBDE",
        "unit_name": "敌第12装甲旅",
        "side": "enemy",
        "branch": "装甲",
        "echelon": "旅",
        "position": {"latitude": 41.38, "longitude": 123.65},
        "heading_deg": 0,
        "speed_kmh": 0,
        "status": "集结",
        "confidence": "中",
        "last_updated": "2024-03-15T04:20:00+08:00"
      }
    ],
    "classification_index": {
      "by_echelon": {"division": 2, "brigade": 8, "battalion": 20},
      "by_branch": {"infantry": 12, "armor": 6, "artillery": 5, "air_defense": 4, "engineer": 3}
    }
  }
}
```

### 报告产出

#### 格式模板

我方部队：共获取[数量]个单位位置信息。[单位1]（[兵种]）位于[坐标]，状态[状态]，运动方向[方向]。敌方部队：共获取[数量]个已知单位位置信息。[单位1]（[兵种]）位于[坐标]，状态[状态]。位置数据分类统计：按编制层级——师级[数量]、旅/团级[数量]、营级[数量]。

#### 报告示例

我方部队：共获取18个单位位置信息。第195合成旅（合成）位于41.20°N/123.42°E，状态展开，运动方向北偏东15°；炮兵302团（远程火箭炮）位于41.15°N/123.40°E，状态展开。敌方部队：共获取12个已知单位位置信息。敌第3机步旅位于41.28°N/123.45°E，状态展开，位置可信度高；敌第12装甲旅位于41.38°N/123.65°E，状态集结，疑似准备机动，位置可信度中。位置数据分类统计：按编制层级——师级2、旅/团级8、营级20；按兵种——步兵/合成12、装甲6、炮兵5、防空4、工兵3。

## 质量检查清单
- [ ] 查询范围覆盖完整作战区域
- [ ] 所有已知的师/旅级以上单位均已获取位置
- [ ] 坐标数据已统一转换为WGS84格式
- [ ] 异常位置数据已过滤（超出区域、不合理速度等）
- [ ] 同一单位多源数据已去重
- [ ] 敌方单位位置可信度已逐一标注
- [ ] 运动状态（展开/机动/集结等）标注准确
- [ ] 分类索引覆盖阵营、兵种和编制层级三个维度
- [ ] 数据最后更新时间已逐单位标注
- [ ] 数据格式满足GeoJSON Feature转换要求
