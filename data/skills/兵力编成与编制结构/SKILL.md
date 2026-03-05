---
name: 兵力编成与编制结构
description: 查询我方参战部队的编制序列（ORBAT），获取番号、兵种类型、建制等级、兵力规模和建制隶属关系等基础信息，并据此构建完整的部队编制结构树，明确指挥层级和建制关系，为后续装备状态查询、作战能力评估和保障能力分析提供部队清单和组织结构基础。
summary: 查询我方编制序列并构建编制结构树(query_friendly_orbat, build_force_structure)
---

# 我方兵力编成与编制结构分析

## 目的

查询我方参战部队的编制序列（ORBAT），获取番号、兵种类型、建制等级、兵力规模和建制隶属关系等基础信息，并据此构建完整的部队编制结构树，明确指挥层级和建制关系，为后续装备状态查询、作战能力评估和保障能力分析提供部队清单和组织结构基础。

## 前置条件

- 已明确作战区域范围（如 "北部战区"）
- 本子技能为整个我情分析流程的起始节点，无上游依赖
- 后续 equipment-status、friendly-capability、logistics-capability 均依赖本子技能的产出

## 输入

| 输入 | 来源 | 说明 |
|------|------|------|
| area | 上级任务指示 | 作战区域标识，如 `"北部战区"` |

## 工作流步骤

### 步骤 1: 查询我方编制序列

**工具**: `query_friendly_orbat`
**参数**:
- `area`: 作战区域标识字符串

**调用示例**:
```python
query_friendly_orbat(area="北部战区")
```

**预期返回**:
```json
{
  "area": "北部战区",
  "units": [
    {
      "unit_id": "F-DIV-01",
      "name": "蓝方第1合成师",
      "type": "combined_arms",
      "echelon": "division",
      "strength": 13000,
      "parent_unit": "F-CORPS-01",
      "position": {"lat": 40.20, "lon": 117.00},
      "status": "deployed",
      "equipment_count": 300,
      "training_level": 75,
      "morale": 80,
      "logistics_readiness": 72
    },
    {
      "unit_id": "F-BDE-01",
      "name": "蓝方第1合成旅",
      "type": "combined_arms",
      "echelon": "brigade",
      "strength": 4500,
      "parent_unit": "F-DIV-01",
      "position": {"lat": 40.22, "lon": 117.05},
      "status": "deployed",
      "equipment_count": 105,
      "training_level": 78,
      "morale": 82,
      "logistics_readiness": 74
    },
    {
      "unit_id": "F-BDE-03",
      "name": "蓝方装甲旅",
      "type": "armor",
      "echelon": "brigade",
      "strength": 3800,
      "parent_unit": "F-DIV-01",
      "position": {"lat": 40.15, "lon": 117.10},
      "status": "reserve",
      "equipment_count": 130,
      "training_level": 80,
      "morale": 83,
      "logistics_readiness": 75
    },
    {
      "unit_id": "F-BN-01",
      "name": "蓝方第1合成营",
      "type": "combined_arms",
      "echelon": "battalion",
      "strength": 900,
      "parent_unit": "F-BDE-01",
      "position": {"lat": 40.23, "lon": 117.06},
      "status": "deployed",
      "equipment_count": 35,
      "training_level": 79,
      "morale": 83,
      "logistics_readiness": 75
    }
  ],
  "count": 4
}
```

**关键字段说明**:
- `unit_id`: 部队唯一标识，后续所有工具均以此为索引
- `type`: 兵种类型，包括 combined_arms / armor / artillery / air_defense / reconnaissance / engineer / signal / missile / special_forces / aviation / logistics / electronic_warfare / uav / medical / military_police / chemical
- `echelon`: 建制等级，包括 division / brigade / battalion / company
- `strength`: 编制兵力人数
- `parent_unit`: 上级建制单位 ID，用于构建编制树
- `status`: 部署状态，deployed（已部署）或 reserve（预备队）

### 步骤 2: 构建编制结构树

**工具**: `build_force_structure`
**参数**:
- `orbat`: 步骤 1 返回的 units 列表 JSON 字符串，或完整返回对象 `{"units": [...]}`

**调用示例**:
```python
build_force_structure(orbat='{"units": [{"unit_id": "F-DIV-01", "name": "蓝方第1合成师", "type": "combined_arms", "echelon": "division", "strength": 13000, "parent_unit": "F-CORPS-01"}, {"unit_id": "F-BDE-01", "name": "蓝方第1合成旅", "type": "combined_arms", "echelon": "brigade", "strength": 4500, "parent_unit": "F-DIV-01"}, {"unit_id": "F-BDE-03", "name": "蓝方装甲旅", "type": "armor", "echelon": "brigade", "strength": 3800, "parent_unit": "F-DIV-01"}, {"unit_id": "F-BN-01", "name": "蓝方第1合成营", "type": "combined_arms", "echelon": "battalion", "strength": 900, "parent_unit": "F-BDE-01"}]}')
```

**预期返回**:
```json
{
  "force_structure": [
    {
      "unit_id": "F-DIV-01",
      "name": "蓝方第1合成师",
      "type": "combined_arms",
      "echelon": "division",
      "strength": 13000,
      "children": [
        {
          "unit_id": "F-BDE-01",
          "name": "蓝方第1合成旅",
          "type": "combined_arms",
          "echelon": "brigade",
          "strength": 4500,
          "children": [
            {
              "unit_id": "F-BN-01",
              "name": "蓝方第1合成营",
              "type": "combined_arms",
              "echelon": "battalion",
              "strength": 900,
              "children": []
            }
          ]
        },
        {
          "unit_id": "F-BDE-03",
          "name": "蓝方装甲旅",
          "type": "armor",
          "echelon": "brigade",
          "strength": 3800,
          "children": []
        }
      ]
    }
  ],
  "total_units": 4
}
```

