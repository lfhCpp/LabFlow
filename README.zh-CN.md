# LabFlow 1.0 RC1

顶部「实验」统一管理实验信息、当前运行和历史记录。关闭弹窗后运行继续，画布仍显示关键操作和进度。详见 [Agent 运行反馈规范](CAEN_AutoDAQ/docs/CORE.md)。

[English](README.md) · **简体中文**

LabFlow 是面向探测器实验的 Ubuntu 桌面工作台。在画布上描述接线、绑定实物，看设备状态和关键操作。Codex 或其他智能体通过 MCP 读取同一份实验上下文，规划实验并申请执行。

在「实验 → … → 选择 Agent」切换 [Codex 桌面端与 DSH ACP](CAEN_AutoDAQ/docs/TASKS.md)。每个实验分别保存两者的会话关联。

**1.0 候选版已冻结核心架构，实机验收待完成。** [冻结范围](CAEN_AutoDAQ/docs/RC1.md) · [插件接入](CAEN_AutoDAQ/docs/drivers-v1/README.md) · [现场验收清单](CAEN_AutoDAQ/docs/ACCEPTANCE.md)

![前放测试接线示例，包含探测器、信号发生器、前放、分路器、采集卡与示波器](CAEN_AutoDAQ/docs/canvas-zh.png)

## 各组件负责什么

| 组件 | 职责 |
|---|---|
| LabFlow | 保存拓扑、逻辑通道、实验关系、授权与操作记录。画布上的同步标记只记录声明 |
| 设备服务与插件 | GUI、CLI 和 MCP 复用连接，按设备互斥，按插件能力监测和告警 |
| 独立 DAQ 与分析软件 | 设备服务负责采集，WaveDAQ 和 Analysis Studio 按需打开。多板同步执行与验证留给支持它的 DAQ 后端 |
| Codex 等智能体 | 规划实验、读取证据、判断下一步。设备监测无需持续调用模型 |

## 在 Ubuntu 上运行

需要 Python 3.11 或更高版本及 venv，推荐 Ubuntu 24.04 桌面版。如缺少系统组件，可执行 `sudo apt install python3-venv libxcb-cursor0 libgl1 fonts-noto-cjk`。

```bash
git clone https://github.com/lfhCpp/LabFlow.git
cd LabFlow
./LabFlow --install
./LabFlow
```

安装程序默认使用 `~/.local/share/caen-autodaq/venv`。通过环境变量 `AUTODAQ_HOME` 可更换位置。首次打开时，建议在代码仓库之外选择实验根目录。

**界面语言**默认为简体中文。在「视图 → Language / 语言」选择后，重启桌面程序生效。也可以用 `./LabFlow --lang en` 或 `./LabFlow --lang zh` 临时指定本次语言。语言参数放在子命令前面，例如 `./LabFlow --lang en studio`。

## 第一次使用

**Ctrl+F** 查找仪器或通道，**Esc** 取消当前画布操作，**Ctrl+Y** 重做。可从「最近实验与复用」直接创建新工程。异常退出后可从文件菜单恢复草稿。

在画布按 **A** 搜索并放置仪器，**Ctrl+D** 复制所选仪器，**Ctrl+1** 打开模块库。用[从当前实验新建](CAEN_AutoDAQ/docs/REUSE.md)复用接线、参数和计划，另建独立记录。

1. 在未绑定实物的新实验目录中运行下方示例。双击线束核对 32 路映射，另存为自己的工程。橙色警告允许保存，现场仍需逐项核对。
2. 需要实物时，先按[验收清单](CAEN_AutoDAQ/docs/ACCEPTANCE.md)核对型号、驱动和连接，先只读再申请单项操作。
3. 交给智能体之前，确认画布、序列号、实验目标和允许操作的范围。软件显示的设定值不能证明实际输出。

```bash
./LabFlow CAEN_AutoDAQ/configs/wiring.multichannel.json
```

| 命令 | 用途 |
| --- | --- |
| `./LabFlow` | 使用已保存的语言打开画布 |
| `./LabFlow connections` | 发现仪器、管理连接 |
| `./LabFlow wavedaq` | 打开独立采集窗口 |
| `./LabFlow studio` | 分析归档波形与能谱 |
| `./LabFlow mcp` | 为智能体启动 stdio MCP 服务 |
| `./LabFlow agent agent_handoff` | 读取当前桌面工作台的实验交接信息 |
| `./LabFlow --help` | 查看命令行选项 |

打开「插件管理 → 插件依赖」，或运行 `./LabFlow deps check dt5740`。支持[依赖检测、自动安装、本地导入和离线迁移](CAEN_AutoDAQ/docs/drivers-v1/DEPENDENCIES.md)。CAEN 原生 SDK 须另行获取。

仅运行采集和分析时可用 `./LabFlow --install-headless` 安装，省去 Qt。常规 `./LabFlow --install` 仍包含桌面界面。

## 仪器与分析

