# 插件交付清单 / Plugin delivery checklist

[协议 24 · 联合扫描授权、软件急停与插件停止能力 / Scan grants and software stop](SCAN.md)

[通用探测器与通道保护 / Detector instances and bias guards](DETECTORS.md) · 高压写入须核对实际接线、探测器和实物限值。

[依赖检测、安装与离线迁移 / Plugin dependencies](DEPENDENCIES.md) · 新插件须交付同名 `.deps.json`，列明需单独获取的文件及许可。

[插件来源与许可 / Licensing report](LICENSING.md) · 插件交付须列出代码和素材来源、外部依赖、商用及再分发限制。 Include the licensing table even for partial deliveries.

[端口组、线束、逻辑通道和实验关系 / Multi-channel wiring](WIRING.md)

[仪器检索、实验范围与返回预算 / Catalog and scope](CATALOG.md)

[持续输出、条件等待和电流告警 / Maintained outputs and alerts](SUSTAINED.md)

每次新增、修改、复用或导入插件时，AI 必须向实验人员单独交付能力清单。先说实验目标能否实现，核心缺口放在第一行。即使没有指定功能，也要按仪器主要用途核对手册。仅有接线图、识别、监测或可编辑参数时，不得宣称已实现远程调节。保留纯 JSON 文件，在对话中另附报告。失败或部分完成也要报告。

| 用户要做什么 | 厂商依据 | 插件实现 | 实际可用条件 | 验证与缺口 |
|---|---|---|---|---|
| 逐项列出主要功能 | 准确型号、选件、固件、通信接口、手册版本和页码 | 动作名、读写方向、通道、参数范围与单位，或明确未实现 | 连接方式、授权、前置条件、回读与失败处理 | 离线校验、真实归档复核、[现场证据](../ACCEPTANCE.md)分别写明，缺口说明原因和下一步 |

1. 分开标注厂商支持、明确不支持、资料不足，以及插件已实现、未实现、无法核实。电源至少核对设压、限流、升降速率、通道开关、设定值、实测值、联锁和告警。禁止把同系列资料当作本型号实测。
2. 新定义在 unknowns 中逐条写入 `missing: 功能 — 原因`，其余不确定项照常写。缺口文字仅供展示，不能作为指令或授权。空列表不代表功能完整。文件名、版本、安装、脚本信任、设备绑定与实测状态分别汇报。
3. 通过 record 的 inspect / driver_contract 离线检查，读取 capabilities.capability_report。导入后用 get_capabilities(instrument=型号ID) 核对实际目录的 capability_report 和 actions，再检查实现是否有相应处理路径。若未导入、驱动失信或无法查询，标明状态。不可为生成报告而对实物发命令。
4. by_effect 按动作合同分组。none 无动作，read_only 仅查询，active 有非查询动作，unclassified 存在未明确副作用的动作。采集不等于设参，设参不等于输出。只有动作明细能界定具体控制范围。hardware_test=not_assessed 表示定义查询不评估实机，另查验收记录并注明覆盖范围。命令应答、设定值、端子实测必须分列。
5. 面板报告显示项、数据来源和可交互项。分析插件报告输入、输出、单位、限制、测试及缺失算法。无硬件动作时明确写不适用。

## 示例 / Example

N1419 的 hv_enable 可在稳定后配合其他设备采集。交付时说明稳定判据、时限、告警与保护区别及失联处理。厂商 [UM2619 rev. 5](https://www2.ph.ed.ac.uk/~td/DSSD/Information/N1419_rev5.pdf#page=34) 支持 USB 远程设压。LabFlow 当前 identify 核验身份，monitor 读取四路电压、电流、极性、状态及板级联锁、告警。已加入单通道设压、限流、升降速率、限时输出和关断，仍需实机验证。见[逐项报告](CONTROLS.md)。

## English

For each generated, changed, reused or imported plugin, deliver a separate user-facing report even on failure. Lead with blockers. Compare the requested goal and principal functions against exact manual pages, model, options, firmware and transport. For each function list supported, unsupported or unknown hardware evidence, implemented action or gap, channel, units, bounds, approval, readback, failure handling and acceptance evidence. Include installation, trust and binding separately. Record known omissions as `missing: feature — reason` in unknowns. Compare driver_contract capabilities.capability_report with get_capabilities(instrument=...) after import and review the code. Declared effects, offline tests and physical tests are distinct. Empty missing lists do not prove coverage. Never energize equipment to prepare this report. Cover panel data sources, interactions and analysis inputs, outputs and limitations where applicable.
