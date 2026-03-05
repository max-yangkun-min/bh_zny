# 卫勤救护计划

## 目的

卫勤救护计划是保障参战人员生命安全和维持部队战斗意志的关键环节。本子技能根据部队部署态势、预期伤亡评估及战场纵深，科学规划各级救护站的设置位置，建立从前沿到后方的多级伤员救治与后送体系，确保伤员在黄金救治时间内获得有效救治。

在后勤保障计划的整体工作流中，卫勤救护与弹药补给、油料保障和装备抢修计划并行执行。其上游依赖兵力部署态势和预期伤亡评估（来源于代价评估和兵力编成数据），同时参考后方医疗机构位置和接收能力。下游产出将汇入计划综合集成环节，且后送路线需与补给路线进行道路资源协调。

卫勤救护计划的配置质量直接影响伤员的存活率和部队的战斗意志。救护站设置位置过远将延误急救时间，后送路线规划不当将增加伤员途中死亡风险。特别是在突破阶段等高伤亡阶段，卫勤力量配置不足将导致救治体系崩溃，严重影响部队士气。

## 前置条件

- 部队部署位置及兵力规模数据已获取
- 预期伤亡评估（各阶段预计伤亡率及伤类构成）已完成
- 现有卫勤力量编成数据可用
- 后方医疗机构位置及接收能力已确认
- 医疗运输工具配置情况已明确

## 输入

| 输入 | 来源 | 说明 |
|------|------|------|
| 部队部署位置及兵力规模 | 战场态势获取/我情分析 | 各作战单元位置和人员编制数 |
| 预期伤亡评估 | 代价评估/兵棋推演 | 各阶段预计伤亡率、伤亡人数和伤类构成 |
| 现有卫勤力量编成 | 我情分析技能 | 救护所、野战医院、医疗队配置 |
| 后方医疗机构 | 后勤态势数据 | 后方野战医院位置、接收能力和专科配置 |
| 医疗运输工具 | 我情分析技能 | 救护车、医疗直升机等数量和性能 |

## 工作流步骤

### 步骤 1: 救护站部署规划

依据部队部署态势和各阶段预期伤亡评估，确定各级救护站的最优设置位置。

- 工具调用：`plan_medical_stations(unit_positions, casualty_estimate, medical_assets)`
- 确定各级救护站的设置层级：战地急救点（营级前沿）、旅救护所（旅后方）、师救护所/野战医院（后方）
- 选择各救护站位置：确保前沿救治半径覆盖所有作战单元，急救点距前沿不超过1-2公里
- 评估各救护站救治能力：同时收治伤员数量、手术能力、重症监护能力
- 划分各救护站责任区域，避免责任区域重叠或遗漏
- 规划药品和血液前置储备品种及数量

救护站层级配置示例：

| 层级 | 名称 | 距前沿距离 | 救治能力 | 职责 |
|------|------|-----------|---------|------|
| 一级 | 战地急救点 | 0.5-2km | 紧急止血、伤员分类 | 前沿急救和分类 |
| 二级 | 旅救护所 | 5-8km | 同时收治40人 | 紧急手术和稳定伤情 |
| 三级 | 野战医院 | 15-25km | 综合救治 | 确定性治疗 |

### 步骤 2: 伤员后送路线规划

根据救护站层级布局和后方医院接收能力，规划多条伤员后送路线。

- 工具调用：`plan_evacuation_routes(stations, hospitals, transport_assets, road_conditions)`
- 规划主后送路线：从前沿急救点经旅救护所至后方野战医院的完整后送链路
- 规划备用后送路线：主路线受阻时的替代路线
- 标定各路线的转运节点和各段预计后送时间
- 规划直升机后送方案：确定着陆场位置，优先后送危重伤员
- 编制医疗运输工具调度方案（救护车班次、直升机班次）

### 步骤 3: 黄金救治时间验证

对照黄金救治时间标准，验证后送路线时效性。

- 校验从前沿受伤到到达旅救护所的总时间是否在60分钟以内
- 校验从旅救护所到野战医院的后送时间是否满足手术时限要求
- 识别后送链路中的时间瓶颈（如道路拥堵、渡河等待等）
- 必要时增设前沿急救点或调整直升机后送方案
- 评估恶劣天气（直升机无法起飞）时的纯地面后送时效性

## 产出规范

### 数据产出

