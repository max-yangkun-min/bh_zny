# 频率分配与跳频方案

## 目的

频率分配与跳频方案制定是保障战场通信抗干扰能力和电磁兼容性的关键技术措施。本子技能在通信网络设计完成后，依据各网络的频率需求、可用频谱资源及战场电磁环境评估，科学分配通信频率，并基于已分配频率生成跳频方案以提升通信的抗截获和抗干扰性能。

在通信频率规划流程中，本子技能承接通信网络组织设计（comm-network）的网络拓扑和链路信息，通过 `allocate_frequencies` 和 `generate_hopping_plan` 两个工具完成频率分配计算和跳频方案生成。上游的网络拓扑提供了需要分配频率的链路清单和带宽需求，下游的通信备份与降级预案（comm-backup）将在本子技能确定的频率方案基础上设计备用频率切换策略和降级通信方案。

频率分配的质量直接关系到通信系统的电磁兼容性和抗干扰能力。频率间隔不足可能导致同频干扰，互调产物未消除可能引起接收端失灵，跳频方案的参数设计（跳频速率、驻留时间、频点容量）决定了通信系统对抗敌方电子战威胁的能力。科学的频率分配和跳频方案是保障战场通信畅通的技术基石。

## 前置条件

- 通信网络组织设计（comm-network）已完成，网络拓扑和链路信息可用
- 可用频谱资源已明确（频段范围、禁用频率清单）
- 战场电磁环境评估已完成（敌方电子战威胁、背景噪声）
- 频率分配约束条件已确认（最小频率间隔、互调抑制要求）

## 输入

| 输入 | 来源 | 说明 |
|------|------|------|
| 通信网络拓扑设计 | comm-network 产出 | 各网络节点及通信链路信息 |
| 可用频谱资源 | 频谱管理部门 | 频段范围、禁用频率清单 |
| 战场电磁环境评估 | 电子战情报 | 敌方电子战威胁、背景电磁噪声 |
| 频率分配约束条件 | 技术规范 | 最小频率间隔、互调抑制要求 |

## 工作流步骤

### 步骤 1: 执行频率分配计算

根据各通信网络的链路数量和带宽需求，调用 `allocate_frequencies` 进行频率分配。

- 工具调用：`allocate_frequencies(network_topology, spectrum_resources, constraints)`
- 分配原则：
  - 各链路频率间隔满足电磁兼容要求（最小间隔通常为信道带宽的5倍以上）
  - 同一网络内不同链路频率间隔最大化
  - 不同网络间的频率区域分离（如指挥网和协同网使用不同频段）
  - 预留应急备用频率（通常为工作频率数的30%）
- 分配结果包含各网络各链路的工作频率和备用频率

| 频段 | 用途 | 频率范围 |
|------|------|----------|
| VHF | 超短波通信（语音+数据） | 30-88 MHz |
| UHF | 数据链通信 | 225-400 MHz |
| HF | 短波远程备份 | 2-30 MHz |

### 步骤 2: 生成跳频方案

基于已分配的频率集合和敌方电子战威胁评估，调用 `generate_hopping_plan` 生成跳频方案。

- 工具调用：`generate_hopping_plan(allocated_frequencies, ew_threat_assessment)`
- 跳频方案包含：
  - **跳频频率集**：从可用频谱中选取的跳频频点集合（通常64-128个频点）
  - **跳频速率**：每秒跳频次数（按威胁等级分档：一级200跳/秒、二级100跳/秒、三级50跳/秒）
  - **驻留时间**：每个频点的停留时间（与跳频速率互为倒数）
  - **时间同步方案**：北斗授时+本振校正，确保跳频序列同步
  - **密钥管理规则**：密钥更换周期、分发方式

### 步骤 3: 电磁兼容性校验

对分配结果进行电磁兼容性校验，确认无有害干扰：

- **同频干扰检查**：验证最小频率间隔满足要求
- **互调产物检查**：计算三阶互调产物，确认抑制度满足标准（通常>=70dB）
- **邻频泄漏检查**：验证邻频抑制满足要求（通常>=60dB）
- 校验不通过时需重新调整频率分配

## 产出规范

### 数据产出

#### 数据格式
```json
{
  "frequency_allocation": {
    "networks": [
      {
        "network_id": "string - 网络标识",
        "network_name": "string - 网络名称",
        "links": [
          {
            "link_id": "string - 链路标识",
            "working_frequency_mhz": "number - 工作频率(MHz)",
            "backup_frequency_mhz": "number - 备用频率(MHz)",
            "bandwidth_khz": "number - 信道带宽(kHz)",
            "band": "string - 频段(VHF/UHF/HF)"
          }
        ]
      }
    ],
    "reserved_frequencies": ["number - 应急备用频率列表(MHz)"]
  },
  "hopping_plan": {
    "frequency_set_size": "number - 跳频频点总数",
    "vhf_points": "number - VHF频段频点数",
    "uhf_points": "number - UHF频段频点数",
    "hopping_rates": {
      "level_1": {"rate_hps": 200, "dwell_time_ms": 5, "description": "对抗强电磁压制"},
      "level_2": {"rate_hps": 100, "dwell_time_ms": 10, "description": "对抗中等干扰"},
      "level_3": {"rate_hps": 50, "dwell_time_ms": 20, "description": "低威胁环境"}
    },
    "default_level": "string - 当前默认抗干扰等级",
    "sync_method": "string - 时间同步方式",
    "sync_precision_us": "number - 同步精度(微秒)",
    "key_rotation_period": "string - 密钥更换周期",
    "key_distribution": "string - 密钥分发方式"
  },
  "emc_validation": {
    "min_frequency_spacing_mhz": "number - 最小频率间隔(MHz)",
    "intermod_suppression_db": "number - 三阶互调抑制(dB)",
    "adjacent_channel_rejection_db": "number - 邻频抑制(dB)",
    "overall_result": "string - 整体校验结果(pass/fail)"
  }
}
```

