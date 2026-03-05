---
name: 电磁频谱环境分析
description: 对作战区域内的电磁环境进行全面分析，包括频谱占用状况、干扰源分布及影响范围。为通信组网规划、电子战行动和信息作战方案提供电磁环境底数，评估电磁威胁等级，确保我方电磁频谱使用的有效性和安全性。
summary: 电磁环境态势分析与干扰源检测(analyze_electromagnetic_env/detect_interference_sources)
---

# 电磁频谱环境分析

## 目的
对作战区域内的电磁环境进行全面分析，包括频谱占用状况、干扰源分布及影响范围。为通信组网规划、电子战行动和信息作战方案提供电磁环境底数，评估电磁威胁等级，确保我方电磁频谱使用的有效性和安全性。

## 前置条件
- 已明确作战区域地理范围
- 已掌握我方通信和电子装备的工作频段
- 上级已下达电子战任务需求或通信保障要求

## 输入
| 输入 | 来源 | 说明 |
|------|------|------|
| area | 上级任务指令 | 作战区域名称，如"北部战区" |
| 我方频率计划 | 通信部门 | 我方通信/雷达装备使用的频段清单 |
| 关注频段 | 任务需求 | 需重点分析的频率范围 |

## 工作流步骤

### 步骤 1: 分析电磁环境态势
**工具**: `analyze_electromagnetic_env`
**参数**: area — 作战区域名称
**调用示例**:
```
analyze_electromagnetic_env(area="北部战区")
```
**预期返回**:
```json
{
  "area": "北部战区",
  "electromagnetic_environment": [
    {"frequency_band": "HF (3-30MHz)", "occupancy_rate": 0.65, "signal_density": "高", "primary_users": ["军用短波通信", "民用广播"], "complexity_rating": "中等"},
    {"frequency_band": "VHF (30-300MHz)", "occupancy_rate": 0.78, "signal_density": "极高", "primary_users": ["战术通信", "航空通信", "电视广播"], "complexity_rating": "复杂"},
    {"frequency_band": "UHF (300MHz-3GHz)", "occupancy_rate": 0.52, "signal_density": "中", "primary_users": ["雷达", "卫星通信", "移动通信"], "complexity_rating": "中等"}
  ],
  "count": 3
}
```

### 步骤 2: 检测干扰源分布
**工具**: `detect_interference_sources`
**参数**: area — 同步骤 1
**调用示例**:
```
detect_interference_sources(area="北部战区")
```
**预期返回**:
```json
{
  "area": "北部战区",
  "interference_sources": [
    {"source_id": "IS-001", "source_type": "敌方电子战系统", "position": {"lat": 41.3, "lon": 123.8}, "power_dbm": 55, "affected_bands": ["VHF", "UHF"], "effective_range_km": 30, "interference_type": "压制式干扰", "threat_level": "高"},
    {"source_id": "IS-002", "source_type": "民用通信基站", "position": {"lat": 41.1, "lon": 123.6}, "power_dbm": 40, "affected_bands": ["UHF"], "effective_range_km": 5, "interference_type": "无意干扰", "threat_level": "低"}
  ],
  "count": 2
}
```

### 步骤 3: Agent 频率管理与威胁评估
**执行方式**: Agent 推理

Agent 综合电磁环境态势和干扰源数据，进行以下分析：

**电磁威胁等级分类**:
| 等级 | 判定条件 | 影响描述 |
|------|----------|----------|
| 严重（Severe） | 敌方电子战系统覆盖我主要通信频段，占用率 > 80% | 通信可能完全中断，需启用备用频段或跳频 |
| 高（High） | 存在定向干扰，占用率 60%-80% | 通信质量严重下降，需增加抗干扰措施 |
| 中等（Moderate） | 民用信号密集，占用率 40%-60% | 部分频段可用，需频率协调 |
| 低（Low） | 干扰源少，占用率 < 40% | 频谱资源充足，正常使用 |

**频段分析要点**:
| 频段 | 军事用途 | 分析重点 |
|------|----------|----------|
| HF (3-30MHz) | 远距离短波通信 | 电离层传播条件、远距离干扰 |
| VHF (30-300MHz) | 战术通信、航空指挥 | 干扰源密度、多径效应 |
| UHF (300MHz-3GHz) | 雷达、卫星通信 | 频谱占用、敌方侦察威胁 |
| SHF (3-30GHz) | 微波通信、火控雷达 | 大气衰减、精确定向干扰 |
| EHF (30-300GHz) | 毫米波通信 | 雨衰影响、抗截获性能 |

## 产出规范

### 数据产出

