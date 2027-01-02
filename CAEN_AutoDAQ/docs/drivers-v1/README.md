# 04 · 插件接入规范 v1 / Plugin integration

[协议 24 · 联合扫描授权、软件急停与插件停止能力 / Scan grants and software stop](SCAN.md)

[协议 24 · 持续输出、逐点调压、慢速升降压 / Maintained outputs and supervised bias adjustment](SUSTAINED.md)

[通用探测器与通道保护 / Detector instances and bias guards](DETECTORS.md) · 高压写入须核对实际接线、探测器和实物限值。

[依赖检测、安装与离线迁移 / Plugin dependencies](DEPENDENCIES.md) · 新插件须交付同名 `.deps.json`，列明需单独获取的文件及许可。

[实验复用 / Reuse](../REUSE.md) · 保持插件声明与本机连接分离。驱动、SDK、授权和实物状态不应写入可复制的节点参数。

[插件来源与许可 / Licensing report](LICENSING.md) · 插件交付须列出代码和素材来源、外部依赖、商用及再分发限制。

LabFlow 1.0 RC1 · [核心冻结 / Freeze](../RC1.md) · [MCP](../CORE.md) · [能力报告 / Delivery](DELIVERY.md) · [实机验收 / Acceptance](../ACCEPTANCE.md)

## 从需求选文件 / Choose the smallest extension

| 需求 / Need | 实验根目录 / Workspace | 规范与样例 / Reference |
|---|---|---|
| 型号、接线、只读查询 / Model | `Instruments/<id>.instrument.json` | [Schema](instrument.schema.json) · [只读示例](examples/meter.instrument.json) · [端口组](WIRING.md) |
| 每台实物 / Physical device | `Devices/<id>.device.json` | [Schema](device.schema.json) · [未绑定模板](examples/meter_01.device.json.example) |
| 专用协议或控制 / Protocol or control | `Drivers/<driver>.py` | [插件](PLUGINS.md) · [动作与授权](ACTIONS.md) · [示例脚本](examples/rigol_read.py) |
| 状态和持续输出 / Monitoring | 在型号中声明，驱动负责回读 | [监测](MONITORING.md) · [输出与告警](SUSTAINED.md) · [逐型号能力](CONTROLS.md) |
| 示意图 / Artwork | `Panels/<id>/` | [面板](PANELS.md) · [Schema](panel.schema.json) |
| 分析 / Analysis | `AnalysisPlugins/` | [分析](ANALYSIS.md) · [数据源](source.schema.json) · [分析 Schema](analysis.schema.json) |

## 接入顺序 / Integration order

1. 先[检索已安装型号](CATALOG.md)。相同型号的第二台实物只新增实物配置。内置与外部插件走同一加载器，型号文件不存本机地址或授权。
2. 对照精确型号手册建立能力表，逐项列出查询、写入、副作用、回读、超时和未实现项。无回读时明确未知。示例中的占位符不得用于现场连接。
3. 先按 Schema 检查文件。精简 MCP 用 `get_capabilities(topic="inspect", operation="driver_contract")` 查看参数，再用 `record(operation="driver_contract", params=...)` 离线核对。仅检查文件时不要请求连接。Python 驱动无沙箱，首次使用及变更后复核来源和信任。
4. 导入后按型号核对 `get_capabilities`、面板及动作实现。按[交付清单](DELIVERY.md)报告可读、可控、缺失和已验证范围，再交现场人员逐项验收。历史设备安装情况不能代替本次验收。

Search before adding a model. Reuse one definition across devices and keep addresses local. Document manual references, effects, readbacks, limits and missing actions. Validate schemas and the runtime contract offline. Review unsandboxed code before trusting it. Check installed capabilities against the handlers and deliver a per-action report before supervised field tests. Examples are templates only.

适用 Linux / WSL Ubuntu、LabFlow 1.0 RC1。把本目录、仪器文件规范和具体型号的手册交给下一位开发者或 AI。发行和导入型号共用 adapter=plugin。简单 SCPI 查询只需 JSON，自定义协议参照 [Python 插件规范和可运行示例](PLUGINS.md)。脚本执行前须经本机信任。

