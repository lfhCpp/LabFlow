# 共享设备服务与连接管理

在项目目录使用 bash scripts/labflow。Linux GUI、MCP、CLI 使用同一用户、同一 XDG_RUNTIME_DIR、同一实验根目录。设备服务独立于 Qt，不需要显示器。服务接口仅限本机同用户，不提供远程网络监听。同一操作系统账号下的程序属于同一信任域。

## 实时发现

打开画布后自动浏览本地仪器服务公告。左上角的实时发现可直接连接，右上角的本机接口与 IP 仍用于查看缓存。参见 [操作说明](LIVE.md)。

## 操作顺序

1. 点“连接管理”。已知网口地址时，支持 VXI-11 的仪器只填 IP 或主机名，原始 SCPI TCP 填 IP:端口。不要猜端口。USB 仪器填完整 USBTMC VISA 地址，串口选择实际路径并按手册核实波特率、数据位、校验、停止位与结束符。串口打开可能改变控制线。DT5740 选择 CAEN USB，填写索引。点“查看本机接口与 IP”可从 Linux 串口、USB 描述符和 Linux / Windows 的 IPv4 邻居缓存选地址。只读缓存，不扫描网络。候选可能已过期，设备也可能没出现在缓存中，以仪器 LAN 页面为准。WSL 需先能看到相应 USB 或串口。
2. 选择自动匹配或任何已安装定义。确认设备支持 SCPI 后点“只读识别并添加”，核对目标后发送一次 `*IDN?`，CAEN 通过 SDK 读取板卡与配置。查看返回身份并确认，才会保存实物文件并重新打开、核验和保持共享连接。未匹配的 SCPI 型号生成只读定义。若选中接线定义，将另建带原端口的型号。无驱动的模块可展开手动参数登记，不能发指令。已有设备直接从左侧选择并连接。地址变动需断开后修改原配置。连接后在画布绑定相应设备。
3. 双击节点使用生成的面板。连接管理和客户端读取服务维护的最近状态，verified_at 是最近核对时间。缓存不是实时心跳，前面板的改变需通过查询或回读确认。工作台约每 150 ms 同步服务状态，不自动轮询实物。设备服务串行处理仪器命令，状态、停止和取消有独立入口。
4. 关闭窗口不会断开服务中的连接。结束后先检查停止状态，再从管理器断开。所有连接释放后方可停止服务。主动采集时桌面仍会提示先停机。服务退出、WSL 停止或重启系统后需重新连接和绑定。异常掉线不得推断实物已关断。

## 插线后自动连接

已核实的网口设备可在左侧勾选“启动时自动连接此网口设备”。授权保存在本机 Settings.json 同目录的 TrustedConnections.json。按实验根目录、型号定义和实物配置核对。更改配置或更换电脑需重新授权，迁移时不要复制授权文件。启动后等待网络，每 15 秒轮流尝试一台待连接设备。首次连上、身份核对失败或取消授权即停止该设备本次等待。主动断开后本次不会抢连。未开启持续在线探测，运行期间拔线需人工检查状态后重连。不会恢复输出或采集。

## CLI

下列命令只管理服务或查看配置。命令默认打印 JSON，接受 --json。运行命令前先进入 CAEN_AutoDAQ。若已安装 labflow 命令，可以直接替代 bash scripts/labflow。

```bash
bash scripts/labflow service start
bash scripts/labflow service status
bash scripts/labflow devices list
bash scripts/labflow devices discover
bash scripts/labflow devices plan 192.0.2.1   # 文档地址，只解析，不联网
bash scripts/labflow device describe scope_01
bash scripts/labflow device commands scope_01
bash scripts/labflow device state scope_01
```

无界面首次配置使用 devices root /绝对路径。devices validate 文件名 检查配置和型号，devices import 文件名 添加新配置，已有编号不会覆盖。修改地址请先断开再编辑。service run 在前台运行。service stop 只在没有连接和任务时生效。服务日志位于同用户运行目录 caen-autodaq/devices.log。需要泰克主动操作时须在启动服务与 GUI 前配置监督模式及现场审核过的限值，详见 TEK_LINUX.md。服务启动后继承的环境不会随终端改变。

下列示例会访问实物，只能在核对设备及现场允许后使用。编号需换成实际配置。通用 set 只开放已审核的 CAEN 组阈值。其他写操作使用声明的 call 动作，要求 AUTODAQ_PERMISSION=supervised、运行中的画布、绑定及现场确认。