**结构树解读要点**:
- 根节点为最高建制单位（`parent_unit` 不在返回列表中的单位归为根）
- `children` 数组包含所有直接下级单位，递归嵌套
- 同一层级单位按原始顺序排列
- `total_units` 为参与构建的全部单位总数

### 步骤 3: Agent 汇总兵力编成概况

**执行方式**: Agent 推理

Agent 基于步骤 1 和步骤 2 的返回数据完成以下分析：

1. **兵力规模统计**: 按建制等级（师/旅/营/连）和兵种类型分别统计部队数量和总兵力
2. **编制完整性检查**: 验证编制结构树中建制层级是否完整（师-旅-营），是否存在缺编或超编
3. **部署状态分布**: 统计已部署（deployed）和预备队（reserve）的兵力比例
4. **提取 unit_ids 清单**: 汇总所有 unit_id，形成列表供后续子技能使用

## 产出规范

### 数据产出

#### 数据格式
```json
{
  "orbat_summary": {
    "area": "北部战区",
    "total_units": 24,
    "total_strength": 42260,
    "by_echelon": {"division": 1, "brigade": 8, "battalion": 12, "company": 3},
    "by_type": {"combined_arms": 8, "armor": 3, "artillery": 3, "air_defense": 1, "other": 9},
    "deployed_count": 20,
    "reserve_count": 4
  },
  "force_structure": "... (步骤 2 返回的完整编制树)",
  "unit_ids": ["F-DIV-01", "F-BDE-01", "F-BDE-02", "F-BDE-03", "F-BN-01", "..."]
}
```

#### 数据示例
```json
{
  "orbat_summary": {
    "area": "北部战区",
    "total_units": 24,
    "total_strength": 42260,
    "by_echelon": {"division": 1, "brigade": 8, "battalion": 12, "company": 3},
    "by_type": {"combined_arms": 8, "armor": 3, "artillery": 3, "air_defense": 1, "reconnaissance": 1, "engineer": 1, "signal": 1, "missile": 1, "special_forces": 1, "aviation": 1, "logistics": 1, "electronic_warfare": 1, "uav": 1, "medical": 1, "military_police": 1, "chemical": 1},
    "deployed_count": 20,
    "reserve_count": 4
  },
  "force_structure": [
    {
      "unit_id": "F-DIV-01",
      "name": "蓝方第1合成师",
      "echelon": "division",
      "children": ["(8个旅级, 若干营级下级单位)"]
    }
  ],
  "unit_ids": ["F-DIV-01", "F-BDE-01", "F-BDE-02", "F-BDE-03", "F-BDE-04", "F-BN-01", "F-BN-02", "F-TANK-01", "F-ARTY-01", "F-ARTY-BN-01", "F-ARTY-BN-02", "F-AD-01", "F-RECON-01", "F-ENG-01", "F-SIG-01", "F-SSM-01", "F-SOF-01", "F-HELO-01", "F-LOG-01", "F-EW-01", "F-UAV-01", "F-MED-01", "F-MP-01", "F-CHEM-01"]
}
```

### 报告产出

#### 格式模板

我方在[区域]方向共投入[数量]个作战单位，总兵力约[人数]人。编制结构包括师级[数量]个、旅级[数量]个、营级[数量]个、连级[数量]个。其中已部署[数量]个单位、预备队[数量]个单位。

最高建制单位为[顶层单位名称]，下辖[旅级单位列表]。兵种构成以[主力兵种]为主（[数量]个单位），辅以[兵种1]（[数量]个）、[兵种2]（[数量]个）及其他保障兵种。编制完整性[评估结论]，各旅级单位下辖营级分队[满编情况]。

部署态势方面，已部署部队占总兵力的[比例]，预备力量充足度[评估]。[顶层单位名称]编制结构层次清晰、建制关系完整，具备[能力评估]。

#### 报告示例

我方在北部战区方向共投入24个作战单位，总兵力约42260人。编制结构包括师级1个、旅级8个、营级12个、连级3个。其中已部署20个单位、预备队4个单位。

最高建制单位为蓝方第1合成师，下辖第1合成旅、第2合成旅、装甲旅、炮兵旅、防空旅、工兵旅、通信旅、导弹旅等8个旅级单位。兵种构成以合成兵种为主（8个单位），辅以装甲（3个）、炮兵（3个）、防空（1个）及其他保障兵种。编制完整性良好，各旅级单位下辖营级分队齐装满员。

部署态势方面，已部署部队占总兵力的83%，预备力量占17%，预备队规模适中。蓝方第1合成师编制结构层次清晰、建制关系完整，具备遂行合成作战任务的组织基础。

## 质量检查清单

- [ ] query_friendly_orbat 返回的所有 units 均已记录，count 与 units 列表长度一致
- [ ] 每个 unit 的 unit_id、name、type、echelon、strength、parent_unit 字段均完整
- [ ] build_force_structure 的 orbat 参数包含了步骤 1 返回的全部 units
- [ ] 编制结构树中父子关系正确：子单位的 parent_unit 指向正确的上级 unit_id
- [ ] total_units 等于步骤 1 返回的 count
- [ ] 所有 unit_id 已汇总为完整列表，供 equipment-status 和 friendly-capability 使用
- [ ] 已区分 deployed 和 reserve 状态的部队数量
