# 地形分析图层渲染

## 目的

地形分析图层渲染工具负责将地形数据转化为直观的军事地形分析可视化图层，标绘关键地形要素、通行能力评估和遮蔽条件分析结果。该工具综合数字高程模型（DEM）、地表覆盖数据和道路网络信息，生成包含等高线、坡度分级、通行能力热力图和遮蔽区域标注的专业军事地形图层。

在GIS态势标绘流程中，地形分析图层是所有其他图层的空间基础。它为火力覆盖图层提供遮蔽数据以修正理论射程，为路线图层提供通行能力评估以验证机动方案可行性，为部队部署图层提供关键地形标注以辅助阵地选择。作为综合态势图合成的底层图层，地形信息直接影响指挥员对战场地理环境的认知。

高质量的地形图层对下游消费者至关重要：通行能力评估的准确性直接影响机动计划的可行性判断，关键地形标注的完整性决定了指挥员能否准确识别制高点、隘口等战术要地，坡度分级的精度关系到火力阵地和观察哨选址的合理性。

## 前置条件

- 作战区域范围已明确定义（边界坐标或中心点加半径）
- 数字高程模型（DEM）数据源可用
- 地表覆盖分类数据可获取（植被、建筑、水系等）
- 通行能力评估参数已确认（车辆类型、季节、天气条件）

## 输入

| 输入 | 来源 | 说明 |
|------|------|------|
| 作战区域范围 | 调用方指定 | 边界坐标或中心点加半径 |
| 数字高程模型数据 | GIS数据库 | DEM数据源标识，用于地形分析 |
| 地表覆盖分类数据 | GIS数据库 | 植被、建筑、水系等地表覆盖类型 |
| 通行能力评估参数 | 部队机动计划 | 车辆类型、季节、天气条件 |
| 关键地形标注需求 | 战场环境分析 | 需标注的关键地形类型（制高点、隘口、渡口等） |

## 工作流步骤

### 步骤 1: 加载区域地形数据

调用 `render_terrain_layer`，传入作战区域范围和地形分析参数。工具加载对应区域的DEM和地表覆盖数据。

- 输入参数：`area_bounds`（区域边界坐标）、`dem_source`（DEM数据源标识）、`surface_data`（地表覆盖数据）、`mobility_params`（通行能力评估参数）、`key_terrain_types[]`（需标注的关键地形类型列表）
- 数据加载范围应比实际作战区域外扩10%，确保边缘区域分析完整

### 步骤 2: 执行地形分析计算

工具执行以下分析计算，将结果映射为分级色彩编码：

- **坡度分析**：基于DEM计算各网格单元坡度值，按军事地形分级标准分为平坦（<5°）、缓坡（5-15°）、中坡（15-30°）、陡坡（>30°）四级
- **通行能力计算**：综合坡度、地表覆盖和道路网络，按车辆类型评估各网格通行等级（GO/SLOW-GO/NO-GO）
- **遮蔽条件评估**：基于DEM和地表覆盖计算视线遮蔽区域和射击死角
- 分析结果以热力图网格形式输出，网格分辨率与比例尺匹配

### 步骤 3: 标注关键地形要素

工具识别并标注关键地形要素位置，生成包含地形分析结果的GeoJSON图层数据：

- 制高点标注：高于周围地形的控制性高地，标注高程值
- 隘口标注：山间通道和关键通行节点
- 渡口标注：水系可通行节点
- 遮蔽区域：标注大面积遮蔽区域边界

输出完整的GeoJSON FeatureCollection，含等高线Feature、坡度分级多边形、通行能力热力网格和关键地形点标注。

## 产出规范

### 数据产出

#### 数据格式
```json
{
  "type": "FeatureCollection",
  "features": [
    {
      "type": "Feature",
      "geometry": {
        "type": "Point",
        "coordinates": [123.45, 41.22]
      },
      "properties": {
        "feature_type": "string - 要素类型(key_terrain/contour/slope_zone/mobility_grid)",
        "terrain_type": "string - 地形类型(hilltop/pass/ford/ridge/forest)",
        "elevation": "number - 高程值(米)",
        "slope_grade": "string - 坡度等级(flat/gentle/moderate/steep)",
        "mobility_class": "string - 通行等级(GO/SLOW_GO/NO_GO)",
        "name": "string - 地形名称",
        "military_significance": "string - 军事意义描述"
      }
    }
  ],
  "symbology": {
    "key_terrain_symbol": "diamond",
    "key_terrain_color": "#008000",
    "mobility_colors": {
      "GO": "#00FF0066",
      "SLOW_GO": "#FFFF0066",
      "NO_GO": "#FF000066"
    },
    "contour_interval": 20,
    "contour_color": "#8B4513"
  },
  "legend": {
    "title": "地形分析图例",
    "items": []
  }
}
```

