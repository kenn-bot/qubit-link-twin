# 超导量子比特测控链路仿真与闭环测试台

**[下载 QLTwin 桌面版（Windows x64）](https://github.com/kenn-bot/qubit-link-twin/releases/latest/download/QLTwin-Windows-x64.zip)** · [版本说明和校验文件](https://github.com/kenn-bot/qubit-link-twin/releases/latest) · [MIT 许可证](LICENSE)

把超导量子比特的微波测控链路搬到电脑上：XY 驱动链和色散读出链用 scikit-rf 建级联模型，算 S11、S21、VSWR 和每一级平面的功率；单比特（Rabi / Ramsey / T1 / 色散读出）用 QuTiP 仿真，另有一路 Qiskit 电路做对照，参数自动拟合；再往上一层是仿 SCPI 的仪器接口和离线回放后端，把自检、扫频、拟合、判合格、诊断、功率爬坡、安全联锁和出报告连成一条自动测试流程。

> 本仓库示例使用仿真和合成数据，尚未完成真实仪器验证。

## Windows 桌面版

下载并完整解压 **QLTwin-Windows-x64.zip**，进入 QLTwin 文件夹，双击 **QLTwin.exe**。首次使用可进入「闭环测试台」，勾选预防保护后点击「开始闭环测试」，完成后查看报告和审计日志。右上角「打开结果文件夹」可查看本机生成的文件。

桌面版自带离线计算环境，适用于 64 位 Windows 10/11，需要 .NET Framework 4.8 和 Microsoft Edge WebView2 运行时。移动时请保留整个 QLTwin 文件夹。详见[构建、数据位置和故障排查](desktop/README.md)。

## R3 文件验证与噪声研究

[验证方法、完整统计与复现命令](docs/R3验证.md) · [本地 S 参数分析](scripts/validate_vna.py) · [噪声研究](scripts/noise_study.py)

R3 原始 600 次合成试验中，标称腔最高噪声档有 4/50 次频率误差超过一个真实线宽。加入时延重试后，同组复测降至 0/50，另取 100 个种子复测为 0/100。高噪声下内部品质因数 Qi 的估计仍不稳定。

操作台的保护模式会在预测超限时停止下发。默认场景六项指标合格时，保护模式仍会在 +8 dBm 前停止。经典模式则会下发该档，再由模拟联锁锁存。

## 30 秒看懂

**是什么**：一套可离线复现的超导量子比特测控链路仿真 + 闭环测试台，分四块——链路级联仿真（S 参数与逐平面功率）、单比特仿真（QuTiP / Qiskit）、仿 SCPI 闭环测试（自检 → 扫频 → 拟合 → 判定 → 爬坡 → 联锁 → 报告）、本机可视化操作台（`qltwin ui`）。用来做测控链路设计检查、仪器交互逻辑验证与安全联锁演示。

**4 个量化亮点**（历史仿真见 `outputs/`，种子 20261220。测试数按 R3 复验更新。）

1. **读出链整链拟合**：fr 拟合 6.999991 GHz（真值 7.000，误差 8.5 kHz）、Qi 50807（真值 50000，+1.6%）、残差 RMS 0.0489 dB。
2. **单比特参数提取**：Rabi 16.0 → 15.9943 MHz（t_π 31.26 ns）、Ramsey 失谐 / T2* 3.0000 MHz / 1.2000 µs、T1 60.000 µs。
3. **闭环测试三场景**：nominal 6 条判定全合格（读出保真度 0.919），爬坡到 `ramp[38]`（源 +8 dBm）样品面反射 −54.13 dBm > −55 dBm 触发联锁并拒绝再加功率；detuned 触发前向功率限、connector_fault 在自检阶段直接联锁不扫频。
4. **确定性可复现**：198 个测试全过；同种子两次运行审计日志逐字节相同；回放 181 条 SCPI 指令全部匹配，审计哈希链校验通过。

**一键复现**

```bash
cd qubit-link-twin && python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
qltwin all --out outputs                      # 链路 + 比特 + 三场景闭环 + 校验，约 10 秒
python scripts/reproduce_all.py               # 测试 + all + verify-audit + replay
```

**架构一图**（完整版见 `docs/架构说明.md`）

```
        default_config.json（扫频 / 谐振腔 / 两条链 / 场景 / 阈值 / 爬坡 / 比特 / 读出）
                       │
     ┌─────────────────┼──────────────────────┐
     ▼                 ▼                      ▼
 link_study.py    qubit_study.py        workflow.run_test（闭环测试）
  链路纯仿真         比特纯仿真              │
     │                 │                ReadoutRack（SCPI 字符串）
     ▼                 ▼                      │
 skrf_link.Chain   qubit_sim (QuTiP)    Transport：Mock / Recording / Replay / PyVisa
  元件 S 参数库      Rabi / Ramsey /          │
  级联 + 逐平面      T1 / 色散读出       SafetyInterlock + AuditLog（SHA-256 哈希链）
  功率波                 │                      │
     ▼                 ▼                      ▼
 resonator_fit.fit_resonator ──────────► report.render_markdown
 （整链复 S21 7 参数拟合）                outputs/{figures,data,reports,audit,traces}
```

---

## 1. 一分钟上手

```bash
cd qubit-link-twin
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -e ".[dev]"

qltwin all --out outputs        # 一键：链路仿真 + 比特仿真 + 三场景闭环 + 校验，约 10 秒
qltwin ui  --out outputs        # 打开可视化操作台（本地浏览器界面），Ctrl+C 退出
python -m pytest                # 198 项测试，包括 R2 保护与 R3 验证
```

也可以分步跑（都用 `python -m qltwin ...` 或安装后的 `qltwin ...`）：

| 命令 | 做什么 |
|---|---|
| `qltwin link` | 纯仿真：读出链整链 S21 + 拟合；XY 链三种失配的 VSWR / \|S11\| / 逐平面功率 |
| `qltwin qubit` | 纯仿真：Rabi（含 chevron）、Ramsey、T1、Qiskit 电路版 Ramsey、色散读出 IQ 与保真度 |
| `qltwin workflow --scenario nominal\|detuned\|connector_fault\|all` | 闭环测试：mock 仪器 → 自检 → 扫频 → 拟合 → 判定 → 诊断 → 功率爬坡 → 联锁 → 报告 |
| `qltwin replay --scenario nominal --trace outputs/traces/<run_id>.scpi.jsonl` | 用录制的 SCPI 交互逐条回放重跑（不再碰 mock 的"物理"） |
| `qltwin verify-audit outputs/audit` | 校验审计日志 SHA-256 哈希链 |
| `qltwin ui` | 启动**可视化操作台**（本地网页：参数面板 + 实时闭环测试台 + 审计/报告查看），调的是同一套引擎 |
| `qltwin all` | 以上全部 + `outputs/summary.json` |

> 复现脚本：`python scripts/reproduce_all.py`（CI 也跑这一条）或 `bash scripts/reproduce_all.sh`。
> `outputs/` 里已经提交了一套本机跑出来的产物，可以直接打开图与报告看，不必先跑。
> **开发环境兼容入口**：直接双击仓库根目录的 `start_ui.bat`（等价于 `qltwin ui --out outputs`，自动开浏览器，关掉黑窗即停止服务）；`run_all.bat` 等价于重跑 `qltwin all`。两个脚本会自动优先用上级目录的 `.venv`，找不到再用系统 `python`。

---

## 2. 可视化操作台（`qltwin ui`）

界面只监听本机、不连外网、不引任何前端框架或 CDN。

```bash
qltwin ui --out outputs                          # 起服务 + 自动开浏览器；Ctrl+C 退出
qltwin ui --out outputs --port 8766 --no-open    # 换端口 / 不自动开浏览器（默认端口被占会自动 +1 顺延）
```

**三个仿真页是紧扣的**：链路仿真、比特仿真、闭环测试台共用一份**台架状态**。在链路页调读出腔中心频率 fr（6.95–7.05 GHz）或读出链源端连接器 VSWR（1.0–3.0），在比特页调读出光子数 n̄（1–16）或比特–腔耦合 g/2π（10–300 MHz），这些值都写进台架状态；切到「闭环测试台」**不用再填任何条件**，失谐量（= fr − 7.000 GHz）、自检用的连接器 VSWR、场景名、读出保真度判定全部自动继承（页面顶部的三段链条实时显示当前条件）。反过来，闭环测试台「高级」里的三条红线与功率爬坡写回台架状态，链路页 VSWR 图上的红线跟着变。详见下表与后面的三张联动截图。

![操作台 · 总览](docs/images/ui-overview.png)

| 页面 | 做什么 | 可调参数 / 可试的实验 |
|---|---|---|
| 总览 | 一屏看全：闭环拟合 fr / 指标判定 / 安全联锁 / 审计哈希链四个 KPI；顶部三段链条（链路 fr · 失谐 · VSWR → 比特 g · n̄ · 读出保真度预估 → 测试台场景）；三个场景各自最近一次运行；最近运行表（命令行与操作台运行都在内） | 点「看审计日志 / 看报告」直接跳转；点链条节点可直接跳到对应页面 |
| 链路仿真 | 两组参数：「读出链台架」（读出腔中心频率 fr、读出链源端连接器 VSWR —— 写入台架状态，闭环测试台沿用）与「XY 驱动链失配」（连接器 VSWR、转接并联电容、键合线电感，只画图）。读出链 \|S21\| 三联图（全带 / ±12 MHz 放大 / 残差）+ XY 链 VSWR、\|S11\|、逐平面功率 + 失配对比表（约 1.5 秒） | fr 6.95–7.05 GHz、读出链源端连接器 VSWR 1.0–3.0（这两项进闭环）；XY：连接器 VSWR 1.0–3.0、转接并联电容 0.05–2.0 pF、键合线 0.5–5.0 nH。例：读出链源端连接器推到 2.0，表里源端口 VSWR 冒红「超 1.5」，切到测试台自检阶段直接联锁、不扫频 |
| 比特仿真 | Rabi（含 chevron）、Ramsey、T1、Qiskit 电路版 Ramsey、色散读出 IQ、保真度共 7 张图 + 8 个 KPI（约 8–10 秒）；「读出旋钮」写进台架状态，闭环测试台做读出保真度快检时沿用 | Rabi 驱动 2–40 MHz、Ramsey 失谐 1–10 MHz、T1 30–150 µs、T2\* 0.2–3 µs；读出 n̄ 1–16、比特–腔耦合 g/2π 10–300 MHz（这两项进闭环）。例：g/2π 从 100 降到 40 MHz，设计态预估读出保真度从 0.918 掉到 0.594（红线 0.85 以下），切到测试台扫频全过、但第 6 条判定不合格 |
| 闭环测试台 | 「台架条件」卡片显示继承来的台架状态（读出腔 fr、失谐、连接器 VSWR、场景、g/2π、n̄、读出保真度预估），点「开始闭环测试」即可：8 阶段进度条 + 实时事件流（逐条读落盘审计日志）+ 功率爬坡曲线（两条红线 + 触发圈）+ 判定 / 联锁 / 诊断面板（6 条判定：谐振腔 5 条 + 读出保真度快检 1 条）+ 图与跳转按钮 | 没有手填的场景预设：想改条件就去链路页（fr、连接器）或比特页（g、n̄），卡片下方的「链路仿真 →」「比特仿真 →」可直接跳转，回来即继承；「高级：红线与爬坡」里可改三条红线与爬坡起止/步长（也作用于链路页 VSWR 图的红线）。例：读出链连接器 2.0 + VSWR 红线收到 1.2，自检阶段直接联锁、不扫频（见下一张图） |
| 审计日志 | 下拉选任意一份日志（命令行 / 操作台 / 篡改副本），逐条列出时间、事件、摘要、hash、prev_hash 与链校验结果 | 点「篡改演示：改一条再校验」：复制一份日志、对第 10 条（不足 10 条则最后一条）做点手脚，副本立刻断链并高亮那条，原文件仍然通过 |
| 测试报告 | 下拉选任意报告，把 Markdown 渲染成网页（表格 + 插图） | 报告就是命令行生成的同一份 `.md`，没有第二套模板 |

![闭环测试台 · 正常链路跑完：继承台架状态（fr 7.000 GHz / 连接器 1.00 / g 100 MHz / n̄ 8），6 条判定全部合格，读出保真度 0.919](docs/images/ui-lab.png)

![联动一 · 链路页把读出腔 fr 调到 7.012 GHz → 测试台自动继承「谐振腔失谐 +12.0 MHz」，6 条判定里只有谐振中心频率不合格（读出保真度 0.912 仍合格）](docs/images/ui-lab-detuned.png)

![联动二 · 链路页把读出链源端连接器 VSWR 调到 2.0 → 测试台自检直接联锁，不扫频、不进爬坡](docs/images/ui-lab-selfcheck.png)

![联动三 · 比特页把比特–腔耦合 g/2π 调到 40 MHz → 测试台扫频/拟合全对，但读出保真度只有 0.595 < 0.85，判定不合格并给出诊断](docs/images/ui-lab-readout-fail.png)

![审计日志 · 篡改演示后断链](docs/images/ui-audit.png)

几点说明：

- 界面自己的运行产物落在 `outputs/ui/`（`ui/link/`、`ui/qubit/`、`ui/workflow/`、`ui/tamper/`），不覆盖命令行写在 `outputs/` 根下的图与报告；总览的「最近运行」同时列这两处。
- 台架状态保存在服务进程内存里（`GET /api/bench` 可看当前值），重启 `qltwin ui` 回到默认：读出腔 fr 7.000 GHz、读出链源端连接器 VSWR 1.00、g/2π 100 MHz、n̄ 8、红线 1.5 / −45 / −55 dBm、爬坡 −30 → +18 dBm 步长 1 dB。写回台架状态的每一次运行都在审计 `run_start` 里记下 `qubit_readout`（g、n̄）与 `readout_fidelity_spec`（0.85），可追溯。
- 联动规则只有三条、都写成了纯函数并有单测：① 失谐 = fr − 7.000 GHz（|差| ≤ 0.5 Hz 记为正常，否则场景 `detuned` 并覆盖 `resonator.fr_hz`）；② 连接器 VSWR > 1.0005 时把读出链源端连接器改到该值并让场景变成 `connector_fault`（与失谐同时出现则 `mixed_fault`）；③ g/2π、n̄ 注入闭环配置的 `qubit.readout` 供读出保真度快检使用。失谐与连接器同时改时，场景名是 `mixed_fault`（描述里写明失谐量与连接器 VSWR），自检在源端口 VSWR 上直接联锁、不扫频 —— 先查上路、再查样品面，fail-fast 与真实台架一致。
- 参数在进引擎前会做物理范围夹紧：比如 Rabi 驱动幅度偏离 12–24 MHz 时脉宽窗自动放宽到约 2.5 个周期；T2\* 不会超过 1.98·T1（否则纯退相位为负），被夹住时页面顶部会给提示。
- 界面依赖 `markdown`（把报告转成 HTML），已写进 `pyproject.toml` 与 `requirements.txt`；老环境请重跑一次 `pip install -e ".[dev]"`。
- 后端是 Python 标准库 `ThreadingHTTPServer` + JSON API（`webui.py`），前端是 `src/qltwin/web/` 下三个原生文件（`index.html` / `app.js` / `style.css`），重计算放后台线程、前端轮询，所以测试台能看到事件一条条长出来。
- 其余截图也在 `docs/images/`：`ui-link.png`（链路页，两组参数 + 台架状态预览）、`ui-qubit.png`（比特页，g 调到 40 MHz 后的设计态预估）、`ui-report.png`（报告页）；上面的三张联动图是 `ui-lab-detuned.png`、`ui-lab-selfcheck.png`、`ui-lab-readout-fail.png`。

---

## 3. 交付物一览（`outputs/`）

**图**

| 文件 | 内容 |
|---|---|
| `figures/s21_resonance.png` | 读出链整链 \|S21\|（scikit-rf 级联模型）+ 自动拟合：全带 / 谐振附近 ±12 MHz 放大 / 残差三联图 |
| `figures/vswr_mismatch.png` | XY 驱动链：标称、室温连接器 VSWR 2.2、室温转接 0.5 pF 并联电容、10 mK 键合线 4 nH 四种情形的源端口 VSWR（带 1.5 红线） |
| `figures/s11_xy.png` | 同上四种情形的源端口输入反射 \|S11\| (dB) |
| `figures/stage_power_profile.png` | XY 链逐平面（源 → 300K → 4K → 1K → 100mK → 10mK → 比特面）的前向/反向功率剖面 @ 7 GHz，P_src = 0 dBm（画前三种源端看得见差别的情形；4 nH 键合线那一组在 `data/link_xy_stage_profile.csv` 里） |
| `figures/rabi_fit.png` `rabi_chevron.png` | Rabi 振荡与阻尼余弦拟合；驱动失谐 × 脉宽的 chevron |
| `figures/ramsey_fit.png` `t1_decay.png` `qiskit_ramsey_fit.png` | Ramsey 条纹（QuTiP 含 T1 + 纯退相位）、T1 指数衰减、Qiskit 电路 + 4096 shots 散粒噪声的 Ramsey |
| `figures/readout_iq.png` `readout_fidelity.png` | 色散读出 IQ 平面指针态与单次判别；保真度 vs 腔内平均光子数 n̄ |
| `figures/<run_id>_s21_fit.png` `_power_ramp.png` | 三个闭环场景各自的 S21 拟合图与功率爬坡/联锁图（含阈值线与触发点） |

**报告 / 审计 / 轨迹（异常反射联锁日志等产物）**

| 文件 | 说明 |
|---|---|
| `reports/nominal-*.md`（`.json` + `.sha256.json`） | 健康链路：6 条判定全部合格（第 6 条读出保真度 0.919）；爬坡到 `ramp[38]`（源 +8 dBm）时样品面反射 **−54.13 dBm > −55** 触发联锁 → 锁存 → 尝试继续加功率被拒 → 报告 |
| `reports/detuned-*.md` | 谐振腔失谐 +12 MHz：6 条判定里只有谐振中心频率不合格（读出保真度 0.912 仍合格）；失谐后 \|S11\| 变小、反射反而降，爬坡到 `ramp[47]`（源 +17 dBm）先撞**前向功率** −44.72 > −45 触发联锁 |
| `reports/connector_fault-*.md` | 室温源端口连接器劣化（VSWR 2.0）：自检（源 −30 dBm、7 GHz）读到源端口 VSWR **1.73 > 1.5**，**未扫频**直接联锁 |
| `audit/<run_id>.jsonl` | 每次运行一条 SHA-256 哈希链审计日志：`run_start` → `self_check` → `limit_check`×N → `interlock_triggered` → `interlock_latched` → `power_change_refused` → `report_generated` → `run_end`，任何一条被改/删/换序都会在 `verify-audit` 断链 |
| `traces/<run_id>.scpi.jsonl` | 本次运行的全部 SCPI 收发录制（W/Q + 回读），`qltwin replay` 的输入 |
| `data/<run_id>_s21_sweep.csv` `_power_ramp.csv` | 扫频曲线（f, \|S21\| dB, 相位, 模型 dB）与爬坡每一档的读数/换算/判定 |

---

## 4. 本次运行的关键结果（2026-12-22 重新生成，种子 20261220）

**链路仿真（`qltwin link`）**

- 读出链整链 \|S21\|：带外 **+6.66 dB**（40 dB HEMT + 30 dB 室温放大抵掉 60 dB 衰减与线缆/隔离器损耗），谐振处 **−19.95 dB**。
- 自动拟合（真值 fr=7.000 GHz / Qi=50000 / Qc=2500）：**fr = 6.999991 GHz**（Δ −8.5 kHz）、Ql = 2380.5、Qi = 50807（+1.6%）、Qc = 2497（−0.1%）、κ/2π = 2.941 MHz、陷波 26.59 dB、残差 RMS **0.0489 dB**。
- XY 驱动链（源 0 dBm @ 7 GHz，到比特面）：

  | 情形 | 源端口 VSWR | 源端口反射功率 | 0 dBm 源到比特面损耗 |
  |---|---|---|---|
  | 标称（1.2 nH 键合线 + 100 fF 端口电容） | 1.000 | −123.45 dBm | 59.57 dB |
  | 室温连接器 VSWR 2.2 | **1.859** | **−10.44 dBm** | 60.22 dB |
  | 室温转接 0.5 pF 并联电容 | **2.258** | **−8.27 dBm** | 60.71 dB |
  | 10 mK 键合线 4 nH | 1.000 | −123.45 dBm | 51.50 dB |

  读法：① 室温端失配（连接器/转接）会把源端口 VSWR 顶到 1.5 以上、反射功率从 −123 dBm 涨到约 −10 dBm，**源端口看得见**；
  ② 冷端键合线是纯电抗，源端口**完全看不见**（被 60 dB 衰减链吃掉，反射仍 −123 dBm），但它让比特面的驻波电压抬高约 8 dB —— 这就是为什么需要"数字孪生换算"而不是只看源端仪表；
  ③ 标称"损耗 59.57 dB"比衰减器 60 dB + 线缆 1.72 dB 少 2.16 dB，是因为 100 fF 端口近似短路，键合线后的入射波与反射波同相叠加把比特面波幅抬高了 2.16 dB（这是**驱动电压的驻波增益**，不是链路净放大；面 10 之前的损耗仍是 61.72 dB）。

**单比特仿真（`qltwin qubit`）**

| 项目 | 输入真值 | 自动拟合 | 误差 |
|---|---|---|---|
| Rabi 频率 | 16.0 MHz | 15.9943 MHz（t_π = 31.26 ns，R² = 1.000000） | −5.7 kHz；\|2⟩ 泄漏峰值 1.49e-3 |
| Ramsey 失谐 / T2*（QuTiP） | 3.0 MHz / 1.2 µs | 3.0000 MHz / 1.2000 µs（R² = 1.00000） | < 0.1 kHz |
| T1 | 60 µs | 60.000 µs（R² = 1.000000） | < 0.01 µs |
| Ramsey 失谐（Qiskit + 4096 shots） | 3.0 MHz | 2.9999 MHz | −0.1 kHz |
| 色散读出 | χ/2π = −0.545 MHz、κ/2π = 2.94 MHz | n̄=8 时 \|Δα\| = 1.968、单次保真度 **0.9183**（MC 20000） | — |

**闭环测试（`qltwin workflow --scenario all`）**

| 场景 | 拟合 fr | 判定 | 联锁 | 审计 |
|---|---|---|---|---|
| nominal | 6.999992 GHz，Qi 51834，残差 0.0544 dB | 6 条全部合格（含读出保真度 **0.919**） | `ramp[38]` 源 +8 dBm：P_REFLECTED −54.13 > −55；回读 `TRIPPED / OFF / −60.0 dBm`；+9 dBm 被拒（`[-222] Interlock latched: power change refused`） | 52 条，链校验通过 |
| detuned | 7.011993 GHz，Qi 45696，残差 0.0588 dB | 6 条中仅「谐振中心频率」不合格（读出保真度 **0.912** 合格） | `ramp[47]` 源 +17 dBm：P_FORWARD −44.72 > −45；同样锁存 + 拒功率 | 61 条，通过 |
| connector_fault | —（未扫频） | — | `self_check` 源 −30 dBm：VSWR 1.73 > 1.5；未扫频、未爬坡 | 9 条，通过 |

闭环测试的第 6 条判定「读出保真度（色散读出快检）」：用拟合出的 fr 与 κ/2π = fr/Ql，加上台架里给定的比特–腔耦合 g/2π 与读出光子数 n̄，按 χ/2π = g²α/(Δ(Δ+α))（Δ = f01 − fr，f01 = 4.8 GHz，α = −0.3 GHz）算色散位移，再调与比特仿真**同一个** `readout_sim` 做单次读出判别（蒙特卡洛 20000 次、固定种子）。默认 g/2π = 100 MHz、n̄ = 8 时 χ/2π = −0.545 MHz、κ/2π = 2.937 MHz → F = 0.919（规格 `min_readout_fidelity = 0.85`）；g/2π = 40 MHz 时 χ/2π 只剩 −0.087 MHz → F = 0.595 不合格；n̄ = 4 → 0.840、n̄ = 16 → 0.975。失谐 12 MHz 时 |χ| 略降（0.545 → 0.540 MHz），F = 0.912 仍过线 —— 所以失谐场景只有频率判据不合格，而不是全盘皆红。

> 数字以 `outputs/summary.json` 与三份报告为准；换种子/改配置后请重新跑并以此处格式对照。

---

## 5. 目录结构

```
qubit-link-twin/
├─ README.md
├─ pyproject.toml / requirements.txt / .gitignore
├─ src/qltwin/
│  ├─ default_config.json     所有可调参数：扫频/谐振腔/两条链元件表/场景/阈值/判定规格（含读出保真度 0.85）/爬坡/比特/读出
│  ├─ config.py               配置合并、场景覆盖、爬坡设定值
│  ├─ skrf_link.py            scikit-rf 元件库 + Chain 级联 + 逐平面功率波递推
│  ├─ chains.py               配置 → 读出链 / XY 链；直通校准 T_in / T_out / T_cal
│  ├─ resonator_fit.py        整链复 S21 的 7 参数有界最小二乘拟合（fr, Qi, Qc, κ, 陷波…）
│  ├─ qubit_sim.py            QuTiP Duffing/Rabi/Ramsey/T1/色散读出 + Qiskit Ramsey
│  ├─ fitting.py              阻尼余弦 / 指数衰减拟合（Rabi, Ramsey, T1）
│  ├─ instruments/
│  │  ├─ scpi.py              类 SCPI 指令模板与解析（唯一"指令字典"）
│  │  ├─ transport.py         MockPlant + MockTransport + Recording/Replay + PyVisaTransport
│  │  └─ rack.py              ReadoutRack：SCPI 字符串 ↔ 带类型方法
│  ├─ safety/
│  │  ├─ audit.py             SHA-256 哈希链审计日志 + 校验
│  │  └─ interlock.py         纯函数判限 + 联锁状态机（触发/锁存/拒功率/回读验证）
│  ├─ workflow.py             自检→扫频→拟合→判定→诊断→爬坡→联锁→导出
│  ├─ report.py               Markdown 测试报告渲染
│  ├─ link_study.py / qubit_study.py / plotting.py
│  ├─ webui.py                可视化操作台后端：标准库 HTTP 服务 + JSON API（调上面同一套引擎）+ 统一台架状态（链路/比特写入，闭环测试台继承）
│  ├─ web/                    操作台前端（无框架、无 CDN）：index.html / app.js / style.css
│  └─ cli.py                  qltwin link|qubit|workflow|replay|verify-audit|ui|all
├─ tests/                     198 个测试：链路模型/拟合/比特/仪器/安全审计/端到端工作流/操作台 API 与三页联动
├─ scripts/reproduce_all.py   一键复现（测试 + all + 校验 + 回放）
├─ docs/
│  ├─ 架构说明.md
│  ├─ 仿真与简化清单.md       ← "哪些是仿真、哪些是简化"
│  ├─ 安全阈值依据.md         ← "安全阈值依据"
│  ├─ 真实台架接入.md         ← "真实 AWG/VNA 如何替换后端"
│  └─ images/                 操作台界面截图（README 第 2 节引用）
├─ .github/workflows/ci.yml   Ubuntu + Windows × Python 3.11/3.12：pytest + 复现脚本
└─ outputs/                   已提交的一套本次运行产物（见上）；outputs/tmp/ 与 outputs/ui/ 不入库
```

---

## 6. 哪些是仿真、哪些是简化

完整清单见 `docs/仿真与简化清单.md`，这里只摘关键的。

| 部分 | 是仿真/模型 | 关键简化（与真实台架差在哪） |
|---|---|---|
| 链路级联（scikit-rf） | 全部由解析 S 参数构造：损耗线缆、匹配/失配衰减器、连接器、串联电感、并联电容、容性负载、环形器、隔离器、放大器、hanger 谐振腔 | 准静态 TEM 线缆（α = k₁√f + k₂f，ε_eff 常数）、对称洛伦兹 hanger（无 Fano 不对称、无双模/非线性/功率频移）、理想匹配衰减器与环形器、放大器单向化（S12 −45 dB）、无热噪声/1/f 磁通噪声 |
| 谐振腔拟合 | 带增益斜率与线缆时延的复 S21 7 参数模型，有界 TRF 最小二乘，初值全来自数据 | 单一对称 hanger 模型；整链多次反射纹波留下约 0.05 dB 残差（在合格线 0.5 dB 内） |
| 单比特（QuTiP） | Duffing 振子（4 能级 Rabi、2 能级 Lindblad Ramsey、3 能级 T1）；色散读出用两套稳态主方程 + 蒙特卡洛判别 | 无脉冲波形/畸变、无电荷噪声与 TLS、无驱动链非线性、无色散读出中的测量反作用（QND 极限）、腔场截断需 ≥ 4n̄+12（代码自动取） |
| Qiskit Ramsey | H–Rz–H 电路 + Aer 有限 shots 采样 | 理想门，无读出误差与 T1/T2（退相干建模在 QuTiP 那一路） |
| 仪器层 | Mock 仪器 = 同一套链路模型（6.5–7.5 GHz 4001 点插值）+ 固定种子噪声（VSWR σ=0.004、\|S21\| σ=0.02 dB、相位 σ=0.25°） | SCPI 指令是仿照常见 VNA/信号源写的**模板**，不绑定任何厂商；mock 的状态机不是任何真仪器固件 |
| 闭环流程 | 真实执行"自检→扫频→拟合→判定→诊断→爬坡→联锁→报告"的全部逻辑，只是后端换成了 mock | 功率爬坡每档只有一次读数；联锁的硬件动作由 mock 状态机模拟；"直通标定 T_in/T_out"目前由设计链路解析得到，真机需实测替换 |

它不是实验数据，也不能用来定量预测真实器件的参数，更不能当作安全认证的依据。

---

## 7. 安全阈值依据

阈值的完整讨论见 `docs/安全阈值依据.md`。

三条规则都换算到**样品面（10 mK 谐振腔之前）**再判，因为真正可能受伤的是冷端器件，而源端功率到样品面要先减掉约 61.7 dB：

| 规则 | 默认阈值 | 含义 |
|---|---|---|
| `VSWR_SOURCE` | ≤ 1.5 | 源端口 \|Γ\| ≤ 0.2（回波损耗 ≥ 14 dB）：室温端口/线缆明显失配的红线 |
| `P_FORWARD_SAMPLE` | ≤ −45 dBm | 样品面前向功率上限（≈ 1.26 mV_rms@50Ω、3.2×10⁻⁸ W）：防止冷端结/腔被加热的保守硬上限 |
| `P_REFLECTED_SAMPLE` | ≤ −55 dBm | 样品面反射功率上限（≈ 0.40 mV_rms@50Ω）：比前向低 10 dB 的更紧防线 |

- 这些是**工程政策值**，器件规格不同就在 `default_config.json` 的 `limits` 里改，代码不用动。真实台架必须配合硬件联锁/限幅器，软件联锁只是第二道防线。
- 判定是**确定性**的：`value > limit` 即违规，`NaN` 视为违规（fail-safe），没有随机成分。
- 联锁闭环五步：记 `interlock_triggered` → 下发 `OUTP:INT:TRIP`（功率归最小、关输出、锁存）→ **回读**状态/输出/功率并校验 → 记录 `interlock_latched` → **再试一次加功率**，必须收到 `-222` 拒绝（`power_change_refused`）才结束；若没锁住或居然能加功率，分别记 `interlock_latch_failed` / `interlock_bypass_detected` 并抛 `SafetyViolation`。锁存不自动恢复。
- 在当前默认场景里，**反射限比前向限先触发**（标称腔过耦合，谐振时 \|S11\|≈0.954，反射只比前向低 0.41 dB，而反射限紧 10 dB）；谐振腔失谐后 \|S11\| 降到 0.12 左右，反射大降，于是改为前向限先触发 —— 两个场景正好各触发一条规则。

**一条不是联锁的规格线：读出保真度 ≥ 0.85**（`resonance_spec.min_readout_fidelity`）。它只进「判定 / 诊断」，**不触发联锁、不拦功率**：测出 fr 与 κ 后，用台架状态里的 g/2π 与 n̄ 算 χ/2π = g²α/(Δ(Δ+α))（Δ = f01 − fr），再调与比特仿真同一个 `readout_sim`（蒙特卡洛 20000 次、固定种子）得单次读出保真度。默认 g/2π = 100 MHz、n̄ = 8 → χ/2π = −0.545 MHz、F = 0.919；g/2π = 40 MHz → χ/2π = −0.087 MHz、F = 0.595；n̄ = 4 → 0.840；n̄ = 16 → 0.975。0.85 的取法：单次读出错误率 ≤ 15%（对应两类指针态间距 \|Δα\| ≈ 1.81，而噪声每象限 σ = 1/√2 ≈ 0.71，约 2.5σ），相当于"能读出、但谈不上好"的门槛 —— 按两比特门/读出预算可重新定，改 `min_readout_fidelity` 即可；删掉这一项（或配置里没有 `qubit` 段）则这一行不出现（只剩 5 条）。

---

## 8. 真实 AWG / VNA 如何接入

完整步骤见 `docs/真实台架接入.md`，这里是主干。

整条工作流只通过 `Transport` 的 `write(str)/query(str)` 收发 SCPI 字符串，所以换后端 = 换一个类：

```python
from qltwin.instruments import ReadoutRack, RecordingTransport, PyVisaTransport
from qltwin.workflow import run_test

rack_t = RecordingTransport(PyVisaTransport("TCPIP0::192.168.1.10::inst0::INSTR"), "outputs/traces/lab.scpi.jsonl")
# run_test 的 transport_factory 返回 Transport；真机同样先录下来，之后可 qltwin replay 离线复现
res = run_test(cfg, "nominal", "outputs", transport_factory=lambda _cfg: PyVisaTransport("TCPIP0::192.168.1.10::inst0::INSTR"))
```

接入前要做的四件事：
1. `pip install pyvisa pyvisa-py`（或厂商 VISA 库），把 `src/qltwin/instruments/scpi.py` 的指令模板按仪器编程手册逐条核对（读单点 VSWR / 读单点 \|S21\| / 读扫频数据三处各家差别最大）；
2. 把 `OUTP:INT:TRIP` 换成台架**真实**的联锁硬件动作（硬件比较器/FPGA/仪器自带 interlock 输入），软件只负责触发与回读确认；
3. 用实测**直通（thru）** 标定替换 `readout_calibration()` 里解析算出的 `T_in / T_out / T_cal`（接口是 `freq_hz, t_in, t_out, t_cal` 四个数组，`TwinEstimator` 只需 `T_in` 与拟合的 `S11`）；
4. 先 `qltwin replay` 验证流程、再低功率有人值守上真机；真机跑完的轨迹可以反复回放做回归测试。

---

## 9. 测试、确定性与可复现

- `pytest`：198 个测试，覆盖 VSWR 往返、线缆损耗/时延、衰减器/连接器无源性与失配、hanger 公式与 κ 半高宽、环形器/隔离器、逐平面功率波与 scikit-rf 级联一致、XY 全反射终端与键合线失配、直通标定、拟合真值恢复、Rabi/Ramsey/T1/色散读出、mock SCPI 状态机与联锁拒功率、录制/回放严格匹配、PyVISA 缺失行为、判限边界与 NaN、审计链篡改/删行/换序检测、三个场景的端到端结论、回放逐位一致、同种子同输入两次运行审计文件逐字节相同、`verify-audit` CLI；闭环工作流另有读出保真度快检测试（随 g/n̄/失谐变化、g=40 MHz 时扫频照跑但仅保真度判据失败、诊断/报告/审计都有记录、低于规格时爬坡联锁不变、移除规格后恢复 5 条判定）；另有 10 个操作台测试（参数夹紧与配置构造、`/api/bench` 台架状态与设计态预估、`/api/link`、闭环任务 + 审计 + 报告 + 篡改演示、三页条件继承改变结论：链路 fr 7.012 GHz → detuned、链路连接器 2.0 → 自检联锁、比特 g=40 MHz → 仅读出保真度失败、测试台红线回写并作用于链路 VSWR 红线、路径越界拦截）。
- 确定性：Mock 噪声用 `numpy.random.default_rng(seed)`，种子在 `meta.seed`；同一配置 + 同一种子 → 同样的拟合、同样的爬坡、同样的审计文件字节。
- 轨迹回放：`RecordingTransport` 把每次 SCPI 交互录成 JSONL；`ReplayTransport` 逐条比对方向与指令，对不上直接报 `TransportError`（防止"回放"其实在自由发挥）。
- 审计日志：JSONL，每条 `hash = SHA256(canonical_json(去掉 hash 字段))` 且带 `prev_hash`；`verify_audit_log` 定位第一条出错的 `seq` 与原因。

---

## 10. 已知局限与后续可做

- 失谐场景的"失读诊断"是规则式（阈值 + 公式），不是统计推断；没有自动扫多个腔/多个比特。
- 爬坡每档只读一个点、只判三条规则；没有扫描频偏 × 功率的二维合格性网格（`workflow` 的循环结构很容易扩）。
- 拟合模型是单腔对称 hanger；真实器件若出现 Fano 线型、双模、功率相关频移，需要扩展 `ResonatorFit.model_full` 并同步改 `s11_sample`（孪生换算的输入）。
- 色散读出只做两扇区稳态指针态，不含测量反作用与读出期间比特翻转；Rabi 的驱动链非线性/波形畸变未建模。
- 真机接入只留了 `PyVisaTransport` 与文档，没有在真实仪器上验证过；`readout_calibration` 目前仍是解析标定。
- 操作台是单用户本机工具：只绑 `127.0.0.1`、无登录/多用户隔离；任务状态与台架状态在内存里（重启后「最近运行」仍从磁盘重扫，但进行中的任务不会续跑，台架状态回到默认值）；界面运行产物在 `outputs/ui/`，不随 `qltwin all` 重新生成。
- 三页联动的范围有边界：闭环测试台只从台架继承"读出腔失谐、读出链源端连接器 VSWR、g/2π、n̄、三条红线与爬坡"这几项，不是把链路/比特页面里的每个旋钮都传过去 —— XY 驱动链的三组失配参数只影响 XY 链演示图，不进闭环；Rabi/Ramsey/T1/T2\* 的旋钮只影响比特仿真图与 KPI，不改变闭环判定。闭环配置只覆盖 `resonator.fr_hz`、读出链 `input.1.vswr` 与 `qubit.readout.{g_mhz,nbar_demo}`，其余用默认配置。
- 读出保真度快检里的 g/2π 与 n̄ 是台架给定值（来自比特页），**不是从扫频数据里拟合出来的**；它复用的 `readout_sim` 是半经典色散读出模型（稳态指针态 + 高斯判别），不含测量反作用、读出期间比特翻转或完整读出线路（滤波/放大/解调链）；因此 0.85 只是"设计够不够格"的快速筛子，不等于实验测得的读出保真度。
- 操作台没有把台架状态持久化到磁盘：关掉服务即丢；命令行 `qltwin workflow` 仍只认 `--scenario nominal|detuned|connector_fault` 三个内置场景，台架派生出的 `mixed_fault` 只在操作台运行时存在。

---

## 11. 许可与声明

QLTwin 项目代码采用 [MIT 许可证](LICENSE)。随桌面版分发的第三方组件各自保留原有许可证。

仿真结果**不构成实验安全或器件规格依据**。接入真实仪器前请按实验室规范做硬件联锁与风险评估。
