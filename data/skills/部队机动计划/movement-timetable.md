# 机动时间表

## 目的

机动时间表精确计算部队机动全程的时间参数，编制包含各经过点到达时间和通过时间的完整机动时间表。该子技能根据规划路线的道路条件、部队行军速度标准和沿途通行约束，分段计算机动时间，并汇总生成全程时间表。机动时间表是部队机动行动的基本时间基准。

在部队机动计划的整体工作流中，机动时间表在路线规划完成后执行，与行军序列编组并行进行。其上游依赖路线规划子技能产出的路线方案数据（道路段序列、道路参数、瓶颈位置等），下游时间表数据将作为机动防护子技能的重要输入，同时也为后勤保障计划提供保障停留时间窗口。

时间表的精确性直接影响部队能否准时到达指定位置。时间估算过于乐观可能导致部队无法按时展开，过于保守则浪费宝贵的战机窗口。关键路径和时间敏感环节的识别帮助指挥员将注意力集中在最可能影响全程的环节上。

## 前置条件

- route-planning子技能已完成，选定的机动路线方案已确定
- 部队行军速度标准已获取（含不同条件下的速度参数）
- 沿途通行约束已明确（桥梁、隘口通过能力限制等）
- 计划休息和保障停留时间已安排
- 机动开始时间（H时）已确定

## 输入

| 输入 | 来源 | 说明 |
|------|------|------|
| 选定的机动路线方案 | route-planning子技能 | 含道路段序列和各段道路参数 |
| 行军速度标准 | 部队条令/经验数据 | 不同道路等级、昼夜条件下的标准和强行军速度 |
| 通行约束 | route-planning/地形数据 | 桥梁隘口通过能力限制、城镇通过速度限制 |
| 休息保障安排 | 指挥员决心/保障计划 | 各保障点停留时间和用途 |
| 机动开始时间 | 作战方案框架 | H时的具体时间 |

## 工作流步骤

### 步骤 1: 分段时间计算

输入路线方案和行军速度标准，逐段计算各道路段行军时间。

- 工具调用：`calculate_movement_times(route, speed_standards, passage_constraints)`
- 参数说明：
  - `route`：选定路线的道路段序列（含各段距离、道路等级、坡度）
  - `speed_standards`：标准行军速度表（如省道白天40km/h、夜间30km/h；县道白天30km/h、夜间20km/h）
  - `passage_constraints`：桥梁/隘口通过参数（逐车通过速度、等待排队时间）
- 逐段计算：
  - 正常路段：距离 / 行军速度 = 行军时间
  - 坡度路段：应用坡度修正系数（上坡减速、下坡维持）
  - 瓶颈路段：计算排队等待时间 + 通过时间
  - 城镇路段：应用城镇通过速度限制
- 计算各经过点的预计到达时间和通过完毕时间

分段时间计算示例：

| 路段 | 距离 | 道路等级 | 行军速度 | 修正因素 | 耗时 |
|------|------|---------|---------|---------|------|
| 基地→王家屯 | 12km | 省道 | 40km/h | 夜间-25% | 24min |
| 王家屯→青石桥 | 10km | 省道 | 35km/h | 桥梁限速 | 30min |
| 青石桥→柳河镇 | 8km | 县道 | 25km/h | 夜间山路 | 40min |

### 步骤 2: 完整时间表编制

输入分段时间和休息保障安排，汇总生成完整机动时间表。

- 工具调用：`build_movement_timetable(segment_times, rest_schedule, h_hour)`
- 将分段时间按顺序串联，插入各保障停留时段
- 生成完整时间表，包含：
  - 出发时间（H时）
  - 各经过点到达时间和通过完毕时间
  - 保障停留时段（位置、时长、用途）
  - 最终到达时间和全程总耗时
- 编制里程-时间对照数据，便于行军监控

### 步骤 3: 关键路径分析与时间余量评估

对时间表进行关键路径分析，标注时间敏感环节和可调整余量。

- 识别关键时间敏感环节：
  - 桥梁/隘口通过段（排队等待时间对延误最敏感）
  - 夜间山路段（能见度影响速度波动大）
  - 威胁暴露段（需快速通过，时间压缩空间小）
- 计算各段时间裕度：（可用时间 - 计划耗时）/ 计划耗时 x 100%
- 评估延误传递效应：某段延误对后续全线的影响放大系数
- 确定最晚到达时限与计划到达时间的总裕度
- 制定应对延误的时间压缩预案（如改强行军速度、减少停留时间等）

## 产出规范

### 数据产出

