# LabFlow 实验协议和复验

跨客户端实验请使用 [mcp --portable](PLANNING.md) 和 run_analysis。下文基于同一 MCP 会话的旧接口仅供兼容。

## 一次操作可以完成什么

仪器负责采集，数值算法负责筛选、成形和拟合，Agent 负责组织步骤、解释结果和申请现场确认。启动工作台或运行下述文件流程均不探测设备。离线实验在每次执行时创建新目录。GUI、Python 和 MCP 共用同一份协议。须使用可信、本地、已结束的真实实验文件。

在项目根目录运行。文件路径相对于进程工作目录，支持展开用户主目录。GUI 与命令行建议从同一目录启动，MCP 启动器会切换到项目目录。研究报告和审计过程使用记录下来的绝对路径。

```bash
# 只验证计划结构，无文件导入或硬件访问
bash scripts/labflow campaign configs/lu-campaign.json
# 该计划指向本机真实历史文件。临时或异机目录先修改路径
bash scripts/labflow campaign configs/lu-campaign.json --execute
```

执行后在标准输出读取 JSON。进度写入标准错误。外层目录保存 campaign.json、journal.jsonl、转换归档和 outcome.json。JSON 中的 folder 是研究目录。正常完成返回 0，统计不足或质量门未过返回 2，异常返回 1。中断目录可能只有日志和部分产物，不能按完成处理。取消在阶段切换和波形批次间生效，大文件转换、散列和底层阻塞调用可能需要等待。

## 输入如何接入

| 真实来源 | 计划中 training 或 validation 的 kind | 协议 trace | 约束 |
|---|---|---|---|
| 本项目已关闭的 HDF5 归档 | archive | 见 inspect 返回字段 | path 指向归档文件 |
| 原始 CoMPASS Data_R | root | samples | path、可选 start 与 limit，按源行切分 |
| 普通仪器 HDF5 波形矩阵 | series | waveform | path、dataset、channel、unit，可选 dt_s、start、limit。详见 [SERIES](SERIES.md) |
| MDO 示波器 | scope | volts 或 scope_codes | channel 从 1 开始，points、shots 和可选 timeout_s。面板和传输设置须人工核实 |
| CAEN 数字化仪 | digitizer | raw_adc 或具备已核对身份的 trace1、trace2 | usb、serial、seconds，可选 idle_timeout_s、raw_target、stimulus。仅列表数据无法分析波形 |

文件计划由 training、可选 validation 和完整 protocol 对象组成。例见 [lu-campaign.json](../configs/lu-campaign.json)。省略 validation 时将同一归档按时间顺序分段。另给归档时从该文件第 0 行读起。相同源文件导出的两段必须有可查的不重叠来源区间。不同文件需额外核对实际采集条件、单位、触发、时序和来源。自动核对元数据及跨区波形摘要无法证明统计独立性。

普通二维矩阵可通过下列步骤进入文件研究。变量由实际数据文件与实验记录提供。没有采样率时省略 --dt-s。转入普通矩阵会丢失未提供的板卡标志，不能伪造 flags 或 probe。单条 CSV 的时间列须以秒存储，或显式指定列名 sample 使用连续的采样序号。

```bash
bash scripts/labflow import-series "$FILE" --dataset "$DATASET" --channel "$CHANNEL" --unit "$UNIT"
bash scripts/labflow inspect "$H5"
bash scripts/labflow study "$H5" --protocol "$PLAN"
bash scripts/labflow study "$TRAIN_H5" --validation "$VERIFY_H5" --protocol "$PLAN"
```

## 通用数字成形与单波形测量

仅使用 NumPy 与 SciPy 时可以直接导入 labflow。末轴为采样点，其他维度可为通道或事件。每条波形单独初始化。物理成形时间的入口是 Shaper.from_us，默认每级 RC 和 CR 为 0.5 μs。提供有效采样率 sample_rate_hz 或采样间隔 dt_s。详见 [单位换算、协议与复核](SHAPING_US.md)。以下旧版示例专用于时基未知的历史记录，显式 cr、rc、pz 均按采样点表示。

