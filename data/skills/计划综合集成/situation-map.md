# 全局态势图生成

## 目的

全局作战态势图是将完整作战部署和行动方案以可视化方式呈现的综合地理信息产品。本子技能综合所有分计划的空间要素和地形数据，生成包含兵力部署、火力配置、机动路线、障碍设置、后勤布局等全要素的态势图数据，并通过GIS系统渲染为高质量的可视化态势图。

作为计划综合集成的第四个子技能，全局态势图生成与同步矩阵构建（sync-matrix）并行执行，二者均依赖冲突消解（conflict-resolution）后的计划数据。态势图生成的产出是作战命令拟制（order-drafting）的重要附件，为指挥员审查和批准作战计划提供直观全面的决策支持。

态势图的价值在于将分散在多份文字计划中的空间信息整合为统一的可视化产品。一幅高质量的全局态势图能够让指挥员在数秒内把握全局态势、发现部署漏洞、验证计划合理性，其直观性是任何文字描述无法替代的。

## 前置条件

- 冲突消解（conflict-resolution）已完成，各分计划的空间要素数据已最终确认
- 战场地形数据（DEM、地物地貌、道路水系）可用
- 敌方部署态势数据已确定
- 军事标号标准和图层定义规范已明确
- 工具 `generate_situation_map` 和 `render_gis_global_situation` 可调用

## 输入

| 输入 | 来源 | 说明 |
|------|------|------|
| 所有分计划空间要素数据 | 各专项计划（经冲突消解） | 部署位置、路线、区域等矢量数据 |
| 战场地形数据 | 战场环境分析技能 | 数字高程模型、地物地貌、道路水系 |
| 敌方部署态势数据 | 敌情分析技能 | 敌方阵地、兵力位置、预备队集结区 |
| 态势图标绘规范 | 军事标号标准 | 标号样式、图层定义、颜色规范 |

## 工作流步骤

### 步骤 1: 构建全要素态势图数据集

汇集所有分计划的空间要素，按军事标号标准转换为标准化态势图数据。

调用 `generate_situation_map(plans_spatial_data, terrain_data, enemy_disposition, symbol_standards)` 执行数据构建。

态势图包含的标准图层：

| 图层名称 | 包含要素 | 要素数量示例 |
|----------|----------|-------------|
| 敌方态势层 | 敌旅级/营级部署位置、防御阵地、预备队集结区 | 42个要素 |
| 我方部署层 | 各编组展开位置、出发阵地、集结区域 | 30个要素 |
| 火力配系层 | 炮兵阵地、射击区域、火力分界线、安全距离圈 | 14个要素 |
| 机动路线层 | 主路线、备选路线、补给保障点位 | 11个要素 |
| 区域边界层 | 各编组作战区域、协调线、限制线 | 8个要素 |

每个要素包含地理坐标、属性信息和标号样式。

### 步骤 2: GIS渲染与可视化

将态势图数据集加载至GIS渲染引擎，叠加地形底图进行多图层渲染。

调用 `render_gis_global_situation(situation_data, basemap_config)` 执行渲染。

渲染配置参数：
- **视口范围**: 覆盖全部作战区域的经纬度范围
- **比例尺**: 通常为1:50000（旅级作战）
- **底图类型**: 地形图，含等高线、道路、水系、建筑
- **图层叠加顺序**: 底图→区域边界→敌方态势→我方部署→火力配系→机动路线

生成支持多图层切换、缩放浏览的交互式地图产品。

### 步骤 3: 完整性检查

对渲染结果进行全面检查：

- 所有关键要素是否均已正确标绘
- 标号样式是否符合军事标号标准
- 坐标位置是否与各分计划数据一致
- 图层叠加关系是否合理（无遮挡关键信息）
- 图例是否完整且准确

## 产出规范

### 数据产出

