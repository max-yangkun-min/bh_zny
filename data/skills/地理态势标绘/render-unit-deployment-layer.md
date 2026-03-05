# 部队部署图层渲染

## 目的

部队部署图层渲染工具负责将部队编制序列、兵力配置及阵地位置信息转化为符合军事标准的GIS可视化图层。该工具按照联合作战军标符号体系，在地理底图上精确标绘各作战单位的部署位置、番号标识、兵力规模和指挥隶属关系，支持多级缩放显示和自动符号密度调整。

在整个GIS态势标绘流程中，部队部署图层是最核心的信息载体之一。它将抽象的编制序列数据转化为直观的空间分布展示，为"战场态势获取""敌情分析"等上游阶段提供可视化支撑，同时作为综合态势图合成（render-composite-situation-map）的顶层叠加图层，直接影响指挥员对战场力量对比的空间感知。

部队部署图层的质量直接决定了指挥员对兵力分布、力量对比和指挥关系的判读效率。军标符号的准确匹配、坐标定位的精度、番号标注的完整性均关系到后续态势研判和决策支持的可靠性，是综合态势图信息价值的核心保障。

## 前置条件

- 部队编制序列数据已完成整理，包含各单位番号、兵种类型和隶属关系
- 各单位部署坐标已确定（经纬度或军事坐标格式）
- 兵力规模信息已统计（人员数量、主要装备数量）
- 军标符号规范配置已确认（符号集版本、蓝方/红方/中性颜色方案）

## 输入

| 输入 | 来源 | 说明 |
|------|------|------|
| 部队编制序列数据 | 我情分析/战场态势获取 | 单位番号、兵种类型、隶属关系 |
| 各单位部署坐标 | 部队机动计划/阵地配置 | 经纬度或MGRS军事坐标 |
| 兵力规模信息 | 我情分析 | 人员数量、主要装备数量 |
| 军标符号规范配置 | 系统预设 | 符号集版本、颜色方案（蓝方/红方/中性） |
| 显示比例尺范围 | 调用方指定 | 信息层级设定和符号密度控制 |

## 工作流步骤

### 步骤 1: 解析部队编制数据并匹配军标符号

调用 `render_unit_deployment_layer`，传入部队编制和部署数据。工具解析各单位信息，根据兵种类型（步兵、装甲、炮兵、防空、工兵等）和编制等级（师、旅、团、营、连）匹配对应的联合作战军标符号编码。

- 输入参数：`units[]`（单位列表，每个单位含 unit_id、unit_name、branch、echelon、position、strength 等字段）、`symbol_config`（符号集版本和颜色方案）、`scale_range`（显示比例尺范围）
- 兵种符号映射示例：步兵 -> 交叉步枪符号，装甲 -> 履带符号，炮兵 -> 圆点符号

### 步骤 2: 地理定位与标注渲染

工具按坐标将军标符号定位至地理底图对应位置，并附加以下标注信息：

- 番号标注：在符号下方标注单位番号文本（如"第195旅"）
- 兵力规模标识：通过符号上方的编制等级标记（X=旅，III=团，II=营）
- 指挥连线：用虚线连接上下级指挥关系（师指->旅指->营指）
- 符号着色：蓝方符号使用 #0000FF，红方符号使用 #FF0000

### 步骤 3: 多级细节图层生成

工具根据显示层级配置生成多级细节的图层数据，在不同比例尺下自动调整：

- 大比例尺（1:25,000）：显示连级及以上单位，含完整属性标注
- 中比例尺（1:100,000）：显示营级及以上单位，简化标注
- 小比例尺（1:250,000）：仅显示旅级及以上单位，聚合标注

