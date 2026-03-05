# 弹药补给计划

## 目的

弹药补给计划是维持部队持续作战能力的核心后勤要素，依据火力计划中各阶段火力任务的弹药消耗预估与作战持续时间，系统计算各型弹药需求基数，并规划安全高效的补给路线与补给时机方案。该子技能确保各阶段火力打击不因弹药短缺而中断。

在后勤保障计划的整体工作流中，弹药补给计划与油料保障、卫勤救护和装备抢修计划并行执行，四条保障线路同时推进。其上游主要依赖火力支援计划提供的各阶段弹药消耗参数和作战持续时间，同时参考部队机动计划确定的前沿部队部署态势。下游产出将汇入计划综合集成环节，与其他保障方案统一校验。

弹药补给计划的精确性直接关系到火力打击的持续性和稳定性。需求量计算不足将导致关键阶段火力中断，补给路线规划不当将导致弹药无法及时前送。特别是精确制导弹药等高价值稀缺弹药的保障，余量极小，必须做到精确计算、精准保障。

## 前置条件

- 火力支援计划已完成，各阶段火力任务及弹药消耗标准已明确
- 作战持续时间及阶段划分已确定
- 参战部队装备编成及弹药基数配备情况已获取
- 弹药库位置、库存量及道路交通条件数据可用

## 输入

| 输入 | 来源 | 说明 |
|------|------|------|
| 火力计划 | 火力支援计划技能 | 各阶段火力任务及各型弹药消耗标准 |
| 作战持续时间及阶段划分 | 作战方案框架 | 火力准备、突破、纵深作战等阶段的时间安排 |
| 装备编成及弹药基数配备 | 我情分析技能 | 各型火炮/火箭炮/制导弹药的数量及携行基数 |
| 弹药库位置及库存量 | 后勤态势数据 | 各级弹药库的坐标、库存品种和数量 |
| 道路交通条件 | 战场环境分析技能 | 补给路线沿途道路等级、通行能力和威胁评估 |

## 工作流步骤

### 步骤 1: 弹药需求计算

依据火力计划各阶段任务量和弹药消耗标准，逐型号计算各阶段弹药需求总量及峰值消耗速率。

- 工具调用：`calculate_ammo_requirements(fire_plan, duration, equipment_composition)`
- 按弹药型号逐项统计各阶段消耗量：火力准备阶段、突破阶段、纵深作战阶段分别计算
- 识别峰值消耗时段和峰值消耗速率（如火力准备阶段炮兵齐射的瞬时消耗）
- 计算弹药基数换算，与现有库存进行比对
- 标注库存紧张弹种（消耗量接近或超过库存量的弹药型号）

弹药需求计算示例结构：

| 弹药型号 | 火力准备 | 突破阶段 | 纵深作战 | 总需求 | 峰值速率 | 库存量 | 余量 |
|----------|---------|---------|---------|--------|---------|--------|------|
| 152mm杀爆弹 | 108发 | 72发 | 36发 | 216发 | 36发/10min | 300发 | 84发 |
| 精确制导弹药 | 3枚 | 3枚 | 2枚 | 8枚 | - | 10枚 | 2枚 |

### 步骤 2: 补给路线规划

综合弹药库分布、前沿部队位置、道路通行能力及敌方火力威胁区域，规划主备补给路线和补给时机。

- 工具调用：`plan_ammo_supply_route(ammo_depots, unit_positions, road_conditions, threat_zones)`
- 规划主补给路线：选择距离最短、通行能力最强的道路，标注全程距离和预计运输时间
- 规划备用补给路线：避开主路线可能受阻的关键节点，确保主路线被切断时仍可保障
- 识别路线上的威胁暴露段，提出遮障和防护建议
- 确定中转点位置，提高弹药前送效率

### 步骤 3: 补给时机与运力校验

校验补给路线的运力是否满足峰值消耗需求，确定各阶段补给发起时间。

- 根据峰值消耗速率和运输车辆装载量，计算所需运输车次和频次
- 确定各阶段补给发起时间和预计到达时间，编制补给时机表
- 校验运力是否满足最大消耗阶段的补给需求
- 必要时调整补给批次安排或前置储备点位，减少前送距离

## 产出规范

### 数据产出

