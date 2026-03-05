# 区域划分图层渲染

## 目的

区域划分图层渲染工具负责将作战区域划分方案转化为规范的GIS区域边界可视化图层，标绘责任区、火力协调线、禁射区、前沿线、集结区域等各类军事区域和控制线。该工具严格按照联合作战区域划分标准和火力协调措施规范进行标绘，采用标准化的线型、色彩和填充样式区分不同类型的区域和界线。

在GIS态势标绘流程中，区域划分图层定义了战场的空间管控框架，是协调各部队行动、防止误伤和明确指挥关系的重要空间保障。上游依赖力量同步协调产出的责任区划分方案和火力支援计划确定的火力协调措施；下游作为综合态势图合成的基础框架图层，叠加在地形图层之上、火力覆盖图层之下，为指挥员提供清晰的空间管控边界。

区域划分图层的准确性直接关系到战场安全和协同效率。责任区边界的偏差可能导致指挥关系混乱，火力协调线的位置误差可能引发友军误伤，禁射区标绘的缺失可能危及平民保护区。每一条线、每一个区域的标绘都必须严格准确、符合标准。

## 前置条件

- 作战区域划分方案已确定（各部队责任区范围）
- 火力协调措施已明确（协调线、禁射区、限制区位置）
- 各区域归属信息已确认（负责单位番号）
- 时间有效性信息已明确（各区域/控制线的生效和失效时间）

## 输入

| 输入 | 来源 | 说明 |
|------|------|------|
| 区域定义数据 | 力量同步协调 | 区域名称、类型、边界坐标序列 |
| 区域类型标识 | 力量同步协调 | 责任区/火力协调线/禁射区/限制区/前沿区域/集结区域 |
| 控制线定义 | 火力支援计划 | 线名称、类型、起止坐标、生效时间 |
| 区域归属信息 | 力量同步协调 | 负责单位番号 |
| 时间有效性标注 | 作战计划 | 生效时间、失效时间 |

## 工作流步骤

### 步骤 1: 构建区域和控制线几何对象

调用 `render_area_boundary_layer`，传入区域定义和控制线数据。工具解析各区域边界坐标构建几何对象。

- 输入参数：`areas[]`（区域列表，含 area_id、area_name、area_type、boundary_coords）、`control_lines[]`（控制线列表，含 line_id、line_name、line_type、start_coord、end_coord）、`ownership_info[]`（区域归属信息）、`time_validity`（时间有效性）
- 区域构建为 Polygon 几何对象（闭合边界多边形）
- 控制线构建为 LineString 几何对象（起止坐标连线）

### 步骤 2: 匹配标准化样式

工具按区域类型和控制线类型匹配军事标图标准化样式：

- **责任区**：蓝色虚线边框（#0000FF，线宽2px），无填充或淡蓝色半透明填充
- **禁射区（NFA）**：红色斜线填充（#FF000044），红色实线边框
- **限制区（RFA）**：橙色交叉线填充（#FF880044），橙色实线边框
- **火力协调线（FCL/FSCL）**：品红色点划线（#FF00FF，线宽2px）
- **前沿协调线**：黑色双实线标注
- **集结区域**：绿色虚线边框（#008000），绿色半透明填充

### 步骤 3: 附加标注信息与输出

工具附加区域名称标注、归属单位标识和时间有效性信息，生成完整的区域划分GeoJSON图层数据：

