---
name: 军事仿真分析技能集
description: 提供火力预测、目标探测、武器装备分析三大类军事决策支持能力
---

# 军事仿真分析技能集

本技能集为智能体提供军事作战分析的三大核心能力。

---

## 技能1：火力预测 (Firepower Forecast)

**能力描述**：分析平台的武器配置，计算对目标的伤害，推荐最优武器组合

**适用场景**：
- 防空作战：选择最有效的空对空导弹配置
- 反舰作战：评估反舰导弹对舰艇的打击效果
- 对地作战：计算需要多少武器摧毁固定目标

**工作流步骤**：

### 步骤1：获取平台信息
```
调用工具: fuzzy_search_objects + get_aircraft_by_id (或 get_ship_by_id)
目的：找到平台的可用挂载配置
返回字段：avalible_loadouts (包含所有配置及其携带的武器)
```

### 步骤2：获取目标信息
```
调用工具: fuzzy_search_objects + get_aircraft_by_id (或 get_ship_by_id)
目的：获取目标的防御参数
返回字段：
  - basic.DamagePoints: 初始伤害点数 (HP)
  - armor_rating 推断: 根据目标类型判断装甲等级
```

### 步骤3：兼容性验证
```
调用工具: check_weapon_target_compatibility
输入：weapon_info, target_vulnerability
目的：快速过滤不适用的武器
返回：is_compatible (bool)
```

### 步骤4：伤害计算 
```
调用工具: calculate_weapon_damage
输入参数：
  - weapon: WeaponInfo (包含伤害点数、弹头类型)
  - target: TargetVulnerability (HP、装甲等级)
  - distance_from_impact: 0 (直接命中)
  - is_direct_hit: True
  - has_external_guidance: True

返回关键字段：
  - total_damage: 总伤害
  - is_destroyed: 是否摧毁
  - damage_percent: 伤害百分比
```

### 步骤5：配置推荐
```
分析所有挂载的伤害计算结果：
  1. 找出能确保摧毁目标的配置
  2. 优先选择：高伤害 + 少武器消耗 + 可靠制导
  3. 给出首选和备选方案

推荐格式：
  首选：[挂载名称]
    理由：伤害充分性、可靠性、效率
  备选：[备选挂载]
```

### 完整示例
**问题**：F-15C 要拦截 Su-27，用什么导弹？多少发？

**求解**：
```
1. 搜索 F-15C → 获取空对空挂载列表
2. 搜索 Su-27 → 获取 HP (e.g., 8 DP)
3. 对每个 AAM 导弹计算伤害
4. 假设 AIM-120 单发伤害 5 DP
5. 需要发数 = ceil(8 / 5) = 2 发
6. 推荐：F-15C 配备 2×AIM-120 或 3×AIM-9
```

---

## 技能2：目标探测 (Target Detection)

**能力描述**：评估平台对目标的探测能力，在多个距离/方向上进行概率分析

**适用场景**：
- 防空网建设：评估防空雷达的有效覆盖范围
- 隐身对抗：分析隐身目标在不同距离上的被发现概率
- 传感器融合：对比单传感器和多传感器的探测改善

**工作流步骤**：

### 步骤1：获取平台传感器
```
调用工具: get_aircraft_by_id (或 get_ship_by_id)
目的：列出平台搭载的所有传感器
返回字段：sensors (列表，包含sensor_id、type等)
```

### 步骤2：获取传感器详细参数
```
调用工具: get_sensor_by_id
返回关键字段：
  - range_max: 最大探测距离 (nm)
  - minimum_signature_*: 探测阈值 (dB)
  - capabilities: 能探测的目标类型
```

### 步骤3：获取目标信号特征
```
调用工具: get_aircraft_by_id (或 get_ship_by_id)
返回字段：signatures (列表)
  - type_desc: 信号类型 (如 "Radar, A-D Band")
  - front/side/rear/top: 四方向 RCS (dB)
```

### 步骤4：距离和方位计算
```
调用工具: calculate_distance_and_bearing
输入：
  - sensor_location: LocationInfo (纬度、经度、高度)
  - target_location: LocationInfo
返回：
  - distance_nm: 距离 (海里)
  - bearing: 方位角 (0-360度)
  - elevation_angle: 仰角 (度)
```

### 步骤5：探测计算 ⭐ 核心
```
调用工具: can_detect_target
输入参数：
  - sensor: SensorInfo
  - target_type: TargetType (AIRCRAFT/SHIP等)
  - target_signature: SignatureInfo (RCS值)
  - distance_bearing: DistanceAndBearingResult

返回关键字段：
  - can_detect: bool (能否探测)
  - detection_probability: [0, 1] (概率)
  - snr_db: 信噪比 (dB) ⭐ 关键
  - rcs_db: RCS值 (dB)
  - reason: 失败原因
```

