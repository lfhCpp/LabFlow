# 实机接入与权限

本次没有板卡接入测试。**首次联调先只读，未确认型号、固件和空闲状态前不要启动。** 下列硬件步骤供后续现场使用。当前项目不执行复位、固件升级、模式切换、清空缓存、软件触发或自动参数写回。

## 1 · 只读核对

1. 在 Linux 确认 lsusb、设备节点和普通用户访问权限。WSL2 必须有 Linux 可见的 USB 设备。关闭其他占用板卡的软件，保留原有参数及未读数据。核对本机承载环境和厂商文档。
2. 在项目根目录用 `bash scripts/autodaq versions` 读取库版本。仅在现场明确选择 USB 索引后，用 `bash scripts/autodaq probe --usb 0` 或 GUI 连接。也可用 `bash scripts/autodaq enumerate 0 1` 依次打开及关闭指定索引进行枚举。不会自动遍历其他接口。
3. 保存返回的序列号、型号、通道字段、AMC、ROC、许可字段状态、firmware_rc、firmware_enum 与全部配置和 unavailable_sdk_errors。核对板卡标签、标准波形或 QDC、输入极性、偏置、量程、触发参与、记录长度、时钟及探针手册。读取失败的参数不可当作零。对非 DPP 返回值，额外确认是标准记录模式和正确的物理板型。
4. 若返回不匹配、授权不明、分组异常或关键参数无法确认，停止接入。不会回退到其他设备类型。软件没有硬件运行状态位的通用判定，状态面板表示本会话读出状态，现场必须独立确认设备空闲。

## 2 · 监督采集

GUI 默认未勾选监督模式。启用后，每次开始、阈值修改、远端停止均须人工确认。桌面停止按钮始终可请求结束本进程采集。终端模式下手动执行 `bash scripts/autodaq acquire --usb 0 --seconds 3`，在终端复核参数后输入含序列号、时长的完整确认串。首个短 Run 仅使用现有设置。需要已有软件控制启动模式以及有效的硬件触发。外触发或自触发未产生数据时可能零行。

没有自动 ClearData 或强制排空。旧 FIFO 数据可能混入，停止时板端可能仍有未读数据。仅将确实读取、解码并提交的行计入文件。停机后检查硬件状态及 run 文件的 state、packets、committed 和 logs。若 Stop 或 Close 失败，请人工核查设备。不要同时打开 GUI 和 CLI 操作同一设备。

唯一公开的配置写入是已识别非 DPP 波形配置的一组阈值。仅在确认该固件支持组阈值、旧值和允许范围后使用。命令为 `bash scripts/autodaq threshold --usb INDEX --group GROUP --value ADC`，参数为实际数字。终端要求包含序列号的确认串。写入前在 data/config_*/operations.jsonl 保存可读配置、板卡与拟写值，刷新并同步文件，写后再次读取。失败时检查最新状态，不自动回写。日志是可读字段快照，无法覆盖 SDK 未暴露的全部固件配置。

## 3 · 完整性

- 每个 Run 新建 experiment.h5。metadata 包含设备、固件、配置、软件版本。packets 存字节、长度、偏移及 SHA-256。events 的 event_id 是行号。waveforms 的各迹分别有 event_id、offset、length、values，缺失迹不生成。SDK 原包先提交，行数据后提交，分块使用 LZF 和 Fletcher32。
- 对标准模式以 (packet,packet_event) 配对，核对计数、Pattern、标签和实际启用通道。QDC 使用独立通道事件，逐项比对 Charge、探针、基线、SubChannel、时间位和有效标志。不要把各路排序后同一行号当成同一次触发。
- `bash scripts/autodaq verify FILE` 读取已提交行并检查包摘要。指定 `--recover-to NEW_FILE` 将可读取的提交前缀复制到新文件，保留原文件。文件必须仍可由 HDF5 打开。中间坏块或文件系统损坏会报错，未承诺断电恢复。新文件的 closed 仅表示复制成功，源 Run 的状态应独立保留。
- 对可信且由本软件归档的原包，可用 `bash scripts/autodaq redecode FILE --usb INDEX`，要求匹配的 SDK、板卡、固件和当前配置。准备解码缓冲，不请求启动或触发。未实机验证。已解码的分析不需要此步骤。

## 4 · MCP

通过 `bash /绝对路径/CAEN_AutoDAQ/scripts/autodaq mcp` 启动 stdio，客户端和 GUI 应在同一 Linux 用户及 XDG_RUNTIME_DIR 下。离线工具直接操作文件。设备工具通过用户私有 Unix socket 和 SO_PEERCRED 连接同一个 GUI，会话由 GUI 独占。请先打开桌面端。MCP 不会独立重开板卡。默认 AUTODAQ_PERMISSION=read-only，可请求连接和读取，不能断开、改配置、启动或停止。只有显式设置 supervised、勾选 GUI 监督模式并确认具体操作后，远端请求才可执行。

关键操作记录在窗口底部，状态查询不写入滚动区。远端等待超时后先查询状态，检查桌面是否仍有待确认对话框，不要自动重发。工具只回传摘要、统计量和本机文件路径。示例配置见 configs/mcp.example.json，替换项目绝对路径即可。未改动系统或用户的全局 MCP 配置。