#### 数据示例
```json
{
  "frequency_allocation": {
    "networks": [
      {
        "network_id": "NET-CMD-01",
        "network_name": "指挥网",
        "links": [
          {"link_id": "LK-CMD-01", "working_frequency_mhz": 36.250, "backup_frequency_mhz": 39.875, "bandwidth_khz": 25, "band": "VHF"},
          {"link_id": "LK-CMD-02", "working_frequency_mhz": 42.750, "backup_frequency_mhz": 39.875, "bandwidth_khz": 25, "band": "VHF"},
          {"link_id": "LK-CMD-03", "working_frequency_mhz": 48.500, "backup_frequency_mhz": 57.250, "bandwidth_khz": 25, "band": "VHF"}
        ]
      },
      {
        "network_id": "NET-COO-01",
        "network_name": "协同网",
        "links": [
          {"link_id": "LK-COO-01", "working_frequency_mhz": 68.500, "backup_frequency_mhz": 84.625, "bandwidth_khz": 25, "band": "VHF"},
          {"link_id": "LK-COO-02", "working_frequency_mhz": 72.125, "backup_frequency_mhz": 84.625, "bandwidth_khz": 25, "band": "VHF"}
        ]
      }
    ],
    "reserved_frequencies": [39.875, 57.250, 84.625, 265.375, 334.500, 385.250]
  },
  "hopping_plan": {
    "frequency_set_size": 96,
    "vhf_points": 64,
    "uhf_points": 32,
    "hopping_rates": {
      "level_1": {"rate_hps": 200, "dwell_time_ms": 5, "description": "对抗强电磁压制"},
      "level_2": {"rate_hps": 100, "dwell_time_ms": 10, "description": "对抗中等干扰"},
      "level_3": {"rate_hps": 50, "dwell_time_ms": 20, "description": "低威胁环境"}
    },
    "default_level": "level_2",
    "sync_method": "北斗授时+本振校正",
    "sync_precision_us": 0.5,
    "key_rotation_period": "24小时",
    "key_distribution": "战前预装+北斗密钥分发系统在线更新"
  },
  "emc_validation": {
    "min_frequency_spacing_mhz": 6.25,
    "intermod_suppression_db": 70,
    "adjacent_channel_rejection_db": 60,
    "overall_result": "pass"
  }
}
```

### 报告产出

#### 格式模板

## 二、频率分配方案

频率分配覆盖[频段描述]频段，共分配[频率数量]个工作频率、[备用数量]个备用频率。各网络频率分配：[各网络频率详情]。频率间隔最小[间隔]kHz，满足电磁兼容要求。

## 三、跳频抗干扰方案

跳频方案覆盖[网络数量]个网络的[链路数量]条关键链路。跳频频率集容量[频点数]个频点，跳频速率[速率]跳/秒，驻留时间[时间]ms。[同步方案和密钥管理详情]。电磁兼容性校验结果：[校验结果]。

#### 报告示例

## 二、频率分配方案

频率分配覆盖VHF 30-88MHz和UHF 225-400MHz两个频段，共分配18个工作频率、6个备用频率。各网络频率分配：指挥网工作频率36.250/42.750/48.500/54.125/61.375MHz共5个频点，信道带宽25kHz；协同网工作频率68.500/72.125/76.375/80.750MHz共4个频点，信道带宽25kHz；保障网工作频率33.125/37.625/44.250MHz共3个频点，信道带宽12.5kHz。UHF频段分配数据链工作频率6个频点。备用频率组：VHF备用3个、UHF备用3个。频率间隔最小6.25MHz，满足电磁兼容要求。

## 三、跳频抗干扰方案

跳频方案覆盖3个网络的12条关键链路。跳频频率集容量96个频点（VHF 64个+UHF 32个），跳频速率200跳/秒（一级），驻留时间5ms。时间同步采用北斗授时+本振校正，同步精度+-0.5微秒。密钥更换周期24小时，密钥分发方式为战前预装+北斗密钥分发系统在线更新。当前默认采用二级抗干扰参数，主攻方向通信链路升级至一级。电磁兼容性校验结果：同频干扰检查通过（最小间隔6.25MHz>5MHz要求）、互调产物检查通过（三阶互调抑制>=70dB）、邻频泄漏检查通过（邻频抑制>=60dB），整体评价合格。

## 质量检查清单
- [ ] 所有通信链路均已分配工作频率
- [ ] 应急备用频率已预留（工作频率数的30%以上）
- [ ] 各链路频率间隔满足电磁兼容要求（最小间隔>5MHz）
- [ ] 不同网络使用不同频段区域，避免互干扰
- [ ] 跳频频率集容量充足（64个以上频点）
- [ ] 跳频速率和驻留时间按威胁等级分档设计
- [ ] 时间同步方案精度满足跳频同步要求
- [ ] 密钥管理方案包含更换周期和分发方式
- [ ] 同频干扰校验通过
- [ ] 三阶互调产物抑制校验通过（>=70dB）
- [ ] 邻频泄漏校验通过（>=60dB）
- [ ] 禁用频率清单已排除在分配结果之外
