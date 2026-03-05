# 火力协同

## 目的

火力协同负责在空间协同设计完成后，设计火力协同方案，核心内容包括各火力单元的目标分配、射击时序编排以及安全距离计算与约束设定。火力协同是确保火力打击效果最大化同时避免误伤的关键环节，需要在各火力单元之间建立精确的目标分配和射击时序关系。

作为力量同步协调的第三个子技能，火力协同承接空间协同（space-coordination）的区域划分结果和协调措施，在空间约束下进行目标分配和安全距离计算。火力分界线（FSCL）、限制线（RFL）等空间协调措施直接约束火力单元的射击区域和审批流程。火力协同的产出是信息协同（info-coordination）设计火力召唤和通报程序的基础。

安全距离的精确计算是保障己方部队在火力支援下安全行动的底线要求。一旦安全距离计算不准确或约束设定不合理，将导致友军误伤或火力支援无法有效实施——两者都是不可接受的后果。

## 前置条件

- 空间协同（space-coordination）已完成，作战区域划分和协调措施可用
- 火力支援计划已完成，火力打击顺序表和弹药分配方案可用
- 各编组行动位置和推进计划已明确
- 各火力单元技术参数（射程、精度、杀伤半径、射速）已确定
- 工具 `assign_fire_targets` 和 `calculate_safe_distances` 可调用

## 输入

| 输入 | 来源 | 说明 |
|------|------|------|
| 火力打击顺序表和弹药分配方案 | 火力支援计划 (firepower-planning) 产出 | 各阶段火力任务和弹药配置 |
| 各编组行动位置和推进计划 | 方案资源分配 (task-assignment) 产出 | 各时刻己方部队预计位置 |
| 作战区域划分和协调措施 | space-coordination 产出 | FSCL/RFL位置及管理规则 |
| 各火力单元技术参数 | 装备数据 | 射程、精度（CEP）、杀伤半径、射速 |

## 工作流步骤

### 步骤 1: 火力目标分配

调用 `assign_fire_targets` 工具，执行目标-火力单元最优匹配计算。

工具调用参数：
```
assign_fire_targets(
  fire_units=[
    {unit_id: "ART-302", capability: "152mm自行榴弹炮x18", position: "41.88°N/123.36°E", max_range: 30},
    {unit_id: "MLRS-01", capability: "122mm火箭炮x12", position: "41.87°N/123.35°E", max_range: 40},
    {unit_id: "ATGM-01", capability: "反坦克导弹x8", position: "随主攻群推进", max_range: 4},
    {unit_id: "MRT-01", capability: "120mm迫击炮x6", position: "随主攻群推进", max_range: 8}
  ],
  targets=[
    {target_id: "TGT-01", type: "炮兵阵地", position: "41.78°N/123.42°E", priority: 1},
    {target_id: "TGT-02", type: "指挥所", position: "41.80°N/123.40°E", priority: 1},
    ...共12个目标
  ]
)
```

工具输出各火力单元的目标分配表，包含射击方式、射击时序和弹药消耗。

### 步骤 2: 安全距离计算

调用 `calculate_safe_distances` 工具，计算各射击任务的安全距离并设置安全约束条件。

工具调用参数：
```
calculate_safe_distances(
  firing_tasks=[
    {task_id: "FT-01", unit: "ART-302", target: "TGT-01", ammo: "152mm榴弹"},
    {task_id: "FT-07", unit: "MLRS-01", target: "TGT-07", ammo: "122mm火箭弹"}
    ...
  ],
  friendly_positions=[
    {unit: "主攻群前锋", position: "41.82°N/123.38°E", time: "H+30min"},
    {unit: "助攻群侧翼", position: "41.83°N/123.32°E", time: "H+30min"}
  ],
  ammo_params={
    "152mm榴弹": {kill_radius: 30, cep: 45},
    "152mm制导炮弹": {kill_radius: 25, cep: 10},
    "122mm火箭弹": {kill_radius: 40, cep: 80}
  }
)
```

工具输出各射击任务的安全距离值、安全裕度和违反约束项。

### 步骤 3: Agent综合审核与调整

Agent综合两项工具输出结果进行审核：

- **分配合理性审查**: 目标与火力单元的匹配是否充分利用各单元优势
- **安全约束可执行性**: 安全距离要求是否在实际作战中可严格执行
- **不满足项调整**: 对不满足安全距离要求的射击任务提出具体调整方案

常见调整策略：

| 调整策略 | 适用场景 | 示例 |
|----------|----------|------|
| 调整射击时机 | 己方部队将通过目标区域 | 等主攻群通过PL-ALPHA后再射击 |
| 更换弹种 | 散布过大接近己方 | 由榴弹改为制导炮弹缩小散布 |
| 调整己方位置 | 射击必须执行而距离不足 | 己方部队暂停推进至射击结束 |
| 更换火力单元 | 角度导致散布朝己方 | 改用其他位置的火力单元 |

## 产出规范

### 数据产出

