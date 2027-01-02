# 插件控制交付报告 / Plugin controls · protocol 24

[协议 24 · 联合扫描授权、软件急停与插件停止能力 / Scan grants and software stop](SCAN.md)

[持续输出、条件等待和电流告警 / Maintained outputs and alerts](SUSTAINED.md)

**未实机验收。** N1410、N1471H 仍只读。MHV-4 的 USB 手册没有给出所有回复的逐字样例，脚本只接受下文的严格格式。N1081B 的功能映射也需要确认回复结构。hv_enable 和 signal_enable 稳定后可启动另一台设备采集。尚不能直接交付无人值守高压扫描。

## 使用和验收

- Ubuntu 在仓库根目录运行 `./LabFlow`。DT5740 新设置需重新运行 `bash CAEN_AutoDAQ/scripts/build.sh`，要求安装厂商 SDK 与开发依赖。老服务须先确认无任务、无连接再停止。首次打开根目录会按程序内置摘要升级未修改的上一版脚本与定义，已改文件、删除项和旧画布保留。修改过的驱动需重新审查。旧节点如与新版不同，请重新添加和绑定。
- 在连接管理中保存实际型号、端点、序列号、固件和限值。连接时只识别。双击节点，在控制页选择动作。每次变更需现场逐次确认或已批准的联合扫描授权。后台只监测，画布示数来自原有通道读数。普通接线警告不代替保护。高压写入另受[探测器保护](DETECTORS.md)约束。
- MCP 先读 get_context 与 get_capabilities(instrument=型号ID)，再用 execute 传入 node、revision、action、params。通过 get_state(task=true) 查询结果。返回 running 仅表示受理。按动作查看 contract、limits、capability_report 和 unknowns。现场批准后再次检查身份与设置，操作记录保存于本次 Raw 动作目录的 audit.jsonl。参数修改保留，部分写入失败不自动恢复。超时不重发，核对现场、待处理记录和读回。权限、绑定、脚本信任与实测验收分别判断。
- 以下范围是软件输入边界。实际可用值还受通道数、量程、固件、硬件步进和用户限值限制。人工核对独立保护、联锁、负载与通道极性。旧 hv_hold 的保持计时不含爬升、串口延迟与关断时间。异常或取消时程序尝试关断已开启的受控输出，失联、进程退出或硬件故障可能使输出保持。务必现场值守并具备独立断电手段。GUI 取消不等于急停。

## 高压

连接管理的 CH0–3 限值表映射到 Devices 下每台实物的 bias_limits，通道号为字符串，字段为 voltage_v、current_ua、ramp_v_s 和 polarity（+ 或 -）。空行禁止调节及开启，不设默认负载限值。型号量程不能代替探测器限制。禁止广播。先核对只读数据，再逐项验收断态写入与设定值回读。独立验收开关和异常关断。监测验收记录不证明写入验收。

