---
name: 敌我力量对比
description: 将我方参战力量与当面敌军力量进行多维度定量对比，计算人员、装甲、炮兵、防空和航空等维度的兵力比，综合评估我方在各维度的优劣势态势，依据经典军事原则（如进攻3:1原则）研判力量对比对作战行动样式选择的影响，为指挥决策提供量化的力量对比依据。
summary: 多维度计算敌我力量对比并研判作战样式(calculate_force_ratio)
---

# 敌我力量对比分析

## 目的

将我方参战力量与当面敌军力量进行多维度定量对比，计算人员、装甲、炮兵、防空和航空等维度的兵力比，综合评估我方在各维度的优劣势态势，依据经典军事原则（如进攻3:1原则）研判力量对比对作战行动样式选择的影响，为指挥决策提供量化的力量对比依据。

## 前置条件

- friendly-orbat、equipment-status、friendly-capability 子技能已完成，提供我方力量数据
- 敌情分析 技能（独立技能）已完成，提供敌方力量数据
- 本子技能需要整合我方和敌方两条分析线的数据

## 输入

| 输入 | 来源 | 说明 |
|------|------|------|
| friendly | 我情分析各子技能汇总 | 我方力量数据 JSON，含 personnel/armor/artillery/air_defense/aviation 维度 |
| enemy | 敌情分析 技能产出 | 敌方力量数据 JSON，同上维度结构 |

## 工作流步骤

### 步骤 1: 计算多维度力量对比

**工具**: `calculate_force_ratio`
**参数**:
- `friendly`: 我方力量数据 JSON 字符串，键为维度名，值为数值
- `enemy`: 敌方力量数据 JSON 字符串，键为维度名，值为数值

**维度定义**:
| 维度 | 字段名 | 我方数据来源 | 说明 |
|------|--------|-------------|------|
| 人员 | personnel | friendly-orbat 的 total_strength | 总兵力人数 |
| 装甲 | armor | equipment-status 的 tank+ifv operational 数量 | 可用装甲车辆数 |
| 炮兵 | artillery | equipment-status 的火炮类 operational 数量 | 可用火炮/火箭炮数 |
| 防空 | air_defense | equipment-status 的防空类 operational 数量 | 可用防空系统数 |
| 航空 | aviation | equipment-status 的直升机类 operational 数量 | 可用航空器数 |

**调用示例**:
```python
calculate_force_ratio(
    friendly='{"personnel": 42260, "armor": 160, "artillery": 56, "air_defense": 33, "aviation": 36}',
    enemy='{"personnel": 28500, "armor": 109, "artillery": 40, "air_defense": 15, "aviation": 26}'
)
```

**预期返回**:
```json
{
  "overall_ratio": 1.52,
  "overall_assessment": "moderate_advantage",
  "dimensions": [
    {
      "dimension": "personnel",
      "friendly_value": 42260.0,
      "enemy_value": 28500.0,
      "ratio": 1.48,
      "assessment": "parity"
    },
    {
      "dimension": "armor",
      "friendly_value": 160.0,
      "enemy_value": 109.0,
      "ratio": 1.47,
      "assessment": "parity"
    },
    {
      "dimension": "artillery",
      "friendly_value": 56.0,
      "enemy_value": 40.0,
      "ratio": 1.40,
      "assessment": "parity"
    },
    {
      "dimension": "air_defense",
      "friendly_value": 33.0,
      "enemy_value": 15.0,
      "ratio": 2.20,
      "assessment": "significant_advantage"
    },
    {
      "dimension": "aviation",
      "friendly_value": 36.0,
      "enemy_value": 26.0,
      "ratio": 1.38,
      "assessment": "parity"
    }
  ],
  "recommendation": "可在局部形成优势后发起进攻"
}
```

**评估等级含义**:
| 兵力比 | 评估等级 | 含义 |
|--------|---------|------|
| >= 3.0 | decisive_advantage | 绝对优势，可发起全面进攻 |
| >= 2.0 | significant_advantage | 显著优势，可发起局部进攻 |
| >= 1.5 | moderate_advantage | 适度优势，可在有利条件下进攻 |
| >= 1.0 | parity | 势均力敌，宜采取防御 |
| >= 0.67 | moderate_disadvantage | 适度劣势，需转入防御 |
| >= 0.5 | significant_disadvantage | 显著劣势，需请求增援 |
| < 0.5 | decisive_disadvantage | 绝对劣势，需撤退或避战 |

**作战建议对照**:
| 整体兵力比 | 作战建议 |
|-----------|---------|
| >= 2.0 | 可发起进攻作战 |
| >= 1.5 | 可在局部形成优势后发起进攻 |
| >= 1.0 | 建议采取防御或迟滞作战 |
| < 1.0 | 建议转入防御并请求增援 |

### 步骤 2: Agent 优劣势研判与作战样式建议

**执行方式**: Agent 推理