#### 数据格式
```json
{
  "target_assignments": [
    {
      "fire_unit": "string, 火力单元编号",
      "assigned_targets": [
        {
          "target_id": "string",
          "firing_method": "string, 射击方式",
          "firing_sequence": "integer, 射击顺序",
          "ammo_type": "string, 弹药类型",
          "ammo_count": "integer, 弹药消耗"
        }
      ]
    }
  ],
  "safety_distances": [
    {
      "task_id": "string, 射击任务编号",
      "nearest_friendly": "string, 最近己方单位",
      "distance_m": "integer, 距离(m)",
      "safe_distance_m": "integer, 安全距离要求(m)",
      "safety_margin_pct": "float, 安全裕度(%)",
      "status": "string, 满足/不满足"
    }
  ],
  "adjustments": [
    {
      "task_id": "string",
      "adjustment": "string, 调整内容",
      "rationale": "string, 调整理由"
    }
  ]
}
```

#### 数据示例
```json
{
  "target_assignments": [
    {
      "fire_unit": "ART-302（炮兵302团）",
      "assigned_targets": [
        {"target_id": "TGT-01", "firing_method": "急促射+精确打击", "firing_sequence": 1, "ammo_type": "152mm榴弹+制导炮弹", "ammo_count": 168},
        {"target_id": "TGT-02", "firing_method": "精确打击", "firing_sequence": 2, "ammo_type": "152mm制导炮弹", "ammo_count": 12}
      ]
    },
    {
      "fire_unit": "MLRS-01（火箭炮营）",
      "assigned_targets": [
        {"target_id": "TGT-05", "firing_method": "齐射覆盖", "firing_sequence": 1, "ammo_type": "122mm火箭弹", "ammo_count": 80},
        {"target_id": "TGT-06", "firing_method": "齐射覆盖", "firing_sequence": 2, "ammo_type": "122mm火箭弹", "ammo_count": 80}
      ]
    }
  ],
  "safety_distances": [
    {
      "task_id": "FT-07",
      "nearest_friendly": "主攻群前锋",
      "distance_m": 380,
      "safe_distance_m": 500,
      "safety_margin_pct": -24.0,
      "status": "不满足"
    },
    {
      "task_id": "FT-11",
      "nearest_friendly": "助攻群侧翼",
      "distance_m": 420,
      "safe_distance_m": 500,
      "safety_margin_pct": -16.0,
      "status": "不满足"
    }
  ],
  "adjustments": [
    {
      "task_id": "FT-07",
      "adjustment": "等主攻群通过PL-ALPHA（41.78°N）后再实施射击",
      "rationale": "TGT-07距主攻群前锋最近距离仅380m（安全距离要求500m）"
    },
    {
      "task_id": "FT-11",
      "adjustment": "弹种由152mm榴弹改为制导炮弹以缩小散布范围",
      "rationale": "TGT-11距助攻群侧翼420m，制导炮弹CEP从45m降至10m"
    }
  ]
}
```

### 报告产出

#### 格式模板

火力目标分配涉及[火力单元数量]个火力单元、[目标数量]个目标。各火力单元分配情况：[分配详情]。

安全距离计算结果：[射击任务数量]项射击任务中，[满足数量]项满足安全距离要求，[不满足数量]项需调整。最小安全距离[距离]m，安全裕度均值[百分比]%。[调整措施]。

#### 报告示例

火力目标分配涉及4个火力单元（炮兵302团、火箭炮营、反坦克导弹连、迫击炮连）、12个目标。炮兵302团分配6个目标（含2个炮兵阵地、2个指挥所、2个集结区域），射击方式为急促射+精确打击结合，弹药消耗152mm榴弹864发、制导炮弹24发；火箭炮营分配3个面目标，射击方式为齐射覆盖，弹药消耗122mm火箭弹240发；反坦克导弹连分配2个装甲目标，待命直射；迫击炮连分配1个前沿观察哨，伴随射击。

安全距离计算结果：14项射击任务中，12项满足安全距离要求（安全裕度≥15%），2项需调整。TGT-07距主攻群前锋最近距离仅380m（安全距离要求500m），调整为等主攻群通过PL-ALPHA后再实施射击；TGT-11距助攻群侧翼420m，调整弹种由榴弹改为制导炮弹以缩小散布范围。最小安全距离500m，安全裕度均值23.5%。

## 质量检查清单

- [ ] 全部敌方目标均已分配到具体火力单元
- [ ] 目标分配充分利用各火力单元的射程和精度优势
- [ ] 各火力单元弹药消耗未超出携行基数
- [ ] 全部射击任务均已进行安全距离计算
- [ ] 安全距离计算参数（杀伤半径、CEP）准确
- [ ] 不满足安全距离要求的射击任务均有调整方案
- [ ] 调整方案切实可行且不显著降低火力效果
- [ ] 火力分配遵守FSCL和RFL等空间协调措施
- [ ] 射击时序与时间协同的同步矩阵一致
- [ ] 安全裕度均值不低于15%