输出符合GeoJSON规范的FeatureCollection，每个Feature包含单位坐标geometry和完整properties。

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
        "unit_id": "string - 单位唯一标识",
        "unit_name": "string - 单位番号名称",
        "branch": "string - 兵种类型(infantry/armor/artillery/air_defense/engineer)",
        "echelon": "string - 编制等级(division/brigade/regiment/battalion/company)",
        "affiliation": "string - 阵营标识(friendly/hostile/neutral)",
        "strength_personnel": "number - 人员数量",
        "strength_equipment": "object - 主要装备统计",
        "parent_unit_id": "string - 上级单位标识",
        "symbol_code": "string - 军标符号SIDC编码",
        "display_priority": "number - 显示优先级"
      }
    }
  ],
  "symbology": {
    "symbol_set": "string - 符号集版本",
    "friendly_color": "#0000FF",
    "hostile_color": "#FF0000",
    "symbol_size": 24,
    "label_font": "string - 标注字体",
    "label_size": 12,
    "command_line_style": "dashed"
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
        "coordinates": [123.42, 41.25]
      },
      "properties": {
        "unit_id": "RED-195BDE",
        "unit_name": "第195合成旅",
        "branch": "combined_arms",
        "echelon": "brigade",
        "affiliation": "friendly",
        "strength_personnel": 4200,
        "strength_equipment": {"IFV": 88, "MBT": 31, "SPH": 18},
        "parent_unit_id": "RED-1DIV",
        "symbol_code": "SFGPUCIZ--",
        "display_priority": 1
      }
    },
    {
      "type": "Feature",
      "geometry": {
        "type": "Point",
        "coordinates": [123.58, 41.18]
      },
      "properties": {
        "unit_id": "BLUE-3MBDE",
        "unit_name": "敌第3机步旅",
        "branch": "mechanized_infantry",
        "echelon": "brigade",
        "affiliation": "hostile",
        "strength_personnel": 3800,
        "strength_equipment": {"IFV": 76, "MBT": 44, "SPH": 12},
        "parent_unit_id": "BLUE-72DIV",
        "symbol_code": "SHGPUCIZ--",
        "display_priority": 1
      }
    }
  ],
  "symbology": {
    "symbol_set": "MIL-STD-2525D",
    "friendly_color": "#0000FF",
    "hostile_color": "#FF0000",
    "symbol_size": 24,
    "label_font": "SimHei",
    "label_size": 12,
    "command_line_style": "dashed"
  }
}
```

### 报告产出

#### 格式模板

### unit_deployment（部队部署）
要素概述: 标绘了[区域]内敌我双方各级部队的部署位置和番号标识。标绘要素包括我方[我方单位数]个单位（蓝方军标符号）和敌方[敌方单位数]个单位（红方军标符号），按联合作战军标符号体系标注番号、兵种类型和编制规模。符号样式: 我方蓝色军标符号（#0000FF，尺寸[size]px），敌方红色军标符号（#FF0000，尺寸[size]px），符号下方标注番号文本。

#### 报告示例

### unit_deployment（部队部署）
要素概述: 标绘了北部战区作战区域内敌我双方各级部队的部署位置和番号标识。标绘要素包括我方18个单位（蓝方军标符号，含第195合成旅、第201合成旅、炮兵302团等）和敌方12个单位（红方军标符号，含敌第3机步旅、敌坦克营等），按联合作战军标符号体系标注番号、兵种类型和编制规模。符号样式: 我方蓝色军标符号（#0000FF，尺寸24px），敌方红色军标符号（#FF0000，尺寸24px），符号下方标注番号文本。

## 质量检查清单
- [ ] 所有部队单位均已在图层中标绘，无遗漏
- [ ] 军标符号编码与兵种类型正确匹配
- [ ] 部署坐标精度满足比例尺要求（误差不超过1个网格单元）
- [ ] 蓝方/红方颜色方案正确应用，无混淆
- [ ] 番号标注文本完整、清晰可读
- [ ] 编制等级标记（X/III/II/I）正确对应旅/团/营/连
- [ ] 上下级指挥连线关系正确，无错连或漏连
- [ ] 多级缩放显示逻辑正确，各比例尺下符号密度合理
- [ ] GeoJSON格式规范，所有Feature包含必要properties
- [ ] 符号间无严重重叠，标注避让逻辑正常
- [ ] 坐标系统一使用WGS84 / EPSG:4326
