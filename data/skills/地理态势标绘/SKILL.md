---
name: 地理态势标绘
description: 地理信息态势标绘渲染工具集，为各作战阶段提供部队部署、地形分析、火力覆盖、机动路线、区域边界等标准GeoJSON图层渲染与综合态势图合成能力
summary: GIS标绘渲染，生成部队部署/地形/火力/路线/边界图层并合成态势图(render_unit_deployment_layer/render_composite_situation_map等)
---

# 地理态势标绘

## 概述

地理态势标绘是作战筹划全流程的跨阶段公共能力，为所有阶段提供标准化的 GIS 图层渲染与综合态势图合成服务。该技能将各阶段产生的作战数据（兵力部署、地形分析、火力覆盖、机动路线、区域划分等）转化为符合军事标图规范的 GeoJSON 可视化图层，并通过多图层叠加合成完整的综合作战态势图，为各级指挥员提供全局、直观、多维的战场态势认知。

本技能包含六个子技能，对应六个工具函数（`render_unit_deployment_layer`、`render_terrain_layer`、`render_fire_coverage_layer`、`render_route_layer`、`render_area_boundary_layer`、`render_composite_situation_map`），均以 Tool 方式执行。前五个子技能为独立的图层渲染工具，分别负责不同类型的空间数据可视化，互不依赖可并行执行；第六个子技能为图层合成工具，依赖前序图层的输出结果，将多图层叠加为最终的综合态势图。本技能不隶属于特定阶段，而是被"战场态势获取""敌情分析""火力支援计划""部队机动计划"等各阶段技能按需调用，是整个作战筹划流程的可视化基础设施。

## 子技能一览

| # | 子技能 | 详细文件 | 执行方式 | 使用工具 | 核心产出 |
|---|--------|----------|----------|----------|----------|
| 1 | 部队部署图层渲染 | [render-unit-deployment-layer.md](render-unit-deployment-layer.md) | Tool | `render_unit_deployment_layer` | 部队部署 GeoJSON 图层（军标符号、番号、兵力规模） |
| 2 | 地形分析图层渲染 | [render-terrain-layer.md](render-terrain-layer.md) | Tool | `render_terrain_layer` | 地形 GeoJSON 图层（关键地形、通行能力、地形网格） |
| 3 | 火力覆盖图层渲染 | [render-fire-coverage-layer.md](render-fire-coverage-layer.md) | Tool | `render_fire_coverage_layer` | 火力覆盖 GeoJSON 图层（射程覆盖圈、射击扇区） |
| 4 | 路线图层渲染 | [render-route-layer.md](render-route-layer.md) | Tool | `render_route_layer` | 路线 GeoJSON 图层（机动/补给/后送路线及节点） |
| 5 | 区域划分图层渲染 | [render-area-boundary-layer.md](render-area-boundary-layer.md) | Tool | `render_area_boundary_layer` | 区域边界 GeoJSON 图层（责任区、协调线、禁射区） |
| 6 | 综合态势图合成 | [render-composite-situation-map.md](render-composite-situation-map.md) | Tool | `render_composite_situation_map` | 多图层叠加的综合态势图（含视口、网格、图例） |

## 执行流程

### 依赖关系图

```
render_unit_deployment_layer ───┐
render_terrain_layer ───────────┤
render_fire_coverage_layer ─────┤──→ 全部可并行执行 ──→ render_composite_situation_map
render_route_layer ─────────────┤                           (综合合成)
render_area_boundary_layer ─────┘
```

前五个图层渲染子技能之间无数据依赖，可同时启动并行执行。各子技能根据调用阶段的需要选择性使用——并非每次调用都需要生成全部五类图层。当所需图层全部渲染完成后，由 `render_composite_situation_map` 将各图层按优先级叠加合成，生成最终的综合态势图。

### 标准执行步骤

