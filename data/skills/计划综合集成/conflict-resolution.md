# 时空冲突消解

## 目的

时空冲突消解负责在冲突检测基础上，通过调整各计划的时间窗口和空间分界来消除已识别的全部冲突。本子技能采用Agent与Tool协作模式：Tool负责计算时间窗口和空间分界的最优调整方案，Agent负责在多个可行方案中综合权衡作战效能、时间紧迫性和指挥意图等因素进行最终决策。

作为计划综合集成的第二个子技能，冲突消解承接冲突检测（conflict-detection）的全部产出，输出的调整方案直接作为同步矩阵构建（sync-matrix）和态势图生成（situation-map）的输入。消解后的计划数据是构建一体化作战计划的基础——任何残留的未消解冲突都将导致后续同步矩阵的逻辑缺陷和执行中的安全隐患。

消解过程必须确保调整后的计划既消除冲突又不降低整体作战效能。每一处调整都需要平衡安全性与效能性：过度保守的调整可能丧失作战突然性，而过于激进的调整可能留下安全隐患。Agent的军事判断在此环节至关重要。

## 前置条件

- 冲突检测（conflict-detection）已完成，冲突分类清单可用
- 各计划的时间窗口弹性范围已评估
- 各计划的空间调整余地已明确
- 工具 `resolve_time_conflicts` 和 `resolve_space_conflicts` 可调用

## 输入

| 输入 | 来源 | 说明 |
|------|------|------|
| 冲突分类清单 | conflict-detection 产出 | 含冲突编号、类型、严重程度及涉及计划段落 |
| 各计划时间窗口弹性范围 | 各专项计划 | 可提前/延后的最大幅度 |
| 各计划空间调整余地 | 各专项计划 | 可偏移的最大距离或替代区域 |
| 作战效能约束条件 | 作战方案框架 | 各计划时间调整对整体效能的影响评估 |

## 工作流步骤

### 步骤 1: 时间维度冲突消解

针对所有包含时间重叠的冲突，调用工具计算最优时间调整方案：

调用 `resolve_time_conflicts(time_conflicts, flexibility_ranges, efficiency_constraints)` 执行计算。

工具调用参数说明：
- `time_conflicts`: 时间冲突列表，含各冲突对的时间窗口
- `flexibility_ranges`: 各计划可调整的时间弹性范围
- `efficiency_constraints`: 调整对作战效能的影响约束

工具返回各冲突对的时间窗口最优调整方案，在满足各计划时间弹性约束的前提下最小化调整幅度。

常见的时间调整策略：
| 策略 | 适用场景 | 示例 |
|------|----------|------|
| 提前结束 | 火力射击可缩短 | 炮兵延伸射击提前3分钟结束 |
| 延后开始 | 行动可推迟 | 助攻群佯攻推迟10分钟发起 |
| 时序重排 | 非固定顺序的行动 | 火箭炮齐射前移至H-5min |
| 分时保障 | 资源争用类冲突 | 空中支援按优先级分时段保障 |

### 步骤 2: 空间维度冲突消解

针对所有包含空间交叉的冲突，调用工具计算空间分界调整方案：

调用 `resolve_space_conflicts(space_conflicts, spatial_margins, safety_standards)` 执行计算。

工具调用参数说明：
- `space_conflicts`: 空间冲突列表，含各冲突对的空间区域
- `spatial_margins`: 各计划的空间调整余地
- `safety_standards`: 安全距离和安全间隔标准

常见的空间调整策略：
| 策略 | 适用场景 | 示例 |
|------|----------|------|
| 高度层分离 | 空域冲突 | 航线高度调整为3500-4500m |
| 频率更换 | 电磁冲突 | 指挥网频率更换为备用频率 |
| 区域收缩 | 覆盖区重叠 | 缩小火力覆盖区或调整射向 |
| 路线偏移 | 机动路线交叉 | 调整机动路线绕过冲突区域 |

### 步骤 3: Agent综合审查与最终决策

Agent 综合审查 Tool 返回的时间和空间调整方案：

- 权衡每项调整对相关参战力量作战效能的影响
- 评估调整是否引入了新的安全隐患
- 确认调整方案不违反指挥员的刚性约束
- 确定最终协调措施并形成协调指令

对消解后的计划进行再次冲突检测验证（可再次调用 `detect_spacetime_conflicts`），确认所有冲突已完全消除且无新增冲突。

## 产出规范

### 数据产出

