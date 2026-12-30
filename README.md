# LabFlow

Ubuntu 实验工作台，提供接线画布、设备共享、任务记录和 MCP 接口。实验人员或外部 Agent 规划实验。WaveDAQ 负责采集，Analysis Studio 负责离线分析。

## Ubuntu 快速启动

已有 LabFlow 环境时，在仓库根目录运行 `./LabFlow`。首次安装需要 Python 3.11 以上及 venv，推荐 Ubuntu 24.04 桌面版。

```bash
git clone https://github.com/lfhCpp/LabFlow.git
cd LabFlow
./LabFlow --install
./LabFlow
```

若缺少系统组件，可先执行 `sudo apt install python3-venv libxcb-cursor0 libgl1 fonts-noto-cjk`。安装程序只安装 Python 依赖与应用。默认复用 `~/.local/share/caen-autodaq/venv`，可用 AUTODAQ_HOME 自定义环境路径。启动后选择可见的实验根目录。建议放在代码目录之外。

| 命令 | 用途 |
| --- | --- |
| `./LabFlow` | 打开实验画布 |
| `./LabFlow CAEN_AutoDAQ/configs/wiring.example.json` | 打开接线示例 |
| `./LabFlow connections` | 打开连接管理器 |
| `./LabFlow wavedaq` | 独立采集窗口 |
| `./LabFlow studio` | 离线分析 |
| `./LabFlow mcp --portable` | 为 MCP 客户端启动 stdio 服务 |
| `./LabFlow agent agent_handoff` | 读取正在运行的桌面工作台的交接信息 |
| `./LabFlow --help` | 查看命令行选项 |

## 连接仪器与 Agent

打开画布或使用离线分析不需要厂商 SDK。CAEN 实物接入另需安装官方 Linux SDK、准备开发环境并编译扩展。仓库不包含厂商库、用户连接配置和实测数据。默认 MCP 权限为只读。使用硬件前请先核实设备、接线和权限。

- [实验工作台](CAEN_AutoDAQ/README.md) · [CAEN 接入](CAEN_AutoDAQ/docs/HARDWARE_INTEGRATION_GUIDE.md) · [驱动规范](CAEN_AutoDAQ/docs/drivers-v1/README.md)
- [Agent 接入与交接](CAEN_AutoDAQ/docs/PLANNING.md) · [上下文](CAEN_AutoDAQ/docs/CONTEXT.md) · [存储](CAEN_AutoDAQ/docs/STORAGE.md)