#### 数据格式
```json
{
  "medical_stations": [
    {
      "station_id": "string — 救护站编号",
      "station_name": "string — 名称",
      "level": "string — 层级(急救点/旅救护所/野战医院)",
      "coordinate": "string — 坐标",
      "capacity": "number — 同时收治能力(人)",
      "responsibility_area": "string — 责任区域描述",
      "surgical_capability": "boolean — 是否具备手术能力",
      "medical_supplies": [
        {"item": "string — 药品/器材名称", "quantity": "number"}
      ]
    }
  ],
  "evacuation_routes": {
    "primary_route": {
      "route_name": "string",
      "segments": [
        {
          "from": "string — 起点",
          "to": "string — 终点",
          "distance_km": "number",
          "estimated_time_min": "number",
          "transport_mode": "string — 运输方式"
        }
      ],
      "total_time_min": "number — 全程后送总时间"
    },
    "alternate_route": {
      "route_name": "string",
      "total_time_min": "number"
    },
    "helicopter_plan": {
      "landing_zone": "string — 着陆场位置",
      "available_aircraft": "number — 可用直升机数量",
      "flight_time_min": "number — 飞行时间",
      "capacity_per_sortie": "number — 每架次运送人数",
      "priority": "string — 优先后送标准"
    }
  },
  "golden_hour_compliance": {
    "frontline_to_aid_station_min": "number — 前沿至急救点时间",
    "aid_station_to_hospital_min": "number — 急救点至医院时间",
    "total_min": "number — 全程时间",
    "compliant": "boolean — 是否满足黄金时间要求"
  }
}
```

#### 数据示例
```json
{
  "medical_stations": [
    {
      "station_id": "MS-01",
      "station_name": "第1营战地急救点",
      "level": "急救点",
      "coordinate": "41.23°N/123.43°E",
      "capacity": 10,
      "responsibility_area": "第195旅第1合成营作战地域",
      "surgical_capability": false,
      "medical_supplies": [
        {"item": "止血带", "quantity": 50},
        {"item": "急救包", "quantity": 100}
      ]
    },
    {
      "station_id": "MS-02",
      "station_name": "第195旅救护所",
      "level": "旅救护所",
      "coordinate": "41.20°N/123.39°E",
      "capacity": 40,
      "responsibility_area": "第195旅全旅作战地域",
      "surgical_capability": true,
      "medical_supplies": [
        {"item": "手术器械套", "quantity": 4},
        {"item": "全血储备", "quantity": 20}
      ]
    }
  ],
  "evacuation_routes": {
    "primary_route": {
      "route_name": "后送线-甲",
      "segments": [
        {
          "from": "第1营急救点(41.23°N/123.43°E)",
          "to": "旅救护所(41.20°N/123.39°E)",
          "distance_km": 5,
          "estimated_time_min": 15,
          "transport_mode": "救护车"
        },
        {
          "from": "旅救护所",
          "to": "后方野战医院(41.10°N/123.28°E)",
          "distance_km": 18,
          "estimated_time_min": 35,
          "transport_mode": "救护车"
        }
      ],
      "total_time_min": 50
    },
    "alternate_route": {
      "route_name": "后送线-乙（东侧山路）",
      "total_time_min": 65
    },
    "helicopter_plan": {
      "landing_zone": "旅救护所南侧开阔地(41.19°N/123.39°E)",
      "available_aircraft": 2,
      "flight_time_min": 12,
      "capacity_per_sortie": 3,
      "priority": "危重伤员优先（颅脑损伤、大出血、胸腹贯通伤）"
    }
  },
  "golden_hour_compliance": {
    "frontline_to_aid_station_min": 8,
    "aid_station_to_hospital_min": 35,
    "total_min": 50,
    "compliant": true
  }
}
```

### 报告产出

#### 格式模板

预期各阶段伤亡评估：[阶段1]预计伤亡[人数]，[阶段2]预计伤亡[人数]。救护站部署：[救护所]设于[位置]，救治能力[能力]，责任区域[区域]。伤员后送路线：主路线自[起点]至[终点]，预计后送时间[时间]。直升机后送方案：[方案描述]。

#### 报告示例

预期各阶段伤亡评估：火力准备阶段预计伤亡5人，突破阶段预计伤亡47人（含重伤15人），纵深作战阶段预计伤亡37人。全过程预计总伤亡89人。救护站部署：第195旅救护所设于柳树庄(41.20°N/123.39°E)，同时收治能力40人，责任区域覆盖全旅作战地域；第1营战地急救点设于突破阵地后方800米处(41.23°N/123.43°E)。伤员后送主路线自前沿急救点经旅救护所至后方野战医院(41.10°N/123.28°E)，全程约23公里，后送时间50分钟（救护车）/12分钟（直升机）。直升机后送：配属2架直-9C医疗直升机，着陆场设于旅救护所南侧，优先后送危重伤员，黄金时间内可后送6人次。

## 质量检查清单
- [ ] 各级救护站设置层级完整（急救点/旅救护所/野战医院）
- [ ] 前沿急救点距作战单元不超过2公里
- [ ] 各救护站救治能力评估与预期伤亡规模匹配
- [ ] 责任区域划分无遗漏
- [ ] 主后送路线覆盖全部救护站至后方医院链路
- [ ] 备用后送路线确实能绕避主路线的关键风险点
- [ ] 全程后送时间满足黄金救治时间标准（60分钟内）
- [ ] 直升机着陆场选址符合起降条件
- [ ] 药品和血液前置储备品种及数量与伤类构成匹配
- [ ] 后送路线不与补给路线产生严重道路冲突
- [ ] 已评估恶劣天气下的纯地面后送时效性
