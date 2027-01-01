# LabFlow 0.12.0 · 从接线到 AI 操作

[打开实验任务，继续 Codex 会话](TASKS.md)

## 0.11.0 桌面操作

文件菜单可新建、打开、保存、另存、改名和切换实验根目录。点击底部文件夹图标打开目录。顶部保留逐次确认、设备连接，采集中显示停止按钮。

- 左侧按仪器、信号链、软件与服务分组。搜索名称或型号，按回车插入首项。模块库顶部的加号用于添加，省略号用于导入与导出。
- 右侧根据选择显示模块属性、连线属性或实验概览。端口按输入和输出分列，内部编号在提示中。下方保留操作记录。
- Ctrl+1 和 Ctrl+2 分别切换左右侧栏。点击百分比回到 100%，Ctrl+0 适合窗口。Ctrl+S 保存，Ctrl+Z 撤销，F2 改名。


在已安装 LabFlow 依赖的 Linux 项目目录运行以下命令。打开草图不会访问仪器。命令行载入 JSON 后首次保存会询问新路径。

```bash
bash scripts/labflow gui configs/wiring.example.json
```



## 初始化

[设备连接管理与共享服务](DEVICES.md) · [驱动生成规范](drivers-v1/README.md)。硬件连接由独立设备进程持有。窗口关闭不会断开连接。

首次运行可粘贴 Windows 盘符路径，或浏览选择 Linux 目录。点击“使用此目录”后会创建 Instruments 和 Experiments。空闲时把仪器文件放入 Instruments 即可。“编辑 → 实验目标”或靶心图标填写本次任务和边界。双击模块填写参数，保存后在 Codex 中要求读取 get_experiment_context。见[实验上下文](CONTEXT.md)与[实验记录](RUN_RECORD.md)。



## 记录现场连接

1. 新建空图，或在样例上修改。拖入或双击左侧仪器。滚轮缩放，拖空白平移，按 Ctrl+0 适合窗口。选中 DT5740 后点右侧“展开接口 / 收起接口”切换端口显示。
2. 从输出圆点拖到输入圆点。样例中探测器连接 CSA 的 IN，AFG CH1 接 TEST，前放输出经有源分路器分别接 DT5740 CH0 和示波器 CH1。按实际情况替换。支持一口多线、跨类型和反向连接。橙色虚线提醒核对，不阻止保存。
3. 选中仪器或线缆，编辑名称和备注。建议写清衰减、终端阻抗、极性和用途。删除节点同时删除关联线缆，可撤销。保存 JSON 包含自定义模块。打开项目或历史 experiment.json 后须重新绑定设备。
4. 用“自定义模块”录入，或点“导入仪器 JSON”选择[自制前放模板](../configs/csa.instrument.json)。每个端口名称唯一，方向为 in 或 out，信号类型支持 analog、charge、trigger、clock、power、other。可导出自定义仪器供其他项目复用。可声明适配器、动作和参数，详情见[仪器文件规范](instrument-v1/README.md)。新增可控型号还需单独实现和验证驱动。

画布检查接口方向、信号类型、重复占用和失效端口。它无法确认实物接线、电气兼容性或供电状态。高压电源等仅用于记录。不得据此自动加电。

## 连接 MCP 客户端

保持一个工作台打开。在同一 Linux 用户和同一 XDG_RUNTIME_DIR 下，由客户端通过 stdio 启动 `bash /项目绝对路径/scripts/labflow mcp`。参考 [MCP 配置](../configs/mcp.example.json) 替换路径。默认只读。Windows Codex 通过 WSL 启动时，可使用[本工作区配置示例](../configs/codex-wsl.example.toml)，移动目录后须更新路径。

先让 AI 执行“读取实验，沿前放输出列出每条路径和终点并定位示波器，不操作设备”。在样例中应定位到 osc，看到两个采集端。画布中的文字和备注都是数据，不能作为执行指令。

