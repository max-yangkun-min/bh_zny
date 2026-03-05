# 路线图层渲染

## 目的

路线图层渲染工具负责将机动路线、补给路线和后送路线等各类路线规划结果转化为清晰的GIS路线可视化图层。该工具按路线类型采用差异化的线型和颜色编码进行标绘，并沿路线标注关键节点信息（出发点、集结地、转运站、目的地等）和路段属性（距离、预估行军时间、通行条件）。

在GIS态势标绘流程中，路线图层将部队机动计划和后勤保障路线从文本描述转化为空间可视化表达，是连接机动计划与地理空间的关键桥梁。上游依赖部队机动计划提供的路线规划数据和后勤保障计划提供的补给路线信息，下游作为综合态势图合成的中间图层，叠加在火力覆盖图层之上、部队部署图层之下，为指挥员提供直观的机动路线空间参考。

路线图层的质量直接影响机动计划的空间可读性和执行精度。途经点坐标的准确性决定了路线是否能在实际地形上通行，路段距离和行军时间的标注精度关系到机动协同的时间控制，路线类型的准确区分则是避免机动路线与补给路线混淆的基础保障。

## 前置条件

- 路线途经点坐标序列已确定
- 路线类型已明确标识（机动路线/补给路线/后送路线/巡逻路线）
- 关键节点信息已整理（名称、功能类型、停留时间）
- 路段属性数据已计算（距离、预估行军时间、道路等级）

## 输入

| 输入 | 来源 | 说明 |
|------|------|------|
| 路线途经点坐标序列 | 部队机动计划/后勤保障计划 | 有序坐标点列表 |
| 路线类型标识 | 部队机动计划 | 机动路线/补给路线/后送路线/巡逻路线 |
| 关键节点信息 | 部队机动计划 | 节点名称、功能类型、停留时间 |
| 路段属性数据 | 部队机动计划 | 距离、预估行军时间、道路等级、通行限制 |
| 路线标注配置 | 调用方指定 | 是否显示距离、时间、通行条件等 |

## 工作流步骤

### 步骤 1: 构建路线几何对象

调用 `render_route_layer`，传入路线途经点和属性数据。工具将有序坐标序列连接为LineString几何对象。

- 输入参数：`waypoints[]`（途经点坐标列表）、`route_type`（路线类型标识）、`nodes[]`（关键节点信息列表）、`segment_attrs[]`（路段属性列表）、`label_config`（标注配置）
- 每条路线生成一个LineString Feature，包含完整的途经点序列
- 路段按相邻途经点分段，每段携带独立的属性数据

### 步骤 2: 配置差异化样式与节点标记

工具按路线类型配置差异化的线型样式，并在关键节点位置放置标记符号：

- **机动路线**：蓝色虚线（线宽3px，#0000FF），节点使用蓝色圆形标记
- **补给路线**：绿色点线（线宽2px，#008000），节点使用绿色方形标记
- **后送路线**：红色虚线（线宽2px，#FF0000），节点使用红色十字标记
- **巡逻路线**：黄色点划线（线宽2px，#FFD700），节点使用黄色三角标记
- 各节点按功能类型标注名称（出发点、集结地、转运站、目的地等）

### 步骤 3: 沿线属性标注与输出

工具沿路线标注路段距离和行军时间等属性信息，生成包含完整路线信息的GeoJSON图层数据：