Agent 基于步骤 1 返回的力量对比数据完成以下分析：

1. **各维度优劣势判定**:
   - 逐维度分析 ratio 和 assessment，识别我方优势维度和劣势维度
   - 优势维度（ratio >= 1.5）: 可在该维度形成火力/兵力集中
   - 劣势维度（ratio < 1.0）: 需采取规避或补强措施

2. **经典兵力比原则对照**:
   - 进攻作战一般要求 3:1 兵力优势（正面进攻）
   - 迂回/穿插可在 2:1 条件下发起
   - 防御作战在 1:1 条件下可实施
   - 城市攻坚要求 5:1 以上

3. **局部优势构建分析**:
   - 评估在整体兵力比不足时，通过集中兵力在局部形成优势的可能性
   - 分析哪些维度可通过调配兵力实现局部 3:1 优势
   - 评估需从其他方向抽调的兵力规模

4. **作战样式综合建议**:
   - 基于 recommendation 和各维度分析，建议适合的作战样式
   - 考虑优势维度的利用方式和劣势维度的规避方式

## 产出规范

### 数据产出

#### 数据格式
```json
{
  "force_ratio_summary": {
    "overall_ratio": 1.52,
    "overall_assessment": "moderate_advantage",
    "recommendation": "可在局部形成优势后发起进攻"
  },
  "dimension_analysis": [
    {"dimension": "personnel", "ratio": 1.48, "assessment": "parity", "implication": "兵力基本持平，难以全线压制"},
    {"dimension": "armor", "ratio": 1.47, "assessment": "parity", "implication": "装甲力量持平，需集中使用"},
    {"dimension": "artillery", "ratio": 1.40, "assessment": "parity", "implication": "炮兵火力基本均衡"},
    {"dimension": "air_defense", "ratio": 2.20, "assessment": "significant_advantage", "implication": "防空优势显著，可有效对抗敌空中威胁"},
    {"dimension": "aviation", "ratio": 1.38, "assessment": "parity", "implication": "陆航力量接近，需精确运用"}
  ],
  "advantages": ["防空维度享有2.2:1显著优势"],
  "disadvantages": ["人员、装甲、炮兵维度均处于parity，无法形成全面进攻所需3:1优势"],
  "operational_recommendation": "建议采取局部集中兵力的进攻策略，利用防空优势削弱敌空中力量后，在主攻方向集中装甲力量形成局部2:1以上优势"
}
```

### 报告产出

#### 格式模板

与当面敌军力量对比，总体兵力比为[比值]:1（[评估等级中文]）。分维度看，人员比[比值]:1（[评估]）、装甲比[比值]:1（[评估]）、炮兵比[比值]:1（[评估]）、防空比[比值]:1（[评估]）、航空比[比值]:1（[评估]）。

我方优势维度为[维度]，兵力比达到[比值]:1，具备[优势能力描述]。我方相对均势维度为[维度列表]，兵力比在[范围]区间，[态势描述]。[如有劣势维度则描述]。

按经典兵力对比原则，当前整体力量对比[是否满足]正面进攻所需3:1优势，[是否满足]迂回穿插所需2:1优势。建议[作战样式建议]，在主攻方向通过集中兵力形成局部[目标比值]以上优势，同时充分发挥[优势维度]的[比值]:1优势以[预期效果]。

#### 报告示例

与当面敌军力量对比，总体兵力比为1.52:1（适度优势）。分维度看，人员比1.48:1（基本均势）、装甲比1.47:1（基本均势）、炮兵比1.40:1（基本均势）、防空比2.20:1（显著优势）、航空比1.38:1（基本均势）。

我方优势维度为防空，兵力比达到2.20:1，具备有效对抗敌空中威胁、夺取局部制空权的能力。我方相对均势维度为人员、装甲、炮兵和航空，兵力比在1.38-1.48区间，双方力量基本持平，难以在全线形成压制。当前无明显劣势维度。

按经典兵力对比原则，当前整体力量对比不满足正面进攻所需3:1优势，也不满足迂回穿插所需2:1优势。建议采取局部集中兵力的进攻策略，在主攻方向通过集中装甲和炮兵力量形成局部2:1以上优势，同时充分发挥防空维度的2.2:1优势以削弱敌空中支援能力、为地面突击创造有利条件。

## 质量检查清单

- [ ] friendly 数据中 personnel/armor/artillery/air_defense/aviation 五个维度值均来自我情分析实际数据
- [ ] enemy 数据中五个维度值均来自 敌情分析 技能的实际产出
- [ ] 各维度 ratio 计算正确：friendly_value / enemy_value
- [ ] overall_ratio 为各维度加总后的综合比值
- [ ] assessment 等级与 ratio 数值区间对应正确
- [ ] recommendation 与 overall_ratio 对应的作战建议一致
- [ ] 优劣势分析覆盖全部五个维度
- [ ] 作战样式建议与力量对比实际情况匹配，未脱离数据空谈