## 可直接复制给 AI 的任务

> 先按 LICENSING.md 核对来源和授权，随交付附许可表。读取两份 Schema 及本规范。按 MONITORING.md 说明可回读字段与含义、哪些查询允许后台执行、超时及不支持时的行为。先确认准确型号、选件、固件、端口、协议、手册版本和来源页码。列出证据表，逐项区分设备手册、用户实测与未知。复用已有适配器。型号文件只描述可复用能力，实物文件只记录本机端点。生成一个型号文件，每台实物各生成一份配置。没有真实连接资料时只交付未安装的 .example 模板。不要猜地址、命令、量程、固件或序列号。不得自动探测、上电、复位、清缓冲、写配置或发测试信号。验证结构和代码后列出仍需人工实机验收的项目。

## 一、选择实现方式

| 情形 | 生成物 |
|---|---|
| 无通信的前放、探测器 | 仅有型号文件，adapter 为 null |
| 已支持的 CAEN DT5740、Tek MDO、Tek AFG | 复用相应的 plugin 定义和 dt5740、scope、generator 界面。优先直接使用已安装型号，只新增实物配置 |
| CAEN 四路 NIM、N1081B、mesytec MHV-4、MPR-16 | [专用适配器、接线和实机验收](NIM.md) |
| 支持标准四段 *IDN? 的文本 SCPI 仪器 | scpi 型号及命名查询映射，再提供实物配置。仅查询 |
| Modbus、定长二进制帧、校验和、自定义握手、厂商 SDK、其他写操作 | 使用 plugin 定义与 Drivers/ 下的 Python 脚本。通过专用连接钩子管理资源 |

### N14xx 专用适配器

采用 adapter=plugin、interface=n14xx、driver=caen_n14xx，按具体型号命名文件。基础查询为 identify、monitor。其他动作由型号文件显式声明，见[控制清单](CONTROLS.md)。n14xx 对象包含 channels、max_voltage_v、max_current_ua、vset_resolution_mv、verification。只有原版且经手册核对的型号允许声明 manual_verified。改过的定义使用 family_pending。不要在型号文件、实物配置或 AI 导入请求中声明 hardware_verified。按[现场流程](NIM.md)验收。

## 二、型号文件

遵循 instrument.schema.json。放入 Instruments/<id>.instrument.json。必须与文件名对应，保留来源、未知项、端口方向、单位与物理属性。id 稳定，修订增加 revision。物理属性 parameters 只记录实验条件，不形成写命令。禁止嵌入可执行字符串、脚本路径、密码、IP、USB 索引、串口名称和授权。

scpi 驱动自动提供 identify。额外读取项写入 queries，键为语义稳定的操作名，值为固定、单行、无参数、以问号结尾的查询。不得拼接分号、换行、插值、设置命令。禁止把会启动测量、改变状态、触发、清除状态位或弹出队列的指令当成无副作用查询。语法检查不能证明查询无副作用。每条都需引用手册说明回复格式、单位和副作用，在型号 note 或 sources 中标注。结果 value 是原始文本，时间为 measured_at，不能擅自推断单位。示例见 examples/meter.instrument.json。示例没有经过实机验收。

## 三、实物文件

遵循 device.schema.json。放入 Devices/<id>.device.json。id 是这台实物的固定代号，与型号 id 分开。instrument 引用型号 id。serial 必须填铭牌或身份回复中的精确序列号。model 对通用 SCPI 必填，使用 *IDN? 第二段。Tek 的 firmware 为经审核的完整第四段，执行主动任务前必须包含已确认的 FV 版本。CAEN 的 firmware 若填写则比较 SDK 所报的固件类型。地址和协议位于 connection。

