# LabFlow 1.0 RC1 · 核心架构冻结 / Core freeze

Git `v1.0.0-rc.1` · Python `1.0.0rc1` · [设备服务](DEVICES.md) 21 · [插件规范](drivers-v1/README.md) v1 · [精简 MCP](CORE.md) 10 tools

候选版供现场验收。当前[离线记录](DEVELOPMENT_REPORT.md)不代表任何型号已通过[实机验收](ACCEPTANCE.md)。本页定义维护约定，不在运行时锁定用户或插件。

## 冻结范围

| 边界 | RC1 约定 |
|---|---|
| 桌面 | 画布、实验根目录、插件、授权、状态和操作记录。保留旧工程、绑定和逐线映射的含义 |
| 设备服务 | GUI、CLI、MCP 共用连接、设备级互斥、监测与回执。保持协议 21 和既有权限语义 |
| 插件 | 内置和导入共用加载器。型号、实物配置、驱动、示意图分别维护。保留 v1 必填字段、单位和动作副作用语义 |
| Agent | 默认只读，保留精简工具名、参数语义、分页与游标。由外部 Agent 规划和决策 |
| 采集和分析 | 数据归档保留来源、时基、通道和运行关系。同步声明不能证明锁定、共触发或事件对齐，执行与验证由独立 DAQ 负责 |

## 维护与发布

- RC 期间核心只接收缺陷、安全、兼容性修复和测试、文档。新型号、协议、示意和算法从插件扩展。新调度器、内置聊天和采集引擎不进入核心。
- 修改前说明受影响的接口、旧工程和权限，提供回归证据。破坏兼容的变更另行评审、升级相应协议并提供迁移和回退说明，不覆盖已发布标签。
- 升级前结束任务，现场确认输出状态，断开连接，备份实验根目录和本机配置。切换版本后运行 `./LabFlow --install`，重启空闲设备服务、桌面与 MCP。用工程副本核对驱动信任、绑定及历史记录。回退时使用原版本及原始备份，重新核实现场状态。
- 正式版评审逐项核对[验收清单](ACCEPTANCE.md)。发布范围内的控制和停止路径须有可追溯的现场证据。未测项目明确列为待验证，缩小支持范围或继续候选阶段。未解决的越权、错误设备写入、停止误报、数据错配阻断相关功能发布。

## English

RC1 is for supervised evaluation. The freeze is a maintenance policy. It preserves existing projects, model and device separation, the shared service, permissions, compact MCP semantics and archive provenance. External agents plan experiments. Independent DAQ backends execute and verify synchronization.

Limit core changes to fixes, tests and documentation. Extend models, protocols, panels and analysis via plugins. Review breaking changes separately with versioning, migration and rollback. Keep release tags immutable. Before upgrading, finish work, verify physical outputs, disconnect and back up the workspace. Install the selected revision with `./LabFlow --install`, restart idle services and clients and verify a copy. Roll back using the prior version and backup.

Review field evidence for each claimed capability. Keep untested combinations explicitly pending. Block affected releases on unauthorized actions, wrong-device writes, false stop confirmations or mismatched data.