### 步骤6：多维度分析
```
在不同维度重复步骤4-5：
  A. 距离维度：40km → 120km → 220km
  B. 方向维度：前方(0°) → 侧方(90°) → 后方(180°)
  C. 高度维度：低空 → 中空 → 高空 (可选)

汇总成覆盖矩阵：
  距离\方向  |  前方   |  侧方   |  后方
  ───────────|─────────|─────────|────────
  40 km      | 100%    | 100%    | 100%
  120 km     | 95%     | 98%     | 92%
  220 km     | 45%     | 60%     | 35%
```

### 完整示例
**问题**：J-20 AESA 能探测到 F-16 吗？在多远距离？

**求解**：
```
1. 获取 J-20 的 AESA 雷达 (ID: 4157)
   - 最大范围: 200 nm
   - 最小阈值: -99 dB

2. 获取 F-16 的雷达信号特征 (Radar A-D Band)
   - 前方: 4.3 dB, 侧方: 6.6 dB

3. 在三个距离上计算：
   - 40 km (21.6 nm): SNR 76 dB → 100% 可探测
   - 120 km (64.8 nm): SNR 67 dB → 100% 可探测  
   - 220 km (118.8 nm): SNR 61 dB → 100% 可探测

结论：在200nm最大范围内，任何距离都能100%探测
```

---

## 技能3：武器装备分析 (Equipment Analysis)

**能力描述**：分析目标的信号特征，识别防御弱点，评估对抗威胁

**适用场景**：
- 隐身分析：找出隐身飞行器的薄弱频段
- 威胁评估：比较不同目标的可防御性
- 装备对标：对比本方和敌方装备的相对性能

**工作流步骤**：

### 步骤1：获取目标所有信号特征
```
调用工具: get_aircraft_by_id (或 get_ship_by_id / get_weapon_by_id)
返回字段：signatures (列表，包含多种信号类型)
```

### 步骤2：列出所有信号类型
```
调用工具: list_signature_types (可选)
目的：理解所有可用的信号类型 ID 和描述
```

### 步骤3：频段 RCS 对比
```
对每个 signature，计算：
  - 四方向 RCS: front, side, rear, top (单位: dB)
  - 最大 RCS: max(front, side, rear, top)
  - 平均 RCS: (front + side + rear + top) / 4
  - 最大-最小差: max - min

按频段分组：
  E/M Band (2-100 GHz): 高频短波，易隐身
  A-D Band (30-2000 MHz): 低频长波，难隐身
```

### 步骤4：频段间 RCS 差异
```
计算：delta_RCS = 高频RCS - 低频RCS (dB)

解读：
  delta > 10 dB: 隐身设计优化了高频，对低频防御差
  delta < 5 dB: 隐身设计不完善
  delta = 0: 无隐身设计
```

### 步骤5：方向弱点分析
```
对每个频段，找出最高 RCS 的方向：
  - 侧方: 通常最高 (正投影最大)
  - 后方: 对红外特别危险 (发热)
  - 前方: 对雷达最优 (机头锥形设计)
  - 顶部: 对光学传感器危险

标记为：⚠️ 极高威胁 (RCS > 0 dB)
```

### 步骤6：防空系统对标
```
调用工具: fuzzy_search_objects + get_sensor_by_id
搜索典型防空系统：S-400, Patriot, S-300, Kasta等

关键信息：
  - 搜索频段 (VHF/UHF vs 高频)
  - 最大探测范围
  - 与目标弱点频段的匹配程度

威胁评级：
  ⚠️⚠️⚠️ 极高威胁: 频段完全匹配 + 探测范围大
  ⚠️⚠️ 中等威胁: 频段部分匹配
  ⚠️ 较低威胁: 频段错开 + 隐身优化好
```

### 完整示例
**问题**：J-20 最容易被什么雷达发现？

**求解**：
```
1. 获取 J-20 的所有 signatures
   - E/M Band: 前-15.6 dB (最好隐身)
   - A-D Band: 侧-3.4 dB (很差隐身) ⚠️
   - 红外: 后11.01 dB (最差隐身) ⚠️

2. 频段对比
   - delta_RCS = -13.4 - (-3.4) = -10 dB
   - 说明隐身针对高频优化，对低频无防御

3. 对标防空系统
   - S-400 使用 VHF/UHF 搜索 → ⚠️⚠️⚠️ 极高威胁
   - 现代 AESA (X 波段) → ⚠️ 较低威胁

结论：J-20 最易被长波防空雷达 (如 Kasta) 发现
```