#### 数据格式
```json
{
  "time_resolutions": [
    {
      "conflict_id": "string, 对应冲突编号",
      "adjustment_type": "string, 调整策略(提前结束/延后开始/时序重排/分时保障)",
      "target_plan": "string, 被调整的计划标识",
      "original_window": "string, 原时间窗口",
      "adjusted_window": "string, 调整后时间窗口",
      "adjustment_magnitude": "string, 调整幅度",
      "rationale": "string, 调整理由"
    }
  ],
  "space_resolutions": [
    {
      "conflict_id": "string",
      "adjustment_type": "string, 调整策略",
      "original_parameter": "string, 原参数",
      "adjusted_parameter": "string, 调整后参数",
      "safety_margin": "string, 安全裕度"
    }
  ],
  "coordination_directives": [
    {
      "directive_id": "string",
      "target_unit": "string, 执行单位",
      "directive_content": "string, 协调指令内容"
    }
  ],
  "verification": {
    "re_detection_result": "string, 再检测结果",
    "residual_conflicts": "integer, 残留冲突数",
    "coverage": "string, 检测覆盖范围"
  }
}
```

#### 数据示例
```json
{
  "time_resolutions": [
    {
      "conflict_id": "CF-001",
      "adjustment_type": "提前结束",
      "target_plan": "炮兵302团延伸射击",
      "original_window": "H至H+5min",
      "adjusted_window": "H至H+2min",
      "adjustment_magnitude": "提前3分钟结束",
      "rationale": "确保第195旅主攻群H+2min通过时炮火已完全转移"
    },
    {
      "conflict_id": "CF-002",
      "adjustment_type": "时序重排",
      "target_plan": "火箭炮营齐射",
      "original_window": "H时齐射",
      "adjusted_window": "H-5min完成齐射",
      "adjustment_magnitude": "前移5分钟",
      "rationale": "主攻群发起突击时火箭弹已全部落地"
    },
    {
      "conflict_id": "CF-003",
      "adjustment_type": "延后开始",
      "target_plan": "第201旅助攻群佯攻",
      "original_window": "H+15min发起",
      "adjusted_window": "H+25min发起",
      "adjustment_magnitude": "推迟10分钟",
      "rationale": "待炮兵302团转移射击完成后再进入该区域"
    }
  ],
  "space_resolutions": [
    {
      "conflict_id": "CF-005",
      "adjustment_type": "高度层分离",
      "original_parameter": "空军航线2500-3500m / 防空射击上限3500m",
      "adjusted_parameter": "空军航线3500-4500m / 防空射击上限3000m",
      "safety_margin": "500m安全间隔"
    }
  ],
  "coordination_directives": [
    {
      "directive_id": "CD-001",
      "target_unit": "炮兵302团",
      "directive_content": "延伸射击于H+2min前完成，确保主攻群安全通过"
    },
    {
      "directive_id": "CD-004",
      "target_unit": "通信部门",
      "directive_content": "指挥网36.250MHz频率更换为61.375MHz备用频率"
    }
  ],
  "verification": {
    "re_detection_result": "全部5处冲突已完全消除，无新增冲突",
    "residual_conflicts": 0,
    "coverage": "全部12对分计划交叉组合"
  }
}
```

### 报告产出

#### 格式模板

时间冲突消解：[数量]处时间冲突已全部消解。[冲突A]调整方案为[调整描述]，调整幅度[幅度]。

空间冲突消解：[数量]处空间冲突已全部消解。[冲突B]调整方案为[调整描述]。

消解验证：经再次冲突检测，确认全部[原冲突总数]处冲突已完全消除，无新增冲突。

#### 报告示例

时间冲突消解：3处时间冲突已全部消解。CF-001调整方案为炮兵302团延伸射击提前3分钟结束（由H+5min改为H+2min），确保第195旅主攻群通过时炮火已完全转移；CF-002调整方案为火箭炮齐射时间前移至H-5min完成，主攻群发起突击时火箭弹已落地；CF-003调整方案为第201旅助攻群佯攻发起时间推迟10分钟（由H+15min改为H+25min），待炮兵转移射击完成后再进入该区域。

空间冲突消解：1处空间冲突已消解。CF-005调整方案为空军近距支援航线高度层由2500-3500m调整为3500-4500m，防空群HQ-17射击上限调整为3000m，建立500m安全间隔。

电磁冲突消解：1处电磁冲突已消解。CF-004调整方案为指挥网36.250MHz频率更换为61.375MHz备用频率，电子战干扰频段保持36-54MHz不变。

消解验证：经再次冲突检测，确认全部5处冲突已完全消除，无新增冲突。验证检测覆盖全部12对分计划交叉组合。

## 质量检查清单

- [ ] 所有检出冲突均已制定消解方案
- [ ] 致命级冲突的消解方案已最优先处理
- [ ] 时间调整幅度在各计划弹性范围之内
- [ ] 空间调整满足最低安全距离/安全间隔标准
- [ ] 每项调整方案均有明确的理由说明
- [ ] Agent已审查调整方案对作战效能的影响
- [ ] 调整未引入新的安全隐患
- [ ] 已对消解后的计划进行再次冲突检测验证
- [ ] 验证结果确认所有冲突已消除且无新增冲突
- [ ] 协调指令已明确到具体执行单位和执行内容
- [ ] 消解方案未违反指挥员的刚性约束