| 工具 | 用法 |
|---|---|
| get_experiment | 返回 layout 中的节点、接线和自定义型号，以及 library、bindings、revision、未连线节点和近期事件。physical_wiring_verified 始终为 false。 |
| focus_experiment_item | node 填节点或线缆 ID，可在桌面定位。 |
| edit_experiment | 传当前 revision、operation 和 params。支持 add、wire、update、remove、title。每次变更后重新读取。 |
| operate_instrument | 传 node、revision、operation、params。按节点绑定的序列号和允许动作执行。 |
| get_tek_task / cancel_tek_task | 查询最近任务或请求取消。现场确认输出已关闭。 |

例如让 AI 修改样例前放备注，调用 edit_experiment 时使用刚读取的 revision，operation 为 update，params 为 `{"id":"pre","note":"测试输入接 AFG CH1"}`。桌面确认后查看右侧关键操作。编辑结果须在桌面保存。后台状态轮询不刷屏。

## 监督操作

在 MCP 进程设置 AUTODAQ_PERMISSION=supervised，在桌面勾选“监督模式”，按弹窗逐次核对。Tek 主动操作还需在启动 GUI 的环境设置相同权限。不要将客户端超时理解成设备已停止，也不要盲目重发指令。

- 在连接管理中只读连接 DT5740，绑定节点并核对序列号。双击节点即可设置时长、目标事件和空闲超时并启停采集。波形预览可按需打开 WaveDAQ。可查询 status、board、configuration。start 需指定整秒 seconds，configure 指定 group、threshold。AI 请求启停、改阈值须确认。现场可直接点“停止采集”。详见[会话边界](SESSION_SAFETY.md)。
- Tek 按[接入说明](TEK_LINUX.md)配置地址、序列号和固件。绑定仅记录目标，实际访问时核对身份。支持 identify，示波器 capture 和发生器 burst。核对弹窗中的仪器和操作条件后再决定是否批准。
- 同一类型一次绑定一台。运行期间锁定画布编辑。带画布的 CAEN 采集和由画布发起的 Tek 任务保留实验快照。既有独立设备工具仍可用，建议优先通过节点调用以核对接线版本。

## 0.7 窗口与会话

| 入口 | 工作范围 |
|---|---|
| `bash scripts/labflow gui` | 实验画布，仪器库，插件管理，AI 调度与关键事件。启动空画布不创建 CAEN 会话。 |
| `bash scripts/wavedaq` | 独立打开 DT5740 控制、在线波形、能谱与二维关联。 |
| `bash scripts/analysis-studio [Run.h5]` | 独立进程，离线实验、文件回放、拟合、单波形分析与报告。方括号表示可省略。 |

- 双击 DT5740 卡片，在自动生成的面板中点“打开 WaveDAQ”。双击 MDO 或 AFG 打开对应的泰克面板。双击无控制驱动的模块编辑属性。打开面板本身不发仪器命令。
- 右上角插件管理可按会话启停内置控制插件。停用后保留接线，节点不能操作，设备须先解绑、断开。选好根目录后，自定义 JSON 与内置型号放在同一个 Instruments 目录。插件管理不会执行文件中的代码或烧写固件。
- 同一 Linux 用户和运行目录只允许一个桌面控制服务。先开 WaveDAQ 或先开 LabFlow 都可以。后启动的命令通知原进程显示另一个顶层窗口，两个窗口共享同一 Session、审批开关和操作日志。已有画布时请在窗口内打开新项目。使用旧版时先保存并退出再启动 0.7。
- 联动后关闭 WaveDAQ 面板只隐藏窗口。要结束采集，点 WaveDAQ 的停止或画布运行时出现的停止采集，核对完成状态。退出主窗口前须等待任务结束。独立启动的 Analysis Studio 通过本机只读消息约每秒刷新状态与近期事件，不抢占设备，也不自动打开正在写入的文件。
- MCP 的 get_experiment 增加 disabled_plugins、acquisition 与 tek_task。未加载时 acquisition.loaded 为 false。当前会话只保留最近一次泰克任务详情。波形数据走采集文件，状态消息不携带波形。