#### 数据格式
```json
{
  "em_assessment": {
    "area": "北部战区",
    "overall_threat_level": "高",
    "frequency_analysis": [
      {
        "band": "VHF",
        "occupancy_rate": 0.78,
        "threat_level": "高",
        "usable": false,
        "recommendation": "避免使用固定频率，启用跳频通信"
      },
      {
        "band": "UHF",
        "occupancy_rate": 0.52,
        "threat_level": "中等",
        "usable": true,
        "recommendation": "可用于雷达和卫星通信，注意避开干扰频点"
      }
    ],
    "interference_threats": [
      {
        "source_id": "IS-001",
        "threat_level": "高",
        "impact": "覆盖 VHF/UHF 频段，影响战术通信",
        "countermeasure": "启用跳频或转入 HF 备用信道"
      }
    ],
    "recommendations": "建议战术通信采用跳频模式，重要指挥链路使用卫星通信备份"
  }
}
```

#### 数据示例
```json
{
  "em_assessment": {
    "area": "北部战区",
    "overall_threat_level": "高",
    "frequency_analysis": [
      {"band": "HF", "occupancy_rate": 0.65, "threat_level": "中等", "usable": true, "recommendation": "可作为备用通信频段，注意远距离干扰"},
      {"band": "VHF", "occupancy_rate": 0.78, "threat_level": "高", "usable": false, "recommendation": "避免使用固定频率，启用跳频通信"},
      {"band": "UHF", "occupancy_rate": 0.52, "threat_level": "中等", "usable": true, "recommendation": "可用于雷达和卫星通信，注意避开IS-002干扰频点"}
    ],
    "interference_threats": [
      {"source_id": "IS-001", "threat_level": "高", "type": "敌方电子战系统", "position": "41.3°N/123.8°E", "range_km": 30, "affected_bands": ["VHF", "UHF"], "countermeasure": "启用跳频或转入HF备用信道，列为优先打击目标"},
      {"source_id": "IS-002", "threat_level": "低", "type": "民用通信基站", "position": "41.1°N/123.6°E", "range_km": 5, "affected_bands": ["UHF"], "countermeasure": "频率协调避开"}
    ],
    "recommendations": "建议战术通信采用跳频模式，重要指挥链路使用卫星通信备份，优先打击IS-001电子战系统"
  }
}
```

### 报告产出

#### 格式模板

作战区域电磁环境复杂度总体评级为[等级]。[频段1]频段占用率[百分比]，信号密度[密度]，主要用户为[用户类型]，威胁等级[等级]；[频段2]频段占用率[百分比]，[描述]；[频段3]频段占用率[百分比]，[描述]。

检测到[数量]个电磁干扰源。[干扰源1]（[编号]）为[类型]，位于[位置]，发射功率[功率]dBm，有效干扰范围[距离]公里，影响[频段]频段，采用[干扰方式]，威胁等级[等级]。[干扰源2]为[类型]，[描述]。

频率管理建议：[频段1][建议]；[频段2][建议]。重要指挥链路建议[备份方案]。对高威胁干扰源建议[处置建议]。

#### 报告示例

作战区域电磁环境复杂度总体评级为"高"。VHF频段（30-300MHz）占用率最高达78%，信号密度极高，主要用户为战术通信和航空通信，威胁等级高；HF频段（3-30MHz）占用率65%，信号密度高，主要用户为军用短波通信和民用广播，威胁等级中等；UHF频段（300MHz-3GHz）占用率52%，信号密度中等，主要用户为雷达和卫星通信，威胁等级中等。

检测到2个电磁干扰源。敌方电子战系统（IS-001）为压制式干扰源，位于41.3°N/123.8°E，发射功率55dBm，有效干扰范围30公里，影响VHF和UHF频段，威胁等级高，对我方战术电台通信和部分雷达系统构成严重威胁。民用通信基站（IS-002）位于41.1°N/123.6°E，发射功率40dBm，有效干扰范围5公里，仅影响UHF频段局部频点，威胁等级低，属无意干扰。

频率管理建议：VHF频段避免使用固定频率，战术通信全面启用跳频模式；HF频段可作为备用通信手段，用于远距离指挥通信；UHF频段可用于雷达和卫星通信，注意避开IS-002干扰频点。重要指挥链路建议使用卫星通信作为备份。对IS-001敌方电子战系统建议列为优先打击目标，在摧毁前采用跳频和HF备用信道应对。

## 质量检查清单
- [ ] 已获取完整电磁环境态势数据（所有主要频段）
- [ ] 已检测并定位所有干扰源
- [ ] 电磁威胁等级判定有占用率数据支撑
- [ ] 每个频段均有可用性评估和使用建议
- [ ] 已区分敌方有意干扰和民用无意干扰
- [ ] 已提出具体的抗干扰和频率管理措施
- [ ] 干扰源影响范围与我方通信节点的空间关系已分析