| 型号、脚本及依据 | 已实现 | 限制与缺口 |
|---|---|---|
| CAEN N1419、N1470、N1471 · caen_n14xx.py · USB VCP · [N1419 rev.5 pp.32–34](https://www2.ph.ed.ac.uk/~td/DSSD/Information/N1419_rev5.pdf#page=32)、[N1470 rev.18 pp.31–33](https://mobydick.mib.infn.it/brofferio/didattica/datasheet/caen_N1470_rev18.pdf#page=31)、[N1471 rev.25](https://www.cns.s.u-tokyo.ac.jp/gitlab/mitimasa/sharaq13/uploads/e94dfbb5ec71d6ba188d92adab0bf96c/N1471_rev25.pdf#page=32) | identify、monitor、hv_settings、hv_voltage、hv_current、hv_ramp_up、hv_ramp_down、hv_hold、hv_enable、hv_adjust、hv_off。分别限制在 500/8000/5500 V、200/3000/300 µA、1–50/500/50 V/s 范围内。写入上限同时受本机通道配置和 MAXV 约束 | 固定固件，按 [NIM](NIM.md) 完成四路只读验收。断态调参，电压按正幅值、最多一位小数，限流最多两位。带电调压仅限已批准的受管输出，未提供无限保持、联锁修改、清告警或自动极性切换 |
| N1410、N1471H · 同一驱动 | 识别、四路电压、电流、极性、状态、联锁和告警 | family_pending。缺各自可核对的写协议及实物回包，不开放 SET |
| mesytec MHV-4 · mesytec_mhv4.py · [USB ASCII v4.0_02 p.6](https://www.mesytec.com/products/datasheets/MHV-4.pdf#page=6) | 原始 RU/RI/RP、hv_settings、hv_voltage（0–800 V，0.1 V 步进）、hv_current（0.001–20 µA，转换为 nA）、hv_limit、hv_ramp（全板 5/25/100/500 V/s）、hv_off、条件式 hv_hold、hv_enable 和 hv_adjust | 仅核验 USB 序列号，firmware 留空。须核实回显、结束符、显式工程单位和 RP 正负号。除 hv_adjust 外调参须 RU 明示 OFF 及近零电压，全板速率须四路均关且均有限值。限时开启还要求 RTC 明示 OFF，RUL 不高于现场限值，运行中 RU 明示 ON。手册未保证这些字符串，未确认前视为不可用。不得把零电压当作已关断。未提供极性、温补、自动关断策略或 MRC 总线配置 |

设值动作使用 channel 和 value，电压 V、电流 µA、斜率 V/s。全板 hv_ramp 仅传 speed。hv_hold 传 channel、voltage_v、current_ua、seconds，参数须与预设一致。按电压差和实际斜率计算超时，详见[逐点调压协议](SUSTAINED.md)，稳定后保持 1–30 秒。监视状态和电压电流，结束时发 OFF 并检查状态与近零读数。hv_off 是监督操作，在设备未知或服务正忙时不能替代硬件关断。

## 其余插件

| 型号、接口 | 可用操作 | 边界及未实现 |
|---|---|---|
| CAEN DT5740 · caen_dt5740.py · USB / CAENDigitizer 2.17.3 | board、configuration、status、start、stop、configure 组阈值；新增 set_group_mask 1–15、set_record_length 64–196608 点、set_post_percent 0–100%、set_dc 0–65535 DAC、set_trigger_mask 0–255、set_polarity 0/1 | 新参数限空闲 non-DPP、组 0–3。按 SDK Set/Get 对校验。未开放 QDC 写入、固件烧写。SDK 舍入或联动改变其他参数会报未验证 |
| CAEN DT/VX 2730、2740、2745 · caen_dig2.py · [FELib Scope 示例](https://github.com/caenspa/py-caen-felib/blob/master/examples/dig2_demo_scope.py) | identify、capture_events、enable_channel、set_samples、set_pretrigger、set_trigger_source | Scope 与匹配 CUP，0 起算，采样点 16–1000000，预触发小于记录长度，SWTRG / TRGIN。通道数与记录长度受板卡限制。节点是否可写、外触发枚举待核对。未开放 DPP、复杂符合、校准 |
| Tek MDO3000/4000、RIGOL DS1000Z、Keysight 3000T · visa_bench.py · USBTMC / VXI-11 | identify、capture_frame，Tek 另有 capture。timebase 1 ns–10 s/div，vertical 1 mV–5 V/div、偏置 ±5 V，edge_trigger 通道、升降沿与 ±5 V 电平 | 通道从 1 起。核对探头和实际范围。不改输入阻抗、探头系数或复杂触发 |
| Tek AFG31000、RIGOL DG1000Z · visa_bench.py · VISA | identify、upload_waveform、signal_setup、signal_off。Tek burst、RIGOL signal_hold 0.05–10 s 及 signal_enable | 断态设置 SIN/SQU/RAMP、1 Hz–1 MHz、0.02–1 Vpp、偏置与半幅之和不超过 0.5 V，50 Ω、VPP、通道解耦。Tek burst 仍须零偏置及原有门控条件。任意波上传不启动播放。未开放无限期输出、调制编辑 |
| CAEN N1081B · caen_n1081b.py · [WebSocket SDK](https://gitlab.nuclearinstruments.eu/public-repo/n1081/n1081b_sdk_python) | identify、monitor、logic_function，选择 A–D 区的 wire、and、or、veto、majority、scaler、counter、rate_meter、coincidence_gate | 铭牌序列号人工核对，先停用输出并断开下游，读身份后将版本回复摘要 identity.firmware 填入实物 firmware。须识别四区映射，实际 JSON 结构待验。不含输入电平、门宽、运行控制或脉冲产生 |
| scpi.py 及无驱动器件 | 通用 SCPI 仅身份及命名查询。MPR-16、前放、放大器、分路器、探测器、抽象电源只记录接线和参数 | 不推断通用写命令。分析插件 baseline、crrc、trapezoid 无硬件控制 |

VISA 依据见型号 JSON 的 sources，含 [Tek MDO 触发页](https://download.tek.com/manual/MDO4000-B-C-MSO-DPO4000B-and-MDO3000-Oscilloscope-Programmer-Manual-077051007.pdf#page=882)、[Tek AFG](https://download.tek.com/manual/077148801_AFG31000_Series_Programmer_Manual.pdf)、[Keysight 3000T](https://www.keysight.com/us/en/assets/9023-40024/miscellaneous/3kT_X-Series_prog_guide.pdf#page=1056)、[Rigol DS1000Z](https://www.rigol.com/dam/global/downloads/brochures/en/program-guide/oscilloscopes/DS1000Z_ProgrammingGuide_EN.pdf) 与 [DG1000Z](https://www.rigol.com/dam/global/downloads/brochures/en/program-guide/waveform-generators/DG1000Z_ProgrammingGuide_EN.pdf)。本次仅离线校验，未向设备发命令。实机测试项见[开发报告](../DEVELOPMENT_REPORT.md)。

## English

Protocol 24 exposes model-specific controls through the same supervised desktop, CLI and MCP path. The table above lists action names, units and bounds. All physical acceptance is pending. N1410 and N1471H remain read-only. Except for supervised hv_adjust, MHV-4 setup writes require explicit OFF status and engineering units that may not be supplied by the actual firmware. Confirm its exact replies before use. Bind the device, pin firmware where supported, set per-channel voltage, current, ramp and polarity limits in Connections and verify independent protection on site. Use get_capabilities for exact per-model contracts. Use hv_enable or signal_enable and wait for stable readback before starting acquisition on another device. Software shutdown is best effort. Always attend the bench with independent shutdown available. On interruption, inspect the hardware and audit log before further action.