```python
from labflow import Shaper, crpz_rc, process, leading_edge
from labflow.inputs import read_trace

x, meta = read_trace(path, trace="samples", row=1)
s = Shaper(cr=96, rc=48, order=4, pz=256)
r = process(x, s, pre=512, sign=1)
edge = leading_edge(r["corrected"], 512)
stages = crpz_rc(r["corrected"], cr=96, rc=48, pz=256, order=4, stages=True)
```

依据 Lu 等，JINST 21 (2026) P01018，第 3.7 节式 (3.4)–(3.5)。令 cr = R₁C₁，rc = R₂C₂，pz = Rₚ𝓏C₁。k₁ = dt/pz，k₂ = dt/cr，k₃ = rc/(rc+dt)。省略 pz 时 k₁ 为零。首点及之前的滤波状态为零，后续按下式递推。

```text
u[n] = ((1+k₁)x[n] − x[n−1] + u[n−1]) / (1+k₁+k₂)
v[n] = (1−k₃)u[n] + k₃v[n−1]
```

将上一级 v 作为下一级输入，RC 可级联 1 至 16 次。论文提供方法，具体参数需在实际波形上重新确定。旧 filter_trace 的 crrc 入口使用等时间常数的单级无补偿实现，旧指数离散法保留为 crrc_legacy_exp。梯形的 PZ 使用另一种离散补偿，详见 [ANALYSIS_ALGORITHMS](ANALYSIS_ALGORITHMS.md)。

```bash
bash scripts/labflow waveform "$H5" --params '{"trace":"samples","row":1,"pre":512,"shaper":{"kind":"crrc","cr":96,"rc":48,"pz":256,"order":4}}'
```

## 研究协议

- [示例协议](../configs/lu-study.json) 对应本机历史记录。channel、board、probe、flags_zero、sign、pre、rails、unit、dt_s 先由实验者核对。pre 表示波形开头的基线点数，不能从文件名推断触发位置。rails 为显式数值边界，最终是否发生硬件饱和须另行核实。
- train_rows 为原始行数，gap_rows 为隔离行数，validation_rows 是最多可读的验证行数。target 计入选事件。多通道数据会跳过其他通道，被跳过的行占用行数预算。协议要求一次比较同一通道、统一长度和同一探针。校验通过后，验证达到目标的那一行即截止。
- 在标志合格、基线 RMS 大于零的训练记录上取 RMS 中位数。用 thresholds 按倍数递增，选择同时满足 baseline_crossing_cap 和 min_pulse_retention 的最低值。前者统计预触发窗有过阈的比例，后者统计已有脉冲窗最大值达阈的比例。数据已经过原采集系统筛选，无法推断实际随机触发率或被漏采的粒子数。
- 互斥剔除顺序为标志、数值边界、主峰在窗口边缘、噪声、基线过阈、脉冲低于阈值、疑似堆积。堆积以原波形局部峰突出度和间隔为准。多次上升而中间回落很小的波形可能漏检。记录原始行号、原因、SHA-256、基线、峰值和各成形结果。
- 参考法及各候选在同一批训练事件上运行。用参考峰区内的逐条峰高比中位数归一，固定 ROI、分箱和训练增益。只有通过[峰质量检查](SPECTRUM.md)的候选参与比较。冻结最佳候选与参考的配置，不根据验证结果重新选方法。
- 验证中两种成形使用完全相同的事件集合，分别统计固定 ROI 内的记录。R = 100 FWHM/峰位。按原始行序分块，成对删除相同的一块并重拟合。以 t 分位数构造差值近似 95% 区间。区间不覆盖增益标定、调参、长期漂移和模型系统误差。大多数关联跨越单块时误差估计可能偏小。
- insufficient 表示有效数不足，inconclusive 代表阈值、峰质量或分块检查未通过。completed 表示统计流程完成，仍要看区间是否包含零。任何结果均不触发设备参数写入。