- 区域名称标注于多边形中心位置
- 归属单位番号标注于名称下方
- 时间有效性以括号形式附加（如"NFA-01 (0600-1800H)"）
- 控制线名称沿线标注，生效时间附加在线名之后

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
        "feature_type": "string - 要素类型(area/control_line)",
        "area_type": "string - 区域类型(responsibility_zone/nfa/rfa/assembly_area)",
        "area_name": "string - 区域名称",
        "owning_unit": "string - 负责单位番号",
        "effective_time": "string - 生效时间",
        "expiry_time": "string - 失效时间",
        "area_sqkm": "number - 区域面积(平方公里)"
      }
    },
    {
      "type": "Feature",
      "geometry": {
        "type": "LineString",
        "coordinates": []
      },
      "properties": {
        "feature_type": "control_line",
        "line_type": "string - 控制线类型(FCL/FSCL/CFL/FLOT)",
        "line_name": "string - 控制线名称",
        "effective_time": "string - 生效时间",
        "length_km": "number - 线段长度(公里)"
      }
    }
  ],
  "symbology": {
    "responsibility_zone": {"stroke": "#0000FF", "stroke_style": "dashed", "fill": "#0000FF11"},
    "nfa": {"stroke": "#FF0000", "stroke_style": "solid", "fill": "#FF000044", "fill_pattern": "diagonal"},
    "rfa": {"stroke": "#FF8800", "stroke_style": "solid", "fill": "#FF880044", "fill_pattern": "cross"},
    "fcl": {"stroke": "#FF00FF", "stroke_style": "dash_dot", "width": 2},
    "fscl": {"stroke": "#FF00FF", "stroke_style": "dash_dot", "width": 3},
    "assembly_area": {"stroke": "#008000", "stroke_style": "dashed", "fill": "#00800022"}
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
        "coordinates": [[[123.30, 41.15], [123.50, 41.15], [123.50, 41.30], [123.30, 41.30], [123.30, 41.15]]]
      },
      "properties": {
        "feature_type": "area",
        "area_type": "responsibility_zone",
        "area_name": "第195旅责任区",
        "owning_unit": "第195合成旅",
        "effective_time": "2024-03-15T06:00:00+08:00",
        "expiry_time": null,
        "area_sqkm": 42.5
      }
    },
    {
      "type": "Feature",
      "geometry": {
        "type": "LineString",
        "coordinates": [[123.25, 41.20], [123.65, 41.20]]
      },
      "properties": {
        "feature_type": "control_line",
        "line_type": "FSCL",
        "line_name": "FSCL-主线",
        "effective_time": "2024-03-15T06:00:00+08:00",
        "length_km": 35.2
      }
    },
    {
      "type": "Feature",
      "geometry": {
        "type": "Polygon",
        "coordinates": [[[123.48, 41.22], [123.49, 41.22], [123.49, 41.23], [123.48, 41.23], [123.48, 41.22]]]
      },
      "properties": {
        "feature_type": "area",
        "area_type": "nfa",
        "area_name": "NFA-01 市中心医院",
        "owning_unit": null,
        "effective_time": "2024-03-15T00:00:00+08:00",
        "expiry_time": null,
        "area_sqkm": 0.25
      }
    }
  ],
  "symbology": {
    "responsibility_zone": {"stroke": "#0000FF", "stroke_style": "dashed", "fill": "#0000FF11"},
    "nfa": {"stroke": "#FF0000", "stroke_style": "solid", "fill": "#FF000044", "fill_pattern": "diagonal"},
    "fcl": {"stroke": "#FF00FF", "stroke_style": "dash_dot", "width": 2},
    "fscl": {"stroke": "#FF00FF", "stroke_style": "dash_dot", "width": 3},
    "assembly_area": {"stroke": "#008000", "stroke_style": "dashed", "fill": "#00800022"}
  }
}
```

### 报告产出

#### 格式模板

### area_boundary（区域划分）
要素概述: 标绘了作战区域内的责任区划分、火力协调线和禁射区。标绘要素包括[责任区数]个旅级责任区（[责任区列表]）、[协调线数]条火力协调线（[协调线列表]）、[禁射区数]个禁射区（[禁射区列表]）和[其他区域描述]。符号样式: 责任区蓝色虚线边框（#0000FF），禁射区红色斜线填充（#FF000044），火力协调线品红色点划线（#FF00FF）。

#### 报告示例

### area_boundary（区域划分）
要素概述: 标绘了作战区域内的责任区划分、火力协调线和禁射区。标绘要素包括2个旅级责任区（第195合成旅西部责任区42.5km2、第201合成旅东部责任区38.7km2）、3条火力协调线（FSCL-主线35.2km、FCL-东段12.8km、FCL-西段14.1km）、2个禁射区（市中心医院周边500m、第一中学周边300m）和1条前沿协调线。符号样式: 责任区蓝色虚线边框（#0000FF），禁射区红色斜线填充（#FF000044），火力协调线品红色点划线（#FF00FF）。

## 质量检查清单
- [ ] 所有责任区边界完整闭合，无缝隙无重叠
- [ ] 火力协调线位置准确，起止坐标正确
- [ ] 禁射区范围标绘准确，与实际保护对象位置吻合
- [ ] 区域类型标识正确，样式匹配军事标图规范
- [ ] 归属单位番号标注准确
- [ ] 时间有效性信息标注完整（生效/失效时间）
- [ ] 控制线名称沿线标注清晰可读
- [ ] 区域名称标注于多边形中心，不与其他要素重叠
- [ ] GeoJSON格式规范，Polygon坐标首尾闭合
- [ ] 相邻责任区边界衔接无缝，无管辖空白
- [ ] 坐标系统一使用WGS84 / EPSG:4326
- [ ] 所有标准化样式（线型、填充、颜色）符合联合作战规范
