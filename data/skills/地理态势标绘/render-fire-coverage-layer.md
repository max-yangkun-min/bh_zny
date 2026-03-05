# 火力覆盖图层渲染

## 目的

火力覆盖图层渲染工具负责将火力单元的射程参数和射击能力转化为直观的火力覆盖可视化图层，标绘各火力平台的有效射程覆盖圈、射击扇区和综合打击区域。该工具结合火力单元阵地位置、武器系统射程参数和地形遮蔽影响，精确计算实际可达的火力覆盖范围。

在GIS态势标绘流程中，火力覆盖图层是连接火力支援计划与空间态势认知的桥梁。它将火力参数数据转化为可视化的覆盖区域，为火力协调和目标分配提供空间分析支撑。上游依赖火力支援计划提供的火力单元清单和武器系统参数，以及地形分析图层（render-terrain-layer）提供的遮蔽数据；下游作为综合态势图合成的中间图层，叠加在地形图层之上、部队部署图层之下。

火力覆盖图层的精度直接关系到火力协调措施的有效性。覆盖盲区的遗漏可能导致目标分配疏漏，射程计算的误差可能造成火力支援不到位，覆盖重叠区域的标注不清可能引发重复打击或友军误伤。确保火力覆盖范围精确可靠是保障火力运用安全高效的基础。

## 前置条件

- 火力单元清单已确定，含阵地坐标和武器系统参数
- 地形遮蔽数据可用（来自 render-terrain-layer 或原始DEM数据）
- 射击扇区限制已明确（方位角范围、仰角范围）
- 显示模式已确认（单平台覆盖/综合覆盖/火力密度热力图）

## 输入

| 输入 | 来源 | 说明 |
|------|------|------|
| 火力单元清单 | 火力支援计划 | 单位番号、武器系统型号、阵地坐标 |
| 武器系统射程参数 | 装备数据库 | 最大射程、有效射程、最小射程 |
| 射击扇区限制 | 火力协调措施 | 方位角范围、仰角范围 |
| 地形遮蔽数据 | render-terrain-layer | 用于修正理论覆盖范围的地形遮蔽信息 |
| 显示模式设置 | 调用方指定 | 单平台覆盖/综合覆盖叠加/火力密度热力图 |

## 工作流步骤

### 步骤 1: 计算各平台射程覆盖区域

调用 `render_fire_coverage_layer`，传入火力单元数据和射程参数。工具逐平台计算射程覆盖范围：

- 输入参数：`fire_units[]`（火力单元列表，含 unit_id、weapon_type、position、max_range、effective_range、min_range）、`weapon_params[]`（武器参数列表）、`terrain_mask`（地形遮蔽数据）、`display_mode`（显示模式）
- 以阵地位置为圆心，按最大射程和有效射程分别生成覆盖圆弧几何形状
- 若存在射击扇区限制，裁剪为扇形区域（指定方位角范围内的弧段）

### 步骤 2: 地形遮蔽修正

工具结合地形遮蔽数据修正理论覆盖范围：

- 基于DEM数据进行视线分析，识别因山脊、高地等地形遮挡导致的火力盲区
- 从理论覆盖范围中剔除盲区多边形，生成实际可达火力覆盖区域
- 标注火力盲区位置和范围，提供盲区详情（遮挡地形名称、盲区面积）
- 修正后的覆盖范围通常小于理论射程圆，更贴近实战条件

### 步骤 3: 按显示模式生成图层

工具按指定显示模式生成对应的图层数据：

- **单平台独立显示**：各火力平台的覆盖范围独立渲染，不进行叠加
- **多平台叠加显示**：多个平台覆盖范围叠加，重叠区域加深颜色
- **火力密度热力图**：以网格方式统计各区域可覆盖的火力平台数量，生成火力密度热力图

