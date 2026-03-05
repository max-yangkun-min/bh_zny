# 路线规划

## 目的

路线规划系统规划部队机动路线方案，包括主路线、备选路线及沿途保障点位的选定与标注，为整个机动计划编制提供路线基础。该子技能综合考虑起止点位置、沿途地形条件、道路通行能力、敌方威胁态势和桥梁隘口等关键地形对通行的影响，规划安全性与通行效率兼顾的机动路线。

在部队机动计划的整体工作流中，路线规划是首先执行的子技能，为后续机动时间表编制、行军序列编组和机动防护设计提供路线基础数据。其上游依赖作战方案框架提供的阶段划分和行动时间要求，以及力量同步协调确定的各力量机动时间窗口。下游产出的路线方案数据是机动时间表和行军序列的核心输入。

路线规划的质量直接决定部队机动的安全性和效率。路线选择不当可能导致部队暴露于敌方火力之下、通过瓶颈时拥堵延误，或因桥梁承载不足导致重型装备无法通行。保障点位的合理配置则确保机动全程的后勤保障连续性。

## 前置条件

- 机动起止点坐标及中间必经点已明确
- 作战地域数字地形数据已获取（含道路网、桥梁、隘口数据）
- 敌方火力威胁与侦察监视覆盖分布评估已完成
- 参与机动的部队编成与装备类型已确定
- 气象条件对道路通行的影响已评估

## 输入

| 输入 | 来源 | 说明 |
|------|------|------|
| 机动起止点坐标 | 作战方案框架 | 集结地域和进攻出发阵地坐标 |
| 中间必经点 | 作战方案框架/上级指示 | 必须经过的中间控制点 |
| 数字地形数据 | 战场环境分析技能 | 道路网等级、通行能力、桥梁承载、隘口通过能力 |
| 敌方威胁分布 | 敌情分析技能 | 敌方火力覆盖范围、侦察监视覆盖区域 |
| 装备通行参数 | 我情分析技能 | 重型装备尺寸、重量、转弯半径等数据 |
| 气象影响评估 | 战场环境分析技能 | 降雨/降雪/雾对道路通行能力的影响 |

## 工作流步骤

### 步骤 1: 路线规划与生成

输入起止点、地形数据和威胁态势，调用工具基于多约束条件路径优化算法规划路线。

- 工具调用：`plan_movement_routes(origin, destination, waypoints, terrain_data, threat_data, vehicle_params)`
- 参数说明：
  - `origin`：起点坐标（如驻训基地 41.95°N/123.20°E）
  - `destination`：终点坐标（如进攻出发阵地 41.83°N/123.38°E）
  - `waypoints`：中间必经点列表
  - `terrain_data`：道路网等级、桥梁承载、隘口参数
  - `threat_data`：敌方火力和侦察覆盖分布
  - `vehicle_params`：最重装备的重量、尺寸约束
- 规划主路线：综合距离最短和安全性最优的平衡方案
- 规划备选路线：至少1条完全不与主路线重叠的替代路线
- 每条路线包含：完整道路段序列、通过关键地形的处置方案、威胁暴露段标识和规避措施

路线评估维度：

| 评估维度 | 说明 | 评分方法 |
|----------|------|----------|
| 安全性 | 暴露于敌火力/侦察的程度 | 暴露段越短分越高 |
| 通行效率 | 道路等级和通过速度 | 平均行军速度越高分越高 |
| 保障便利性 | 沿途保障条件 | 可用保障点位越多分越高 |
| 重装适通性 | 桥梁承载和道路宽度 | 全线满足重装通行分最高 |

### 步骤 2: 保障点位识别与选定

在各条路线沿途识别和选定保障点位。

- 工具调用：`identify_route_support_points(route_set, support_requirements)`
- 识别保障点位类型：
  - 油料补给站：选择路旁开阔地，满足油罐车停靠和加油作业要求
  - 装备抢修点：选择有工间或遮蔽条件的区域，便于抢修作业
  - 医疗救护站：选择近水源、有建筑物的区域，便于伤员收治
  - 人员休整区域：选择有隐蔽条件的开阔地，满足营级规模休整
