# 综合态势图合成

## 目的

综合态势图合成工具负责将多个独立图层叠加合成为完整的综合作战态势图，是GIS态势标绘技能集的最终集成输出环节。该工具按照图层优先级和显示规则，将部队部署、地形分析、火力覆盖、机动路线和区域划分等图层有序叠加，并配置统一的视口范围、坐标网格和图例信息。

在整个GIS态势标绘流程中，综合态势图合成是唯一依赖前序所有图层渲染子技能产出的汇聚节点。它将各独立图层融合为统一的多维态势展示，直接服务于各级指挥员的战场态势认知需求。上游依赖 render-unit-deployment-layer、render-terrain-layer、render-fire-coverage-layer、render-route-layer 和 render-area-boundary-layer 五个子技能输出的GeoJSON图层数据；下游输出的综合态势图可交付给上游调用技能（如战场态势获取、敌情分析等），也可直接输出至GIS渲染终端。

综合态势图的质量决定了指挥员能否获得全局、直观、多维的战场态势认知。图层叠加顺序的合理性影响信息的可读性，符号冲突的处理质量决定了信息是否清晰可辨，视口和网格配置的准确性关系到空间定位的精度，图例的完整性则保障了各类符号和标注的可理解性。

## 前置条件

- 至少两个以上的图层渲染子技能已完成，产出GeoJSON FeatureCollection数据
- 各图层坐标系统一（WGS84 / EPSG:4326）
- 图层叠加顺序和优先级已确认
- 视口范围已明确（由调用方指定或根据图层范围自动计算）

## 输入

| 输入 | 来源 | 说明 |
|------|------|------|
| 待合成图层列表 | 各图层渲染子技能 | 各图层GeoJSON FeatureCollection数据引用 |
| 图层叠加顺序 | 系统默认/调用方指定 | 底层至顶层排序（地形->区域->火力->路线->部署） |
| 视口范围设定 | 调用方指定/自动计算 | 中心坐标、缩放级别或边界框 |
| 坐标网格配置 | 系统默认 | 网格类型（经纬度/MGRS）、网格间隔 |
| 图例生成配置 | 系统默认 | 图层列表、是否自动汇总符号说明 |
| 输出格式设定 | 调用方指定 | 交互式地图/静态图像/打印排版 |

## 工作流步骤

### 步骤 1: 加载和验证各图层数据

调用 `render_composite_situation_map`，传入各图层引用和合成配置。工具按优先级顺序加载各图层数据并进行验证。

- 输入参数：`layer_refs[]`（图层引用标识列表）、`layer_order[]`（叠加顺序列表）、`viewport`（视口配置）、`grid_config`（网格配置）、`legend_config`（图例配置）、`output_format`（输出格式）
- 验证各图层GeoJSON数据完整性（Feature数量、geometry有效性）
- 确认各图层坐标系一致（统一为WGS84）
- 记录各图层加载状态，标注缺失或异常图层

### 步骤 2: 图层叠加渲染与冲突处理

工具执行图层叠加渲染，处理图层间的信息冲突：

- **标准叠加顺序**（从底层到顶层）：地形图层 -> 区域边界图层 -> 火力覆盖图层 -> 路线图层 -> 部队部署图层
- **符号冲突处理**：当多个图层的符号或标注在同一位置重叠时，自动执行标注避让算法，调整标注位置确保不遮挡关键符号
- **透明度调整**：底层图层适当增加透明度，确保上层信息可见
- 叠加完成后检查整体可读性，确保各图层信息清晰可辨

### 步骤 3: 叠加地图基本要素

工具叠加坐标网格、比例尺和指北针等地图基本要素：

- **坐标网格**：按配置叠加MGRS军事坐标网格或经纬度网格，标注网格坐标值
- **比例尺**：在地图底部添加比例尺标注
- **指北针**：在地图右上角添加指北针符号
- **图例**：自动汇总各图层符号，生成统一图例（含符号说明、颜色编码释义、线型说明）

### 步骤 4: 生成最终输出

工具按输出格式设定生成最终的综合态势图数据：

- **交互式地图**：包含完整GeoJSON数据和交互配置（图层切换、缩放、要素属性查询）
- **静态图像**：按指定分辨率渲染为PNG/SVG图像
- **打印排版**：按纸张尺寸和方向生成打印就绪的排版文件
- 附加地图元数据（生成时间戳、数据时效性、包含图层清单）

## 产出规范

### 数据产出