输出GeoJSON FeatureCollection，包含覆盖区域多边形、射击扇区、火力盲区标注和统计数据。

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
        "type": "Polygon",
        "coordinates": []
      },
      "properties": {
        "feature_type": "string - 要素类型(coverage_area/sector/blind_spot/density_grid)",
        "unit_id": "string - 火力单元标识",
        "weapon_type": "string - 武器系统型号",
        "range_type": "string - 射程类型(max_range/effective_range)",
        "range_km": "number - 射程值(公里)",
        "azimuth_start": "number - 射击扇区起始方位角(度)",
        "azimuth_end": "number - 射击扇区终止方位角(度)",
        "coverage_area_sqkm": "number - 覆盖面积(平方公里)",
        "terrain_masked": "boolean - 是否经过地形遮蔽修正"
      }
    }
  ],
  "symbology": {
    "coverage_fill_color": "#FF000033",
    "coverage_stroke_color": "#FF0000",
    "range_circle_style": "dashed",
    "blind_spot_fill": "#80808044",
    "density_color_scale": ["#FFFF00", "#FF8800", "#FF0000"]
  },
  "coverage_stats": {
    "total_coverage_sqkm": "number",
    "overlap_area_sqkm": "number",
    "blind_spots_count": "number",
    "platforms_count": "number"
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
        "type": "Polygon",
        "coordinates": [[[123.42, 41.25], [123.45, 41.27], [123.48, 41.25], [123.48, 41.22], [123.45, 41.20], [123.42, 41.22], [123.42, 41.25]]]
      },
      "properties": {
        "feature_type": "coverage_area",
        "unit_id": "RED-ART302-1BTY",
        "weapon_type": "PLZ-05 155mm自行榴弹炮",
        "range_type": "effective_range",
        "range_km": 25,
        "azimuth_start": 0,
        "azimuth_end": 360,
        "coverage_area_sqkm": 78.5,
        "terrain_masked": true
      }
    },
    {
      "type": "Feature",
      "geometry": {
        "type": "Point",
        "coordinates": [123.42, 41.24]
      },
      "properties": {
        "feature_type": "fire_position",
        "unit_id": "RED-ART302-1BTY",
        "weapon_type": "PLZ-05 155mm自行榴弹炮",
        "unit_name": "炮兵302团第1火力连"
      }
    }
  ],
  "symbology": {
    "coverage_fill_color": "#FF000033",
    "coverage_stroke_color": "#FF0000",
    "range_circle_style": "dashed",
    "blind_spot_fill": "#80808044",
    "density_color_scale": ["#FFFF00", "#FF8800", "#FF0000"]
  },
  "coverage_stats": {
    "total_coverage_sqkm": 196.2,
    "overlap_area_sqkm": 38.7,
    "blind_spots_count": 3,
    "platforms_count": 3
  }
}
```

### 报告产出

#### 格式模板

### fire_coverage（火力覆盖）
要素概述: 标绘了我方火力单元的射程覆盖范围。标绘要素包括[火力单元描述]的有效射程覆盖圈（射程[射程]km，[多边形描述]）及各火力阵地位置点标注。综合覆盖范围覆盖前沿阵地前方约[纵深]公里纵深。符号样式: 覆盖区域红色半透明填充（#FF000033），阵地位置红色圆点标注。

#### 报告示例

### fire_coverage（火力覆盖）
要素概述: 标绘了我方火力单元的射程覆盖范围。标绘要素包括炮兵302团3个火力连的有效射程覆盖圈（射程25km，32边形近似）及各火力阵地位置点标注。综合覆盖范围覆盖前沿阵地前方约25公里纵深，存在3处因地形遮蔽导致的火力盲区。符号样式: 覆盖区域红色半透明填充（#FF000033），阵地位置红色圆点标注，火力盲区灰色半透明标注。

## 质量检查清单
- [ ] 所有火力单元均已标绘覆盖范围，无遗漏
- [ ] 射程参数（最大射程、有效射程）取值正确
- [ ] 射击扇区方位角限制正确应用
- [ ] 地形遮蔽修正已执行，盲区标注完整
- [ ] 覆盖区域多边形几何有效，无自交叉
- [ ] 火力阵地位置坐标准确
- [ ] 显示模式与调用方要求一致
- [ ] 覆盖面积统计数据准确
- [ ] 重叠区域可视化区分清晰
- [ ] GeoJSON格式规范，坐标系统一使用WGS84
- [ ] 符号样式与火力覆盖图层标准一致
