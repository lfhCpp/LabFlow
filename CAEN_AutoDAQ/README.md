# LabFlow 1.0 RC1 · Linux 自动化实验工作台

[冻结范围](docs/RC1.md) · [实机验收](docs/ACCEPTANCE.md) · [English guide](../README.md) · [中文快速启动](../README.zh-CN.md) · 在「视图 → Language / 语言」中切换语言，重启生效。

[Agent 接入与交接](docs/PLANNING.md) · 由 Codex 或其他 Agent 规划。LabFlow 负责呈现、确认与记录。任务面板的「… → 实验交接摘要」显示当前条件和待办。

可选[预先约定研究验收与换机复算](docs/RESEARCH_RUN.md) · [设备异常核对](docs/DEVICES.md)

[信号路径与现场核对](docs/CONTEXT.md) · [科研工作流与运行复核](docs/RESEARCH_RUN.md) · [实验任务与 Codex 长期会话](docs/TASKS.md) · [查看交接摘要](docs/handoff.png)

[设备连接、共享服务与 CLI](docs/DEVICES.md) · [04 驱动生成规范](docs/drivers-v1/README.md)

[实时发现、Codex 驱动、软件节点与照片接线](docs/LIVE.md)

连接管理支持只填 IP 或 IP:端口。可请 Codex 代填、请求识别和导入型号，实物访问需现场确认。可为已核实的网口设备逐台勾选启动自动连接。

首次启动选择实验根目录。将一个型号的 JSON 放入 Instruments，双击节点打开自动面板。橙色接线仅作警告。Codex 通过 MCP 读取上下文并发起运行。其余规范见 [01 仪器文件](docs/instrument-v1/README.md)、[02 实验上下文](docs/CONTEXT.md)、[03 实验记录](docs/RUN_RECORD.md)。

LabFlow 管理画布、插件与 MCP 服务，实验决策交给外部智能体。设备服务独立采集，画布与 WaveDAQ 共用会话。可按需打开 WaveDAQ 或 Analysis Studio。Agent 能直接调用[波形分析插件](docs/drivers-v1/ANALYSIS.md)。

```bash
bash scripts/labflow gui
bash scripts/wavedaq
bash scripts/analysis-studio
```

**[实验画布与 MCP 操作指南](docs/CANVAS.md)**　启动后从仪器库拖放模块并接线。用 `bash scripts/labflow gui configs/wiring.example.json` 打开前放测试草图。



**CR–RC 成形现在默认用 0.5 μs。** 每级 RC 时间常数为 τ，CR 默认跟随，PZ 默认关闭。可从波形时间轴、归档时基或手填的有效采样率换算。参见 [μs 使用说明与历史复算](docs/SHAPING_US.md)。

将真实波形、实验协议、参数选择、冻结复验和结果审计串成同一工作流。CAEN DT5740 系列、Tektronix MDO 和 AFG 是设备适配器。CR(PZ)–RCᵐ、梯形和前沿测量可直接用于任意来源的 NumPy 波形。**已在 Linux 上编译厂商 SDK 扩展，在历史实测记录上完成两段各 10,000 条有效事件验证。实机操作待验收。** 启动不打开设备。



先看[验证结果与交付说明](docs/WORKFLOW_PROGRESS.md)、[实验协议与运行方式](docs/EXPERIMENTS.md)和[桌面工作台](docs/WORKBENCH.md)。可从“离线实验”直接载入文件计划或复核已生成的实验目录。“单波形”接受 CSV、普通 HDF5 和本项目的归档。

```bash
bash scripts/labflow gui
bash scripts/labflow campaign configs/lu-campaign.json
# 已核对路径和协议后，以下命令读取本机历史 ROOT 并写入新的结果目录
bash scripts/labflow campaign configs/lu-campaign.json --execute
```