#### 数据示例
```json
{
  "type": "FeatureCollection",
  "features": [
    {
      "type": "Feature",
      "geometry": {
        "type": "Point",
        "coordinates": [123.52, 41.20]
      },
      "properties": {
        "feature_type": "key_terrain",
        "terrain_type": "hilltop",
        "elevation": 103,
        "name": "103高地",
        "military_significance": "控制性制高点，可观察并火力覆盖南侧2km纵深区域"
      }
    },
    {
      "type": "Feature",
      "geometry": {
        "type": "Polygon",
        "coordinates": [[[123.40, 41.18], [123.42, 41.18], [123.42, 41.20], [123.40, 41.20], [123.40, 41.18]]]
      },
      "properties": {
        "feature_type": "mobility_grid",
        "slope_grade": "gentle",
        "mobility_class": "GO",
        "surface_type": "grassland"
      }
    },
    {
      "type": "Feature",
      "geometry": {
        "type": "Point",
        "coordinates": [123.48, 41.15]
      },
      "properties": {
        "feature_type": "key_terrain",
        "terrain_type": "pass",
        "elevation": 67,
        "name": "清河隘口",
        "military_significance": "东西向山间通道，宽度约200m，可通行重型装甲车辆"
      }
    }
  ],
  "symbology": {
    "key_terrain_symbol": "diamond",
    "key_terrain_color": "#008000",
    "mobility_colors": {
      "GO": "#00FF0066",
      "SLOW_GO": "#FFFF0066",
      "NO_GO": "#FF000066"
    },
    "contour_interval": 20,
    "contour_color": "#8B4513"
  },
  "legend": {
    "title": "地形分析图例",
    "items": [
      {"symbol": "绿色菱形", "description": "关键地形要素"},
      {"symbol": "绿色色块", "description": "可通行区域(GO)"},
      {"symbol": "黄色色块", "description": "缓通行区域(SLOW-GO)"},
      {"symbol": "红色色块", "description": "不可通行区域(NO-GO)"}
    ]
  }
}
```

### 报告产出

#### 格式模板

### terrain（地形分析）
要素概述: 标绘了[区域]作战区域内的关键地形要素和地形网格通行能力分析结果。标绘要素包括[关键地形数]处关键地形点（[地形列表]）和[网格数]个地形分析网格（含坡度分级和通行能力色块）。符号样式: 关键地形以绿色菱形标注（#008000），通行能力网格按 GO（绿色）/ SLOW-GO（黄色）/ NO-GO（红色）三级色彩填充。

#### 报告示例

### terrain（地形分析）
要素概述: 标绘了北部战区作战区域内的关键地形要素和地形网格通行能力分析结果。标绘要素包括6处关键地形点（103高地制高点、红石桥渡口、清河隘口、北岭观察哨、东部密林区、西侧山脊线）和36个地形分析网格（含坡度分级和通行能力色块）。符号样式: 关键地形以绿色菱形标注（#008000），通行能力网格按 GO（绿色）/ SLOW-GO（黄色）/ NO-GO（红色）三级色彩填充。

## 质量检查清单
- [ ] 作战区域范围完整覆盖，边缘区域无截断
- [ ] DEM数据分辨率满足当前比例尺精度要求
- [ ] 坡度分级标准符合军事地形分级规范
- [ ] 通行能力评估考虑了车辆类型和季节天气因素
- [ ] 所有关键地形要素均已标注，名称和高程值正确
- [ ] 通行能力热力网格色彩编码一致（GO/SLOW-GO/NO-GO）
- [ ] 等高线间隔设置合理，与比例尺匹配
- [ ] GeoJSON格式规范，坐标系统一使用WGS84
- [ ] 图例信息完整，色彩编码释义清晰
- [ ] 地形分析结果与实际地形数据一致，无计算错误
- [ ] 遮蔽条件评估结果标注清晰，可供火力覆盖图层引用