- 确定各保障点位的容量、开设条件和建议负责单位
- 标注各保障点位的坐标和与主路线的距离

### 步骤 3: 路线方案综合评估

对各路线方案进行综合比较评估。

- 从安全性、通行效率、保障便利性和重装适通性四个维度对各路线进行评分
- 计算各路线综合评分，标注各路线的优劣势
- 明确各路线的适用条件（主路线的正常使用条件、备选路线的启用条件）
- 标注主路线与备选路线之间的关键差异和切换节点

## 产出规范

### 数据产出

#### 数据格式
```json
{
  "route_set": {
    "primary_route": {
      "route_name": "string — 路线代号",
      "origin": {"name": "string", "coordinate": "string"},
      "destination": {"name": "string", "coordinate": "string"},
      "waypoints": [{"name": "string", "coordinate": "string"}],
      "total_distance_km": "number — 总距离",
      "road_segments": [
        {
          "from": "string", "to": "string",
          "distance_km": "number", "road_class": "string",
          "min_width_m": "number", "bridge_capacity_tons": "number|null"
        }
      ],
      "threat_exposure": [
        {"segment": "string", "threat_type": "string", "length_km": "number", "mitigation": "string"}
      ],
      "scores": {
        "safety": "number", "efficiency": "number",
        "support": "number", "heavy_vehicle": "number", "total": "number"
      }
    },
    "alternate_routes": [
      {
        "route_name": "string",
        "total_distance_km": "number",
        "scores": {"safety": "number", "efficiency": "number", "total": "number"},
        "activation_condition": "string — 启用条件",
        "comparison_with_primary": "string — 与主路线比较"
      }
    ]
  },
  "support_points": [
    {
      "point_id": "string — 保障点编号",
      "point_type": "string — 类型(油料/抢修/医疗/休整)",
      "location_name": "string — 位置名称",
      "coordinate": "string — 坐标",
      "capacity": "string — 容量描述",
      "setup_conditions": "string — 开设条件",
      "suggested_unit": "string — 建议负责单位"
    }
  ]
}
```