- [通用探测器](CAEN_AutoDAQ/docs/drivers-v1/DETECTORS.md)分气体、半导体、闪烁体三类。双击填写子类型并保存实例，跨工程复用。设备服务协议 22 核对偏压接线和通道限值。
- 画布与离线分析无需 CAEN SDK。用 CAEN DT5740 实物采集需要安装官方 Linux SDK 并编译 C++ 扩展，采集前应核实固件兼容性。
- 可直接打开 [32 路接线示例](CAEN_AutoDAQ/configs/wiring.multichannel.json)。[接线与分组](CAEN_AutoDAQ/docs/drivers-v1/WIRING.md) 支持端口组、CSV 映射和同步关系声明。
- [搜索仪器与按需读取](CAEN_AutoDAQ/docs/drivers-v1/CATALOG.md)。用 `./LabFlow devices search hv_enable` 查支持该动作的型号。精简 MCP 默认只返回画布相关状态，保留跨设备告警。
- [自动监测与实验历史](CAEN_AutoDAQ/docs/drivers-v1/MONITORING.md)。设备服务在后台读取已连接设备的受支持字段，无需运行 AI。用 `./LabFlow devices summary` 或 MCP `get_state` 查询。
- [实物示意图与状态反馈](CAEN_AutoDAQ/docs/drivers-v1/PANELS.md)。放大到 125% 可在图上接线、查看最近读数。把图片和清单放入 `Panels/<id>/` 即可扩展，无需改驱动。
- [给 AI 的驱动接入规范与示例](CAEN_AutoDAQ/docs/drivers-v1/PLUGINS.md)。发行版和导入的型号共用同一个加载器及实验目录中的脚本。可在插件管理中按型号查看脚本和信任状态。在型号 JSON 声明动作，将独立协议脚本放入 `Drivers/`，无需重新编译。脚本在本机运行，没有沙箱，首次使用前请审查。面板、CLI 和 MCP 共用连接。
- 泰克、RIGOL、Keysight 多通道示波器读帧，AFG31000 和 DG1000Z 关闭输出时上传任意波形，可选 CAEN DT/VX 2730、2740、2745 的 FELib/Dig2 Scope 后端。统一使用 HDF5 波形读取接口，均待实机验收。
- [CAEN 与 mesytec 接入说明](CAEN_AutoDAQ/docs/drivers-v1/NIM.md)包含 N14xx 系列统一驱动（N1410、N1419、N1470、N1471、N1471H）、三级验证、N1081B 监测与[逐型号控制范围](CAEN_AutoDAQ/docs/drivers-v1/CONTROLS.md)、MPR-16 接线和现场验收步骤。
- 内置泰克 MDO3000/4000 示波器和 AFG31000 信号发生器定义。型号文件放入实验根目录的 `Instruments/`，每台实物的连接配置放入 `Devices/`。
- 可导入 CoMPASS ROOT 数据，或打开已关闭的 LabFlow HDF5 归档，检查噪声、进行数字成形、拟合能谱和分析符合事件。使用微秒指定成形时间前，先核实采样间隔。

双击采集卡打开控制面板。DT5740 在连接管理中只读连接并绑定后，可直接设置时长、目标事件数和空闲超时，确认后开始存盘。需要看实时波形时再打开 WaveDAQ。旧工程保留软件节点和接线，新工程仍支持导入第三方软件和 MCP。

[分析插件](CAEN_AutoDAQ/docs/drivers-v1/ANALYSIS.md)放在实验根目录的 `AnalysisPlugins/`。通过 `get_capabilities(topic="plugins")` 查找基线、CR-RC 和梯形成形，用 `analyze(operation="plugin", params=...)` 处理归档波形。无需启动 Analysis Studio。CR-RC 默认 0.5 µs，须提供可靠的采样间隔。梯形的上升和平顶长度按采样点指定。

## 接入智能体

[一次批准固定点列或范围扫描](CAEN_AutoDAQ/docs/drivers-v1/SCAN.md)，当前支持一个受管高压通道与 DT5740。点击红色急停、按 F12 或运行 `./LabFlow devices emergency-stop`。只允许本机人工确认解除。须在现场核实关断并保留独立硬件保护。

保持桌面开启，按[MCP 配置示例](CAEN_AutoDAQ/configs/mcp.example.json)填写路径。默认只读。先调用 `get_context`，再按需用 `get_capabilities` 查询操作。参阅[十个核心入口](CAEN_AutoDAQ/docs/CORE.md)、[授权与收尾](CAEN_AutoDAQ/docs/drivers-v1/ACTIONS.md)和[波形分析插件](CAEN_AutoDAQ/docs/drivers-v1/ANALYSIS.md)。旧客户端可继续使用 `--full` 或 `--portable`。

公开仓库不含厂商二进制文件、本机实物配置和实验数据。

[实验工作台](CAEN_AutoDAQ/README.md) · [驱动规范](CAEN_AutoDAQ/docs/drivers-v1/README.md) · [CAEN 接入](CAEN_AutoDAQ/docs/HARDWARE_INTEGRATION_GUIDE.md) · [Agent 交接](CAEN_AutoDAQ/docs/PLANNING.md) · [数据格式](CAEN_AutoDAQ/docs/STORAGE.md)

## 版权、许可与使用限制

Copyright 2026–2027 LabFlow contributors。除另有说明外，项目原创代码、文档和示意图使用 [Apache License 2.0](LICENSE)。LabFlow 独立开发，仪器名称仅用于说明兼容目标，未声称得到厂商认证或背书。第三方插件、SDK 和固件各自适用其许可。仓库不含厂商 SDK。连接实物前请核对现场验收和独立保护。

[版权声明](NOTICE) · [第三方许可](THIRD_PARTY_NOTICES.md) · [商标与示意图](TRADEMARKS.md) · [免责声明](DISCLAIMER.md) · [插件来源审查](CAEN_AutoDAQ/docs/drivers-v1/LICENSING.md)