```bash
bash scripts/labflow device connect scope_01
bash scripts/labflow device get scope_01 identify
bash scripts/labflow device call scope_01 capture --params '{"channel":1,"points":10000,"shots":1}'
bash scripts/labflow device disconnect scope_01
```

CAEN 支持 device set 板卡编号 threshold ADC码 --group 组号。旧版直接按 USB 索引打开的板卡可通过 WaveDAQ 断开，或在确认空闲后使用 device disconnect @caen。老版命令的连接也保留在服务中。Python 直接实例化底层 Session 仍是独占路径，编写新脚本请使用 caen_autodaq.devices.api 或 CLI。

## Agent

- `discover_connections` 读取候选、全部型号、能力和 JSON 结构。候选不能作为识别证据。
- `prepare_connection(address, protocol="auto", instrument="", options={}, identify=false)` 在监督模式代填桌面。先核对地址和协议，需要只读识别时显式传 identify=true 并等操作者批准。用 `connection_progress` 查询桌面最近一次进度，pending 只表示已排队。再用 list_devices 核实。
- `propose_import(document, kind)` 提交 instrument 或 device 对象，审核通过后写入当前根目录。同名拒绝，不会打开仪器。导入后重读 get_experiment_context 获取新版 revision。
- 可直接告诉 Codex “我接了一台电源，按这份手册生成仪器定义，先填好网口地址，等我确认再识别”。非 SCPI 协议只做登记，按驱动规范开发后再控制。

先调用 list_devices，再调用 get_experiment_context，按 bindings 中的 device 与 serial 将设备和画布节点配对。device_state 只读缓存。device_connection 通过桌面请求连接或断开。device_call 在已连接的设备上调用具名动作。写操作使用桌面审批流程，返回后台任务时用 get_tek_task 查看结果。旧版 operate_instrument 继续支持画布版本校验。没有 GUI 时可用 CLI 显式连接，再经 MCP 查询已连接设备，不允许通过通用 MCP 隐式批准写操作。

[新驱动和迁移规范](drivers-v1/README.md) · [仪器文件](instrument-v1/README.md) · [实验上下文](CONTEXT.md)

## Windows 入口与迁移

便携包采用 WSL Ubuntu，入口文件与 CAEN_AutoDAQ 文件夹保持同级。LabFlow-Connections.cmd 直接显示连接管理，LabFlow-CLI.cmd service status 返回 JSON，LabFlow-Codex.cmd 从当前解压目录计算 WSL 侧脚本路径。首次迁移先按软件包 README 安装 Linux 依赖，实物使用 CAEN 时需另装厂商 SDK 并在目标机编译。软件压缩包不包含实验人员的实际地址、原始数据或许可。整机迁移时另行复制实验根目录中的 Instruments、Devices 和需要保留的 Experiments。不要把 .example 文件当成已核实的设备。



## 服务意外退出或设备未确认

协议 12 增加跨进程待核对记录。Linux 用户主目录的 LabFlow/DeviceSafety 保存本机状态，独立于每个实验的根目录，避免切换画布后遗漏未核实的操作。CAEN 采集、组阈值写入和 Tek 示波器单次采集、信号源 burst 在操作前写入记录。执行进程持有文件锁，只有相应的停止或回读检查成功才消除待核对标志。直接掉电、通信错误或写入状态文件失败都可能留下待核对项，包括操作实际上尚未开始的情况。

待核对期间，同厂商同序列号的受管写入会被拦截。工作台显示警告，撤销现有本地批量授权，暂停自动连接尝试。服务离线时不能从 active=false 推断实物已停止。先到现场核实输出、采集、连接和实际配置，按仪器说明及实验室规程处置。通过「实验任务 → … → 核对设备状态」选择记录，输入实物序列号和现场观察。系统保留 Reviewed 文件，原始记录及实验文件不会因确认而改写。仍显示连接异常时，需核实并重新连接。确认不会自动授权或恢复实验。

这一机制依赖同一 WSL 用户、持久的主目录及支持硬链接、文件锁和 fsync 的本地文件系统。其他用户、其他电脑、旧服务、仪器前面板、第三方程序不受其约束。人工声明不能提供仪器回读证据，也无法保证物理输出安全。没有给 MCP 提供消除待核对项的接口。升级前核实服务空闲并正常断开已有连接。