#### 数据格式
```json
{
  "ammo_requirements": {
    "total_by_type": [
      {
        "ammo_type": "string — 弹药型号",
        "phase_consumption": {
          "fire_preparation": "number — 火力准备阶段消耗",
          "breakthrough": "number — 突破阶段消耗",
          "deep_operations": "number — 纵深作战阶段消耗"
        },
        "total_required": "number — 总需求量",
        "peak_rate": "string — 峰值消耗速率",
        "current_stock": "number — 当前库存",
        "remaining": "number — 余量",
        "stock_warning": "boolean — 库存预警"
      }
    ]
  },
  "supply_route_plan": {
    "primary_route": {
      "route_name": "string — 路线代号",
      "origin": {"name": "string", "coordinate": "string"},
      "destination": {"name": "string", "coordinate": "string"},
      "waypoints": [{"name": "string", "coordinate": "string"}],
      "total_distance_km": "number",
      "estimated_time_min": "number",
      "threat_exposure_segments": ["string — 暴露段描述"]
    },
    "alternate_route": {
      "route_name": "string",
      "total_distance_km": "number",
      "estimated_time_min": "number"
    }
  },
  "supply_schedule": [
    {
      "batch_id": "string — 补给批次编号",
      "trigger_time": "string — 发起时间",
      "estimated_arrival": "string — 预计到达时间",
      "ammo_types": ["string — 补给弹种"],
      "quantity": "string — 补给数量"
    }
  ]
}
```

#### 数据示例
```json
{
  "ammo_requirements": {
    "total_by_type": [
      {
        "ammo_type": "152毫米杀爆弹",
        "phase_consumption": {
          "fire_preparation": 108,
          "breakthrough": 72,
          "deep_operations": 36
        },
        "total_required": 216,
        "peak_rate": "36发/10分钟",
        "current_stock": 300,
        "remaining": 84,
        "stock_warning": false
      },
      {
        "ammo_type": "雷霆-2型制导弹药",
        "phase_consumption": {
          "fire_preparation": 3,
          "breakthrough": 3,
          "deep_operations": 2
        },
        "total_required": 8,
        "peak_rate": "-",
        "current_stock": 10,
        "remaining": 2,
        "stock_warning": true
      }
    ]
  },
  "supply_route_plan": {
    "primary_route": {
      "route_name": "补给线-甲",
      "origin": {"name": "后方弹药库", "coordinate": "41.15°N/123.30°E"},
      "destination": {"name": "第195旅前沿弹药配给点", "coordinate": "41.22°N/123.42°E"},
      "waypoints": [{"name": "柳树庄中转点", "coordinate": "41.18°N/123.36°E"}],
      "total_distance_km": 22,
      "estimated_time_min": 45,
      "threat_exposure_segments": ["柳树庄至前沿段8km位于敌炮兵射程内"]
    },
    "alternate_route": {
      "route_name": "补给线-乙",
      "total_distance_km": 28,
      "estimated_time_min": 60
    }
  },
  "supply_schedule": [
    {
      "batch_id": "AMMO-B01",
      "trigger_time": "2024-03-16T06:30:00+08:00",
      "estimated_arrival": "2024-03-16T07:15:00+08:00",
      "ammo_types": ["152毫米杀爆弹"],
      "quantity": "72发（突破阶段补给）"
    }
  ]
}
```

### 报告产出

#### 格式模板

依据火力支援计划各阶段火力任务，计算弹药需求如下：[弹种1]总需求[数量]（各阶段消耗明细），峰值消耗速率[速率]。[弹种2]总需求[数量]。补给路线方案：主路线自[起点]经[途经节点]至[终点]，全程[距离]，预计运输时间[时间]。备用路线[描述]。补给时机：[阶段]前[时间]发起首批补给。

#### 报告示例

依据火力支援计划各阶段火力任务，弹药需求如下：152毫米杀爆弹总需求216发（火力准备阶段108发、突破阶段72发、纵深作战阶段36发），峰值消耗速率36发/10分钟。雷霆-2型制导弹药总需求8枚（库存10枚，余量仅2枚，需在D-1日确认到位）。补给路线方案：主路线自后方弹药库(41.15°N/123.30°E)经柳树庄中转点至第195旅前沿弹药配给点，全程22公里，预计运输时间45分钟。备用路线经东侧山路全程28公里。补给时机：火力准备阶段结束后（0630时）发起首批152毫米杀爆弹补给。

## 质量检查清单
- [ ] 各型弹药需求量与火力计划的任务量和消耗标准一致
- [ ] 峰值消耗速率标注准确，对应正确的作战阶段
- [ ] 弹药基数换算正确
- [ ] 库存紧张弹种已标注预警（余量低于20%）
- [ ] 主补给路线距离和运输时间计算合理
- [ ] 备用补给路线确实能绕避主路线的关键风险点
- [ ] 威胁暴露段已识别并提出防护建议
- [ ] 补给时机与各阶段作战节奏匹配
- [ ] 运力校验确认能满足峰值消耗需求
- [ ] 精确制导弹药等稀缺弹种单独标注保障措施