1. **需求确认与数据准备**: 根据调用阶段的标绘需求，确认需要渲染的图层类型和对应的输入数据。不同阶段的标绘需求不同：例如"战场态势获取"阶段需要部队部署图层，"火力支援计划"阶段需要火力覆盖图层，"部队机动计划"阶段需要路线图层。确认各图层的输入参数（区域范围、部队数据、火力数据、路线数据、区域划分数据等）。

2. **并行图层渲染**: 根据需求同时调用对应的图层渲染工具。`render_unit_deployment_layer` 将部队编制和部署数据转化为军标符号图层；`render_terrain_layer` 将地形数据转化为关键地形标注和通行能力热力图层；`render_fire_coverage_layer` 将火力单元射程数据转化为覆盖范围图层；`render_route_layer` 将机动/补给路线转化为路线标绘图层；`render_area_boundary_layer` 将区域划分方案转化为边界和协调线图层。

3. **图层质量校验**: 对各子技能生成的 GeoJSON 图层进行完整性检查，验证坐标精度、要素属性完整性和样式配置的正确性，确保各图层数据满足后续合成渲染的要求。

4. **综合态势图合成**: 调用 `render_composite_situation_map`，按图层优先级（底层地形 -> 区域边界 -> 火力覆盖 -> 路线 -> 部队部署）有序叠加各图层，处理符号冲突和标注避让，配置统一的视口范围、坐标网格（MGRS）、比例尺和图例信息，生成最终的综合作战态势图。

5. **输出与分发**: 将综合态势图数据（含完整 GeoJSON FeatureCollection、视口配置、符号样式表和图例数据）输出至 GIS 渲染终端或移交给请求调用的上游技能，支持交互式地图浏览、静态图像导出和打印排版等多种输出格式。

> 本技能为跨阶段公共能力，不隶属于特定作战阶段。所有阶段产生的"GIS态势标绘"需求均通过本技能的工具集实现。各阶段技能在需要生成态势图时，调用本技能提供的图层渲染工具，最终通过合成工具将多图层叠加为综合态势图。

## 报告汇总模板

> 本技能为跨阶段 GIS 公共能力，其输出不是传统文本报告，而是结构化的 GIS 态势图数据描述。以下模板以"综合态势图输出描述"的形式呈现标绘结果。

### 格式模板

# GIS 综合态势图输出描述

**标绘区域**: [area]
**生成时间**: [timestamp]
**坐标系**: [coordinate_system]
**比例尺**: [scale]

## 图层清单

