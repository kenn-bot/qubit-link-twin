# 读出链路自动化测试报告 · `connector_fault`

> 源端口连接器劣化：VSWR 2.0（松动/压伤）

| 项目 | 值 |
|---|---|
| run_id | `connector_fault-20261222T162506Z` |
| 开始 / 结束 (UTC) | 2026-12-22T16:25:06.395+00:00 / 2026-12-22T16:25:06.432+00:00 |
| 仪器 | `QLTWIN,MOCK-VNA-1,00000001,0.1.0` |
| 工作频点 f_op | 7.000000 GHz |
| 扫频 | 6.600 – 7.400 GHz，801 点 |
| SCPI 交互条数 | 17（录制于 `connector_fault-20261222T162506Z.scpi.jsonl`，可离线回放） |

## 1. 结论

- **未执行扫频与拟合**：安全自检阶段即触发联锁（VSWR_SOURCE: 1.73 > 1.5）。
- 安全联锁：**已触发并锁存** —— 阶段 `self_check`，原因：VSWR_SOURCE: 1.73 > 1.5。仪器回读：状态 `TRIPPED`、输出 `OFF`、功率 `-60.0 dBm`；随后尝试加功率被拒（`[-222] Interlock latched: power change refused`）。
- 审计日志：`connector_fault-20261222T162506Z.jsonl`，9 条记录，哈希链校验 **通过**。

## 2. 扫频与谐振腔拟合

联锁在扫频之前触发，本阶段未执行（联锁后不再施加射频激励）。

## 3. 合格判定

未进入判定阶段（自检联锁）。

## 4. 诊断

- 安全自检未通过：源端口 VSWR 超限说明射频端口/线缆存在明显失配（连接器松动、压伤、线缆折弯或接错口）。
- 已按联锁策略停止：未执行扫频，未进入功率爬坡，输出已关闭并锁存。
- 处理：断电检查室温端连接器与线缆，用万用表/时域反射确认后，重新上电自检。

## 5. 安全联锁

| 规则 | 被测量 | 阈值 |
|---|---|---|
| VSWR_SOURCE | 源端口 VSWR | ≤ 1.5 |
| P_FORWARD_SAMPLE | 样品面前向功率 | ≤ -45.0 dBm |
| P_REFLECTED_SAMPLE | 样品面反射功率 | ≤ -55.0 dBm |

**自检（最低功率、工作频点）**  
P_src = -30.0 dBm，VSWR = 1.7299，P_fwd@sample = -91.72 dBm，P_ref@sample = -92.15 dBm → **未通过**

**联锁动作与回读**

1. 触发阶段：`self_check`；违规规则：`VSWR_SOURCE` 实测 1.73 > 阈值 1.5
2. 下发 `OUTP:INT:TRIP` → 仪器回读：状态 `TRIPPED`，输出 `OFF`，功率 `-60.0 dBm`（最小档）
3. 尝试继续加功率到 -29 dBm → 被拒：`[-222] Interlock latched: power change refused`（错误类型 InterlockActive）
4. 当前状态：`TRIPPED`（锁存，不自动恢复；需操作员显式 `OUTP:INT:RESET`）

## 6. 审计日志

- 文件：`connector_fault-20261222T162506Z.jsonl`（相对 `outputs/audit/`）
- 记录数：9，哈希链校验：**通过**（ok）
- 链尾哈希：`5c9a9d2ab05ee38cd6593f761b2cb6a3c3a9419716046c9bbacf9d2cd4a841eb`
- 每条记录含 `seq / ts / run_id / event / … / prev_hash / hash`；`hash = SHA256(规范化JSON(去掉 hash 的整条记录))`。改任何一条，后续链全断。

| seq | 时间 (UTC) | 事件 | 摘要 |
|---|---|---|---|
| 0 | 16:25:06.430 | `run_start` (开始运行（记录限值、场景、仪器 IDN）) | instrument=QLTWIN,MOCK-VNA-1,00000001,0.1.0 |
| 1 | 16:25:06.431 | `limit_check` (限值检查) | stage=self_check ok=False 违规=VSWR_SOURCE |
| 2 | 16:25:06.431 | `self_check` (安全自检（最低功率 + 工作频点读 VSWR）) | ok=False, VSWR=1.730, P=-30.0 dBm |
| 3 | 16:25:06.432 | `interlock_triggered` (联锁触发) | VSWR_SOURCE: 1.73 > 1.5 |
| 4 | 16:25:06.432 | `interlock_latched` (联锁锁存确认（回读仪器）) | status=TRIPPED output=False power=-60.0 dBm |
| 5 | 16:25:06.432 | `power_change_refused` (加功率被拒（-222）) | 尝试 -29.0 dBm → [-222] Interlock latched: power change refused |
| 6 | 16:25:06.432 | `diagnosis` (规则式诊断) | 安全自检未通过：源端口 VSWR 超限说明射频端口/线缆存在明显失配（连接器松动、压伤、线缆折弯… |
| 7 | 16:25:06.432 | `report_generated` (报告生成) | connector_fault-20261222T162506Z.md |
| 8 | 16:25:06.433 | `run_end` (运行结束) |  |

## 7. 说明与局限

- 仪器为**离线 mock**：读数 = 链路模型（含故障场景）+ 固定种子噪声；不是实测数据。换真机只需替换 transport（见 `docs/真实台架接入.md`）。
- 样品面功率是**孪生换算值**：`P_fwd = P_src + 20log10|T_in(f)|`（`T_in` 来自健康链路的直通标定），`P_ref = P_fwd·|S11_model(f)|²`（`S11` 来自拟合参数）。台架上并不存在直接测样品面功率的表。
- 阈值是**工程政策值**（`limits` 配置项），依据见 `docs/安全阈值依据.md`；不是器件绝对极限，真实台架应按器件规格标定。
- 模型简化清单见 `docs/仿真与简化清单.md`。