#### 数据格式
```json
{
  "type": "CompositeMap",
  "layers": [
    {
      "layer_id": "string - 图层标识",
      "layer_name": "string - 图层名称",
      "layer_type": "string - 图层类型",
      "feature_count": "number - 要素数量",
      "data": "object - GeoJSON FeatureCollection"
    }
  ],
  "viewport": {
    "center": [123.50, 41.22],
    "zoom": 10,
    "bounds": {
      "min_lat": 41.00,
      "max_lat": 41.45,
      "min_lon": 123.20,
      "max_lon": 123.80
    }
  },
  "grid": {
    "type": "string - 网格类型(MGRS/lat_lon)",
    "interval_km": "number - 网格间隔(公里)",
    "label_format": "string - 标注格式"
  },
  "legend": {
    "items": [
      {
        "symbol": "string - 符号描述",
        "color": "string - 颜色编码",
        "description": "string - 释义"
      }
    ]
  },
  "metadata": {
    "generated_at": "string - 生成时间戳",
    "data_timestamp": "string - 数据时效",
    "layer_count": "number - 合成图层数",
    "total_features": "number - 总要素数",
    "output_format": "string - 输出格式"
  }
}
```

#### 数据示例
```json
{
  "type": "CompositeMap",
  "layers": [
    {"layer_id": "terrain", "layer_name": "地形分析", "layer_type": "terrain", "feature_count": 42},
    {"layer_id": "area_boundary", "layer_name": "区域划分", "layer_type": "boundary", "feature_count": 8},
    {"layer_id": "fire_coverage", "layer_name": "火力覆盖", "layer_type": "fire", "feature_count": 14},
    {"layer_id": "route", "layer_name": "机动路线", "layer_type": "route", "feature_count": 11},
    {"layer_id": "unit_deployment", "layer_name": "部队部署", "layer_type": "unit", "feature_count": 30}
  ],
  "viewport": {
    "center": [123.50, 41.22],
    "zoom": 10,
    "bounds": {
      "min_lat": 41.00,
      "max_lat": 41.45,
      "min_lon": 123.20,
      "max_lon": 123.80
    }
  },
  "grid": {
    "type": "MGRS",
    "interval_km": 10,
    "label_format": "51SPA"
  },
  "legend": {
    "items": [
      {"symbol": "蓝色方框符号", "color": "#0000FF", "description": "我方部队"},
      {"symbol": "红色方框符号", "color": "#FF0000", "description": "敌方部队"},
      {"symbol": "绿色菱形", "color": "#008000", "description": "关键地形要素"},
      {"symbol": "红色半透明圆", "color": "#FF000033", "description": "火力覆盖范围"},
      {"symbol": "蓝色虚线", "color": "#0000FF", "description": "机动路线"},
      {"symbol": "品红色点划线", "color": "#FF00FF", "description": "火力协调线"}
    ]
  },
  "metadata": {
    "generated_at": "2024-03-15T06:30:00+08:00",
    "data_timestamp": "2024-03-15T06:00:00+08:00",
    "layer_count": 5,
    "total_features": 105,
    "output_format": "interactive_map"
  }
}
```

### 报告产出

#### 格式模板

# GIS 综合态势图输出描述

**标绘区域**: [area]
**生成时间**: [timestamp]
**坐标系**: [coordinate_system]
**比例尺**: [scale]

图层清单: 共合成[layer_count]个图层，总要素数[total_features]个。各图层按[叠加顺序描述]有序叠加。视口范围: [viewport_bounds]，坐标网格: [grid_type]间隔[interval]，输出格式: [output_format]。

#### 报告示例

# GIS 综合态势图输出描述

**标绘区域**: 北部战区
**生成时间**: 2024-03-15T06:30:00+08:00
**坐标系**: WGS84 / EPSG:4326
**比例尺**: 1:100,000

图层清单: 共合成5个图层，总要素数105个。各图层按地形分析(42要素)->区域划分(8要素)->火力覆盖(14要素)->机动路线(11要素)->部队部署(30要素)有序叠加。视口范围: 41.00N-41.45N / 123.20E-123.80E，坐标网格: MGRS间隔10km，输出格式: 交互式地图（支持图层切换、缩放、要素属性查询）。

## 质量检查清单
- [ ] 所有预期图层均已加载，无缺失
- [ ] 图层叠加顺序正确（地形->区域->火力->路线->部署）
- [ ] 各图层坐标系统一为WGS84 / EPSG:4326
- [ ] 符号冲突已处理，标注无严重遮挡
- [ ] 透明度设置合理，各图层信息清晰可辨
- [ ] 坐标网格（MGRS/经纬度）正确叠加
- [ ] 比例尺标注准确
- [ ] 图例完整，涵盖所有图层的符号和颜色编码
- [ ] 视口范围覆盖完整作战区域，无重要要素截断
- [ ] 元数据信息完整（生成时间、数据时效、图层清单）
- [ ] 输出格式符合调用方要求
- [ ] 总要素数与各图层要素数之和一致
- [ ] 交互功能正常（图层切换、缩放、要素查询，如适用）