| 序号 | 图层名称 | 要素类型 | 要素数量 | 符号体系 |
|------|----------|----------|----------|----------|
| [#] | [layer_name] | [Point/LineString/Polygon] | [count] | [symbology_key] |

## 视口与网格

- 视口范围: [min_lat]°N-[max_lat]°N / [min_lon]°E-[max_lon]°E
- 中心坐标: [center_lat]°N, [center_lon]°E
- 缩放级别: [zoom_level]
- 坐标网格: [grid_type]，间隔 [interval]
- 底图类型: [base_map]

## 各图层内容摘要

### [图层1名称]
要素概述: [要素描述]。标绘要素包括[要素列表]。符号样式: [样式描述]。

### [图层2名称]
要素概述: [要素描述]。标绘要素包括[要素列表]。符号样式: [样式描述]。

（依此类推）

## 图例

[自动汇总的各图层符号说明、颜色编码和线型释义]

## 输出元数据

- 总要素数: [total_features]
- 合成图层数: [layer_count]
- 数据时效: [data_timestamp]
- 输出格式: [output_format]

### 报告示例

# GIS 综合态势图输出描述

**标绘区域**: 北部战区
**生成时间**: 2024-03-15T06:30:00+08:00
**坐标系**: WGS84 / EPSG:4326
**比例尺**: 1:100,000

## 图层清单

| 序号 | 图层名称 | 要素类型 | 要素数量 | 符号体系 |
|------|----------|----------|----------|----------|
| 1 | terrain（地形分析） | Point + Polygon | 42 | key_terrain |
| 2 | area_boundary（区域划分） | Polygon + LineString | 8 | area_boundary / coordination_line / no_fire_area |
| 3 | fire_coverage（火力覆盖） | Polygon + Point | 14 | fire_coverage |
| 4 | route（机动路线） | LineString + Point | 11 | movement_route / supply_route |
| 5 | unit_deployment（部队部署） | Point | 30 | friendly / enemy |

## 视口与网格

- 视口范围: 41.00°N-41.45°N / 123.20°E-123.80°E
- 中心坐标: 41.22°N, 123.50°E
- 缩放级别: 10
- 坐标网格: MGRS，间隔 10km
- 底图类型: military_topographic（军用地形图）

## 各图层内容摘要

### terrain（地形分析）
要素概述: 标绘了北部战区作战区域内的关键地形要素和地形网格通行能力分析结果。标绘要素包括6处关键地形点（凤凰岭制高点、红石桥渡口、清河隘口、北岭观察哨、东部密林区、西侧山脊线）和36个地形分析网格（含坡度分级和通行能力色块）。符号样式: 关键地形以绿色菱形标注（#008000），通行能力网格按 GO（绿色）/ SLOW-GO（黄色）/ NO-GO（红色）三级色彩填充。

### area_boundary（区域划分）
要素概述: 标绘了作战区域内的责任区划分、火力协调线和禁射区。标绘要素包括2个旅级责任区（第42集团军西部责任区、第78合成旅东部责任区）、3条火力协调线（FSCL-主线、FCL-东段、FCL-西段）、2个禁射区（市中心医院周边500m、第一中学周边300m）和1条前沿协调线。符号样式: 责任区蓝色虚线边框（#0000FF），禁射区红色斜线填充（#FF000044），火力协调线品红色点划线（#FF00FF）。

### fire_coverage（火力覆盖）
要素概述: 标绘了我方火力单元的射程覆盖范围。标绘要素包括第156炮兵团3个火力连的有效射程覆盖圈（射程25km，32边形近似）及各火力阵地位置点标注。综合覆盖范围覆盖前沿阵地前方约25公里纵深。符号样式: 覆盖区域红色半透明填充（#FF000033），阵地位置红色圆点标注。

### route（机动路线）
要素概述: 标绘了主要机动路线和补给路线。标绘要素包括3条机动路线（北侧公路主轴线、东侧山间通道、西部山区迂回路线）及其途经节点，2条补给路线（主补给线MSR-1、备用补给线ASR-2）。沿路线标注了路段距离和预估行军时间。符号样式: 机动路线蓝色虚线（线宽3px），补给路线绿色点线（线宽2px），途经节点以对应颜色圆形标记。

### unit_deployment（部队部署）
要素概述: 标绘了敌我双方各级部队的部署位置和番号标识。标绘要素包括我方18个单位（蓝方军标符号）和敌方12个单位（红方军标符号），按联合作战军标符号体系标注番号、兵种类型和编制规模。符号样式: 我方蓝色军标符号（#0000FF，尺寸24px），敌方红色军标符号（#FF0000，尺寸24px），符号下方标注番号文本。

## 图例

- 蓝色方框符号: 我方部队（按兵种区分符号形状）
- 红色方框符号: 敌方部队（按兵种区分符号形状）
- 绿色菱形: 关键地形要素（制高点、隘口、渡口）
- 绿色/黄色/红色色块: 通行能力等级（GO / SLOW-GO / NO-GO）
- 蓝色虚线框: 责任区边界
- 品红色点划线: 火力协调线（FCL/FSCL）
- 红色斜线填充区: 禁射区（NFA）
- 红色半透明圆: 火力覆盖范围
- 蓝色虚线: 机动路线
- 绿色点线: 补给路线

## 输出元数据

- 总要素数: 105
- 合成图层数: 5
- 数据时效: 2024-03-15T06:00:00+08:00
- 输出格式: 交互式地图（支持图层切换、缩放、要素属性查询）