#### 数据示例
```json
{
  "route_set": {
    "primary_route": {
      "route_name": "铁流-1",
      "origin": {"name": "驻训基地", "coordinate": "41.95°N/123.20°E"},
      "destination": {"name": "进攻出发阵地", "coordinate": "41.83°N/123.38°E"},
      "waypoints": [
        {"name": "王家屯", "coordinate": "41.92°N/123.25°E"},
        {"name": "青石桥", "coordinate": "41.89°N/123.30°E"},
        {"name": "柳河镇", "coordinate": "41.86°N/123.34°E"}
      ],
      "total_distance_km": 42,
      "road_segments": [
        {"from": "驻训基地", "to": "王家屯", "distance_km": 12, "road_class": "省道", "min_width_m": 8.0, "bridge_capacity_tons": null},
        {"from": "王家屯", "to": "青石桥", "distance_km": 10, "road_class": "省道", "min_width_m": 7.0, "bridge_capacity_tons": 60},
        {"from": "青石桥", "to": "柳河镇", "distance_km": 8, "road_class": "县道", "min_width_m": 6.5, "bridge_capacity_tons": 60},
        {"from": "柳河镇", "to": "进攻出发阵地", "distance_km": 12, "road_class": "县道", "min_width_m": 6.0, "bridge_capacity_tons": null}
      ],
      "threat_exposure": [
        {"segment": "青石桥至柳河镇", "threat_type": "敌无人机巡逻范围边缘", "length_km": 8, "mitigation": "夜间行军+红外遮障"},
        {"segment": "柳河镇至目的地", "threat_type": "敌炮兵远程火力覆盖区", "length_km": 6, "mitigation": "快速通过+烟幕遮障"}
      ],
      "scores": {"safety": 78, "efficiency": 86, "support": 82, "heavy_vehicle": 85, "total": 82}
    },
    "alternate_routes": [
      {
        "route_name": "铁流-2",
        "total_distance_km": 56,
        "scores": {"safety": 92, "efficiency": 58, "total": 71},
        "activation_condition": "主路线青石桥段遭敌火力封锁或桥梁被毁时启用",
        "comparison_with_primary": "距离增加14km，安全性优（全程山区地形遮蔽），通行效率劣（山路限速30km/h）"
      }
    ]
  },
  "support_points": [
    {"point_id": "BP-01", "point_type": "油料补给", "location_name": "王家屯东侧空地", "coordinate": "41.92°N/123.26°E", "capacity": "80吨油料储备", "setup_conditions": "路旁开阔地200m²", "suggested_unit": "旅保障营油料连"},
    {"point_id": "BP-02", "point_type": "装备抢修", "location_name": "青石桥西500m", "coordinate": "41.89°N/123.29°E", "capacity": "含抢修工间和备件库", "setup_conditions": "有民房可用作工间", "suggested_unit": "旅修理所前出分队"},
    {"point_id": "BP-03", "point_type": "医疗救护", "location_name": "柳河镇卫生院", "coordinate": "41.86°N/123.34°E", "capacity": "同时收治20名伤员", "setup_conditions": "有建筑物和水源", "suggested_unit": "旅卫生连"},
    {"point_id": "BP-04", "point_type": "人员休整", "location_name": "柳河镇中学操场", "coordinate": "41.86°N/123.35°E", "capacity": "1个营级单位同时休整", "setup_conditions": "围墙遮蔽的开阔地", "suggested_unit": "各营自行组织"}
  ]
}
```

### 报告产出

#### 格式模板

主路线：代号"[路线名]"，[起点]至[终点]，全程[距离]km，途经[经过点列表]。道路等级[等级]，综合评分[分数]分。沿途威胁暴露段[数量]处。备选路线：代号"[路线名]"，全程[距离]km，综合评分[分数]分，适用条件：[条件]。沿途保障点位[数量]处：[保障点列表]。

#### 报告示例

主路线：代号"铁流-1"，起点驻训基地(41.95°N/123.20°E)至进攻出发阵地(41.83°N/123.38°E)，全程42km，途经王家屯、青石桥、柳河镇。道路等级为省道+县道，最小通行宽度6.5m，桥梁3座（最小承载60吨，满足99A主战坦克通行），综合评分82分（安全性78/通行效率86）。沿途威胁暴露段2处：青石桥至柳河镇段8km位于敌无人机巡逻范围边缘，柳河镇至目的地段6km位于敌炮兵远程火力覆盖区。备选路线：代号"铁流-2"，经南侧山区公路全程56km，综合评分71分，适用条件为主路线桥梁被毁或遭火力封锁。沿途保障点位4处：BP-01油料补给站（王家屯）、BP-02装备抢修点（青石桥）、BP-03医疗救护站（柳河镇）、BP-04人员休整区域（柳河镇）。

## 质量检查清单
- [ ] 起止点坐标与作战方案框架一致
- [ ] 主路线全线桥梁承载满足最重装备通行要求
- [ ] 备选路线与主路线不共用关键瓶颈节点（如同一桥梁）
- [ ] 威胁暴露段已全部识别并标注规避措施
- [ ] 路线综合评分维度完整（安全性/通行效率/保障/重装适通性）
- [ ] 保障点位类型覆盖四类（油料/抢修/医疗/休整）
- [ ] 各保障点位坐标标注准确
- [ ] 备选路线启用条件明确可判断
- [ ] 道路最小通行宽度满足行军纵队要求
- [ ] 气象条件对道路通行的影响已纳入评估
- [ ] 主备路线切换节点已标明