#### 数据格式
```json
{
  "movement_timetable": {
    "h_hour": "string — 机动开始时间",
    "total_duration_hours": "number — 全程总耗时(小时)",
    "total_distance_km": "number — 全程总距离",
    "checkpoints": [
      {
        "checkpoint_name": "string — 经过点名称",
        "coordinate": "string — 坐标",
        "arrival_time": "string — 到达时间",
        "departure_time": "string — 出发/通过完毕时间",
        "segment_distance_km": "number — 该段距离",
        "segment_speed_kmh": "number — 该段行军速度",
        "segment_duration_min": "number — 该段耗时(分钟)",
        "stop_duration_min": "number — 停留时间(分钟)",
        "stop_purpose": "string|null — 停留用途",
        "remarks": "string — 备注"
      }
    ],
    "time_margin_analysis": {
      "total_margin_pct": "number — 全程时间裕度(%)",
      "deadline": "string — 最晚到达时限",
      "margin_minutes": "number — 裕度(分钟)",
      "critical_segment": "string — 关键敏感环节",
      "critical_segment_margin_pct": "number — 关键环节裕度(%)",
      "delay_propagation": "string — 延误传递效应描述"
    }
  }
}
```

#### 数据示例
```json
{
  "movement_timetable": {
    "h_hour": "2024-03-14T22:00:00+08:00",
    "total_duration_hours": 5.33,
    "total_distance_km": 42,
    "checkpoints": [
      {
        "checkpoint_name": "驻训基地",
        "coordinate": "41.95°N/123.20°E",
        "arrival_time": "22:00",
        "departure_time": "22:15",
        "segment_distance_km": 0,
        "segment_speed_kmh": 0,
        "segment_duration_min": 0,
        "stop_duration_min": 15,
        "stop_purpose": "各梯队依序驶出",
        "remarks": "出发"
      },
      {
        "checkpoint_name": "王家屯(BP-01)",
        "coordinate": "41.92°N/123.25°E",
        "arrival_time": "22:45",
        "departure_time": "23:15",
        "segment_distance_km": 12,
        "segment_speed_kmh": 40,
        "segment_duration_min": 30,
        "stop_duration_min": 30,
        "stop_purpose": "油料补给、车辆技术检查",
        "remarks": "保障停留"
      },
      {
        "checkpoint_name": "青石桥(BP-02)",
        "coordinate": "41.89°N/123.30°E",
        "arrival_time": "23:45",
        "departure_time": "00:00",
        "segment_distance_km": 10,
        "segment_speed_kmh": 35,
        "segment_duration_min": 30,
        "stop_duration_min": 15,
        "stop_purpose": null,
        "remarks": "桥梁限速通过，先头工兵探路"
      },
      {
        "checkpoint_name": "柳河镇(BP-03/04)",
        "coordinate": "41.86°N/123.34°E",
        "arrival_time": "00:40",
        "departure_time": "01:20",
        "segment_distance_km": 8,
        "segment_speed_kmh": 25,
        "segment_duration_min": 40,
        "stop_duration_min": 40,
        "stop_purpose": "人员休整、装备检查",
        "remarks": "夜间山路降速"
      },
      {
        "checkpoint_name": "进攻出发阵地",
        "coordinate": "41.83°N/123.38°E",
        "arrival_time": "03:20",
        "departure_time": null,
        "segment_distance_km": 12,
        "segment_speed_kmh": 20,
        "segment_duration_min": 120,
        "stop_duration_min": 0,
        "stop_purpose": null,
        "remarks": "到达，进入战斗展开"
      }
    ],
    "time_margin_analysis": {
      "total_margin_pct": 18.7,
      "deadline": "03:40（最晚到达时限）",
      "margin_minutes": 20,
      "critical_segment": "青石桥段桥梁通过（3座桥梁逐车通过）",
      "critical_segment_margin_pct": 8.5,
      "delay_propagation": "青石桥段每延误10分钟，最终到达时间推迟约12分钟（含下游瓶颈累积效应）"
    }
  }
}
```

### 报告产出

#### 格式模板

机动开始时间（H时）：[时间]。全程总耗时：[时间]。各经过点时间明细：[时间表]。保障停留安排：[安排]。时间余量分析：全程裕度[百分比]%，关键敏感环节为[环节]（裕度[百分比]%），延误传递影响[描述]。

#### 报告示例

机动开始时间（H时）：2024-03-14T22:00（夜间行军以利隐蔽）。全程总耗时：5小时20分钟（含2次保障停留）。各经过点：驻训基地22:00出发→王家屯22:45到达/23:15出发（油料补给30min）→青石桥23:45到达/00:00通过（桥梁限速）→柳河镇00:40到达/01:20出发（休整40min）→进攻出发阵地03:20到达。时间余量分析：全程裕度18.7%（最晚到达时限03:40，裕度20分钟），关键敏感环节为青石桥段桥梁通过（裕度仅8.5%），首座桥梁延误超过15分钟将触发全线延误。青石桥段每延误10分钟，最终到达推迟约12分钟。

## 质量检查清单
- [ ] 行军速度标准与部队条令规定一致
- [ ] 夜间/昼间速度差异已正确应用
- [ ] 桥梁隘口通过时间包含排队等待时间
- [ ] 保障停留时间合理（油料补给/休整等）
- [ ] 全程总耗时等于各段耗时与停留时间之和
- [ ] 各经过点到达时间按顺序递增
- [ ] 时间余量计算正确且最晚到达时限引用准确
- [ ] 关键敏感环节标注正确
- [ ] 延误传递效应评估合理
- [ ] 里程-时间对照数据可供行军监控使用