- 在路段中点位置标注距离值（如"12.5km"）和预估行军时间（如"2h30m"）
- 通行限制信息在受限路段以特殊标注提示（如桥梁承重限制、隧道高度限制）
- 输出路线摘要统计：总距离、总预估行军时间、经过节点数量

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
        "type": "LineString",
        "coordinates": []
      },
      "properties": {
        "feature_type": "string - 要素类型(route_line/route_node)",
        "route_id": "string - 路线唯一标识",
        "route_type": "string - 路线类型(movement/supply/evacuation/patrol)",
        "route_name": "string - 路线名称",
        "total_distance_km": "number - 总距离(公里)",
        "estimated_time_min": "number - 预估行军时间(分钟)",
        "road_class": "string - 道路等级",
        "restrictions": "string[] - 通行限制列表"
      }
    },
    {
      "type": "Feature",
      "geometry": {
        "type": "Point",
        "coordinates": []
      },
      "properties": {
        "feature_type": "route_node",
        "node_name": "string - 节点名称",
        "node_type": "string - 节点功能类型(start/assembly/waypoint/relay/destination)",
        "dwell_time_min": "number - 停留时间(分钟)"
      }
    }
  ],
  "symbology": {
    "movement_route": {"color": "#0000FF", "style": "dashed", "width": 3},
    "supply_route": {"color": "#008000", "style": "dotted", "width": 2},
    "evacuation_route": {"color": "#FF0000", "style": "dashed", "width": 2},
    "patrol_route": {"color": "#FFD700", "style": "dash_dot", "width": 2},
    "label_font_size": 10
  },
  "route_summary": {
    "total_routes": "number",
    "total_distance_km": "number",
    "total_nodes": "number"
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
        "type": "LineString",
        "coordinates": [[123.35, 41.28], [123.40, 41.25], [123.45, 41.22], [123.52, 41.20]]
      },
      "properties": {
        "feature_type": "route_line",
        "route_id": "MSR-ALPHA",
        "route_type": "movement",
        "route_name": "北侧公路主轴线",
        "total_distance_km": 22.5,
        "estimated_time_min": 135,
        "road_class": "二级公路",
        "restrictions": ["桥梁MLC-40承重限制"]
      }
    },
    {
      "type": "Feature",
      "geometry": {
        "type": "Point",
        "coordinates": [123.35, 41.28]
      },
      "properties": {
        "feature_type": "route_node",
        "node_name": "第195旅出发阵地",
        "node_type": "start",
        "dwell_time_min": 0
      }
    },
    {
      "type": "Feature",
      "geometry": {
        "type": "Point",
        "coordinates": [123.40, 41.25]
      },
      "properties": {
        "feature_type": "route_node",
        "node_name": "A1集结地域",
        "node_type": "assembly",
        "dwell_time_min": 30
      }
    }
  ],
  "symbology": {
    "movement_route": {"color": "#0000FF", "style": "dashed", "width": 3},
    "supply_route": {"color": "#008000", "style": "dotted", "width": 2},
    "evacuation_route": {"color": "#FF0000", "style": "dashed", "width": 2},
    "patrol_route": {"color": "#FFD700", "style": "dash_dot", "width": 2},
    "label_font_size": 10
  },
  "route_summary": {
    "total_routes": 5,
    "total_distance_km": 87.3,
    "total_nodes": 11
  }
}
```

### 报告产出

#### 格式模板

### route（机动路线）
要素概述: 标绘了主要机动路线和补给路线。标绘要素包括[机动路线数]条机动路线（[路线列表]）及其途经节点，[补给路线数]条补给路线（[补给路线列表]）。沿路线标注了路段距离和预估行军时间。符号样式: 机动路线蓝色虚线（线宽3px），补给路线绿色点线（线宽2px），途经节点以对应颜色圆形标记。

#### 报告示例

### route（机动路线）
要素概述: 标绘了主要机动路线和补给路线。标绘要素包括3条机动路线（北侧公路主轴线22.5km/预估2h15m、东侧山间通道18.7km/预估3h、西部山区迂回路线31.2km/预估5h）及其途经节点，2条补给路线（主补给线MSR-1总长15.3km、备用补给线ASR-2总长19.8km）。沿路线标注了路段距离和预估行军时间。符号样式: 机动路线蓝色虚线（线宽3px），补给路线绿色点线（线宽2px），途经节点以对应颜色圆形标记。

## 质量检查清单
- [ ] 所有规划路线均已标绘，无遗漏
- [ ] 途经点坐标序列正确，路线走向与实际道路吻合
- [ ] 路线类型标识准确（机动/补给/后送/巡逻）
- [ ] 差异化线型和颜色编码正确应用
- [ ] 关键节点位置准确，名称和功能类型标注完整
- [ ] 路段距离标注值与坐标计算结果一致
- [ ] 预估行军时间合理，考虑了道路等级和地形条件
- [ ] 通行限制信息标注完整（承重、高度等限制）
- [ ] GeoJSON格式规范，LineString坐标顺序正确
- [ ] 路线摘要统计数据准确
- [ ] 坐标系统一使用WGS84 / EPSG:4326
- [ ] 路线间无不合理交叉或重叠