实验计划预览仅检查结构和参数。命令行、工作台与 MCP 共用研究协议。离线工具可独立运行。监督模式涉及的硬件确认和限制见 [CAEN 接入](docs/HARDWARE_INTEGRATION_GUIDE.md)、[会话边界](docs/SESSION_SAFETY.md)和 [Tektronix 接入](docs/TEK_LINUX.md)。原有 `autodaq` 启动器继续可用。

## Ubuntu 启动

仓库根目录可直接运行 `./LabFlow`，首次安装用 `./LabFlow --install`。以下开发命令在 CAEN_AutoDAQ 目录执行。

在项目根目录运行。脚本会使用用户目录下已配置的 Python 和 SDK。以下命令不连接仪器。

```bash
cd CAEN_AutoDAQ
bash scripts/autodaq versions
bash scripts/autodaq gui
```

打开本机已导入的历史记录，或独立执行离线分析。分析输出按时间新建目录，不会修改源文件。

```bash
H5=/path/to/experiment.h5
bash scripts/autodaq gui "$H5"
bash scripts/autodaq verify "$H5"
bash scripts/autodaq analyze "$H5" --params "$(cat configs/analysis.json)"
bash scripts/autodaq scan "$H5" --params "$(cat configs/scan.json)"
bash scripts/autodaq analyze "$H5" --params '{"trace":"energy","roi":[3650,4800],"bins":56,"flags_zero":true}'
```

两份配置只适用于这份历史记录。其他数据应重新核对采样率、极性、基线区间、通道和 ROI。需要导入自己的 CoMPASS 文件时，选择 Analysis Studio 顶部“导入 ROOT”，或使用下列命令。

```bash
bash scripts/autodaq import-root /path/to/Data.root --limit 4096
bash scripts/autodaq inspect /path/to/experiment.h5
bash scripts/autodaq batch /path/to/run1.h5 /path/to/run2.h5 --params '{"trace":"samples","channel":0}'
bash scripts/autodaq verify /path/to/experiment.h5 --recover-to /new/path/recovered.h5
```

## 在其他 Linux 机器安装

1. 使用带开发头文件的 Python 3.12、GCC、libusb 和 Qt 运行依赖。Ubuntu 桌面需 libxcb-cursor0 等 XCB 运行库。无界面工作站仅执行离线 CLI 时无需显示服务。
2. 使用官方 x86_64 SDK 安装 CAENVME、CAENComm、CAENDigitizer 的头文件和库，或按 [SDK 审计](docs/caen_sdk_audit.md) 放进用户目录。仅分析不要求任何厂商库。
3. 在项目目录执行下面的命令。Python 和 C++ 扩展分开构建，避免离线环境被 SDK 依赖阻断。

```bash
D="$HOME/.local/share/caen-autodaq"
python3.12 -m venv "$D/venv"
source scripts/env.sh
python -m pip install -r configs/requirements-linux.lock
bash scripts/build.sh
bash scripts/autodaq gui
```

Python API 示例在激活上述环境后运行。

```python
from caen_autodaq.storage import inspect
from caen_autodaq.analysis import analyze
from caen_autodaq.experiments import Session
s = Session()
print(s.status())
# 使用自己的真实文件路径
print(inspect("experiment.h5"))
print(analyze("experiment.h5", trace="samples", channel=0, pre=128))
```

底层 C++ 模块是内部实现，请通过 Session 操作。MCP 为 stdio，启动命令是 `bash scripts/labflow mcp`。默认硬件只读。桌面和 MCP 共用 CAEN 会话。详见[验证与复现](docs/REPRODUCIBILITY.md)。

## 资料

- [Linux 环境](docs/linux_environment.md) · [硬件与固件审计](docs/hardware_firmware_audit.md) · [SDK 审计](docs/caen_sdk_audit.md)
- [分析算法](docs/ANALYSIS_ALGORITHMS.md) · [CoMPASS 功能边界](docs/compass_capability_comparison.md) · [对比与验证](docs/COMPASS_COMPARISON.md)
- 自行编译的源码包不含厂商二进制、用户实验波形、历史 Run 和虚拟环境。