| type | address 格式 | 适用范围 |
|---|---|---|
| caen_usb | 以字符串表示的 0–255 索引 | dt5740，使用 SDK 核查数字序列号 |
| visa_usb | USB0::VID::PID::串号::INSTR | USBTMC，Tek 或通用 SCPI |
| visa_tcpip | TCPIP0::主机::inst0::INSTR | VXI-11，Tek 或通用 SCPI |
| dig2 | IP 或主机名 | CAEN FELib 与 Dig2，Scope 固件 |
| tcp_socket | 主机:端口 | 文本 SCPI 或 N1081B 专用 WebSocket |
| serial | /dev/serial/by-id/...、/dev/ttyUSB0 等 | 文本 SCPI、CAEN NIM HV 或 MHV-4，须核实电平、接线和帧参数 |

timeout_ms 为 100–15000 毫秒。termination 取 LF、CRLF 或 CR，VISA 指写入结束符。串口另设 baudrate、databits、parity 和 stopbits，示例参数仅表示格式。通用 SCPI 的串口及 TCP 单条响应限 8192 字节，要求 ASCII 和约定结束符。串口打开时控制线可能变化，端口枚举不打开串口。通用驱动要求 *IDN? 返回厂商、型号、序列号和固件四段。未知协议不得尝试通用身份查询。

## 四、专用适配器开发约定

1. 新增仪器在型号定义的 operations 中声明能力，协议与 SDK 资源由设备服务加载独立驱动并管理。复用现有连接，失败时回收已打开的资源。不要在 GUI、MCP 或 CLI 中重新打开设备。
2. 操作按固定名称分发，独立校验参数类型、单位、范围、通道和时限。不得让外部调用者直接传入任意驱动函数名、寄存器、SCPI 写串或脚本。大型数据落盘，只回传摘要和路径。
3. 逐项说明连接时会发生什么，如何核对身份、固件和原配置。写操作先显示变化及风险，取得现场人员明确同意，临执行前复核设备和配置。记录前后快照，回读失败保留未知状态。提供可中断路径及手动停止方式。取消、丢包、超时均不证明设备已停止，禁止盲目重放写操作。
4. 每条命令交付一行能力表，包含操作名、参数、单位、协议依据、读取或写入、响应解析、边界、审批、超时、异常与回读策略。提交驱动源码、依赖版本、支持型号、设备配置模板、离线验证记录和实机验收清单。厂商 SDK 不随包复制。
5. 离线阶段只验证结构、参数约束、真实存档与进程通信。未经授权不得向设备发命令。现场按只读身份、只读已知量、人工比对、单项授权动作、停机回读、断线恢复顺序验收。标明测试设备序列号、固件、手册版本和记录路径。未通过的能力保持关闭。

## 五、迁移

复制 Instruments、Drivers 和 Devices 三个目录及需要的 Experiments。目标电脑安装同版 LabFlow、依赖及必要的官方 SDK。重新选择根目录，核对串口路径、USB 索引、IP 和驱动权限。不要复制进程锁、套接字、运行中任务或审批状态。换 AI 时重新配置 MCP 启动路径，或使用统一 CLI 的 JSON 输出。只读清单不会验证实际连接。


## 新仪器和 AI 协作

精简 MCP 中 discover_connections 和 connection_progress 由 record 的 inspect 操作提供，prepare_connection 和 propose_import 由 execute 提供。

1. 先调用 discover_connections，核对已有型号和协议。向操作者索取最少信息，VXI-11 通常只需 IP。不要把缓存、USB 描述符或设备昵称当作仪器身份。
2. 通过 prepare_connection 填入地址和已知参数。确认协议和访问授权后再请求 identify，使用 connection_progress 跟踪。切勿尝试一组猜测的端口或未知仪器指令。
3. 通用 SCPI 定义可声明 idn 对象。manufacturer、model 分别取实际回复前两项，大小写精确匹配。多个命中要求人工选择。未确认的端口用空数组，unknowns 列出待补资料。仪器型号文件不存 IP、序列号或自动连接授权。
4. 通过 propose_import 交给现场确认。同名文件不覆盖。先识别时如果程序已建立通用定义，应读取该文件，核对手册后在原文件中补充端口和只读查询，升级 revision。断开后重新检查画布绑定、型号和自动连接授权。新库生效后重读 get_context。