#### 数据格式
```json
{
  "situation_map_data": {
    "layers": [
      {
        "layer_name": "string, 图层名称",
        "layer_type": "string, 图层类型(点/线/面)",
        "feature_count": "integer, 要素数量",
        "features": [
          {
            "feature_id": "string",
            "feature_type": "string, 要素类型",
            "coordinates": "string, 坐标(WGS-84)",
            "attributes": "object, 属性信息",
            "symbol_style": "string, 标号样式"
          }
        ]
      }
    ],
    "total_features": "integer, 要素总数"
  },
  "render_config": {
    "viewport": "string, 视口经纬度范围",
    "scale": "string, 比例尺",
    "basemap": "string, 底图类型"
  },
  "completeness_check": {
    "all_features_plotted": "boolean",
    "symbol_standard_compliance": "boolean",
    "coordinate_consistency": "boolean"
  }
}
```

#### 数据示例
```json
{
  "situation_map_data": {
    "layers": [
      {
        "layer_name": "敌方态势层",
        "layer_type": "mixed",
        "feature_count": 42,
        "features": [
          {
            "feature_id": "EN-3MIB-HQ",
            "feature_type": "敌旅指挥所",
            "coordinates": "41.75°N/123.40°E",
            "attributes": {"unit": "敌第3机步旅", "strength": "旅级"},
            "symbol_style": "APP-6D敌方旅指"
          },
          {
            "feature_id": "EN-DEF-LINE-1",
            "feature_type": "敌防御阵地",
            "coordinates": "41.82°N/123.35°E至41.82°N/123.45°E",
            "attributes": {"defense_type": "前沿防御", "depth": "2km"},
            "symbol_style": "APP-6D防御阵地"
          }
        ]
      },
      {
        "layer_name": "我方部署层",
        "layer_type": "mixed",
        "feature_count": 30,
        "features": [
          {
            "feature_id": "FR-195-1BN",
            "feature_type": "主攻群出发阵地",
            "coordinates": "41.85°N/123.38°E",
            "attributes": {"unit": "第195旅第1营", "role": "主攻"},
            "symbol_style": "APP-6D友方营级"
          }
        ]
      },
      {
        "layer_name": "火力配系层",
        "layer_type": "mixed",
        "feature_count": 14,
        "features": [
          {
            "feature_id": "FR-ART-302",
            "feature_type": "炮兵阵地",
            "coordinates": "41.88°N/123.36°E",
            "attributes": {"unit": "炮兵302团", "weapon": "152mm自行榴弹炮"},
            "symbol_style": "APP-6D炮兵阵地"
          }
        ]
      }
    ],
    "total_features": 105
  },
  "render_config": {
    "viewport": "41.65°N-41.95°N/123.15°E-123.50°E",
    "scale": "1:50000",
    "basemap": "地形图（含等高线、道路、水系）"
  },
  "completeness_check": {
    "all_features_plotted": true,
    "symbol_standard_compliance": true,
    "coordinate_consistency": true
  }
}
```

### 报告产出

#### 格式模板

态势图数据集包含[图层数量]个图层：[图层列表]。GIS渲染视口范围[经纬度范围]，比例尺[比例尺]。关键要素标绘完整性检查[结果]。

#### 报告示例

态势图数据集包含5个图层：敌方态势层（敌第3机步旅等3个旅部署位置、防御阵地、预备队集结区，共42个要素）、我方部署层（第195旅、第201旅等6个编组展开位置、出发阵地、集结区域，共30个要素）、火力配系层（炮兵302团阵地、射击区域、火力分界线、安全距离圈，共14个要素）、机动路线层（主路线、备选路线、保障点位，共11个要素）、区域边界层（各编组作战区域、协调线PL-ALPHA/PL-BRAVO、限制线，共8个要素）。GIS渲染视口范围41.65°N-41.95°N/123.15°E-123.50°E，比例尺1:50000。关键要素标绘完整性检查通过，全部105个地理要素均已正确标绘并与作战计划数据一致。

## 质量检查清单

- [ ] 所有分计划的空间要素均已纳入态势图数据集
- [ ] 图层划分逻辑清晰，敌我双方分层标绘
- [ ] 全部要素坐标与各分计划数据一致
- [ ] 标号样式符合军事标号标准
- [ ] 视口范围覆盖完整作战区域
- [ ] 比例尺选择适当（旅级1:50000）
- [ ] 图层叠加顺序合理，无关键信息遮挡
- [ ] 图例完整且与实际标绘一致
- [ ] 交互功能正常（图层切换、缩放浏览）
- [ ] 态势图可作为作战命令附件直接使用