## 冻结复验与前沿复核

```bash
bash scripts/labflow audit "$STUDY" --recompute
bash scripts/labflow replicate "$STUDY" --later
# 另一种验证方式，提供新的已完成验证归档
bash scripts/labflow replicate "$STUDY" --validation "$NEW_H5"
bash scripts/labflow audit "$REPEAT" --parent "$STUDY" --recompute
bash scripts/labflow pulses "$STUDY"
```

复验重新核对原研究和原训练段，要求阈值、滤波器、候选序号和增益精确一致才允许进入验证。later 只用于单文件原研究，从先前扫描截止行再隔开原 gap_rows 开始。复验与原训练和原验证均检查重复波形。另选归档时拒绝复用原来源，不能用同一份文件的拷贝充当新 Run。一个原研究的多次 later 会重放同一区间，不能累计独立样本。核对父子研究用 --parent，单独 audit 只核对当前目录。

pulses 重新读取已通过审计的有效验证事件。以校正后的主峰为基准，线性插值主峰前最后的 10%、50%、90% 上穿。参考峰区内按 50% 对齐，输入幅度按每条峰值归一。只用完整窗口计算均值和总体标准差。两种峰高按训练增益换算到同一尺度。对参考峰区内的峰高差，超过中位数两侧 6 × 1.4826 × MAD 的行进入人工复核清单。此诊断具有探索性，不会更改有效数、重选峰区或重拟合。结果存放在独立的 pulse_review 目录。

在项目根目录执行以下命令，可将原实验、复验与两次前沿复核合成一个本地 HTML 索引。脚本先核对父子实验和复核文件的清单，要求输出路径尚不存在。

```bash
source scripts/env.sh
python scripts/research_index.py "$STUDY" "$REPEAT" "$FIRST_PULSES" "$REPEAT_PULSES" results/comparison.html
```

## 监督采集及 MCP

实机流程须由现场操作员逐次批准。运行环境、白名单、终端交互和关断要求见 [TEK_LINUX](TEK_LINUX.md)、[SESSION_SAFETY](SESSION_SAFETY.md)和[接入指南](HARDWARE_INTEGRATION_GUIDE.md)。实机 training 和 validation 必须同时提供、同一设备且 gap_rows 为零。训练采集结束后选择并冻结设置，随后才提出新的验证采集请求。硬件触发和输出需现场确认。没有经实机验收的无人值守模式。

CAEN 的可选 stimulus 仅支持 AFG 的有限周期突发，字段为 channel、shape、hz、vpp、seconds。只在采集已运行且余时检查通过后提出独立的发波确认。未测得实际发波、传输延迟、同步关系或到达样品端的幅度。运行超时、完整末包、用户停止和 SDK 挂起都可能影响结果。raw_target 控制原始计数，验证 target 有效数独立计算。未达到目标时保留原始文件并停止，禁止循环驱动实机补足。

MCP 客户端示例见 [mcp.example.json](../configs/mcp.example.json)。只需将启动器替换为 Linux 绝对路径。无需在项目中保存模型密钥。

| 操作 | MCP 工具 |
|---|---|
| 检查计划、查看本地配置是否齐全 | inspect_campaign、instrument_profiles |
| 文件研究与冻结复验 | start_offline_campaign、start_study、replicate_study |
| 进度与取消，需同一个 MCP 会话 | study_status、cancel_study |
| 结果复核、单波形与前沿 | audit_study、waveform_measurement、review_pulses |
| 受监督 CAEN 操作 | connect_digitizer、get_configuration、start_acquisition、get_acquisition_status、stop_acquisition |

MCP 只接受文件型 campaign 的执行。用户桌面在线时显示离线实验的开始、参数冻结、结束或失败。CAEN 采集指令通过同一 Linux 用户的桌面会话执行，关键操作留痕，状态轮询不占提示区。必须保持桌面监督和现场确认。未将插件或模型安装到全局设置。
