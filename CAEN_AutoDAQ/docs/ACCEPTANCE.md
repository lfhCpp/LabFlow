# 实机验收清单 / Hardware acceptance

**空白模板 · 尚未验收 / Blank template · pending.** 每台设备、每套固件及每个实验组合复制一份到实验目录。原始数据、序列号、地址和私人日志留在本地。仅对有证据的动作签字。

[冻结范围](RC1.md) · [逐型号控制范围](drivers-v1/CONTROLS.md) · [持续输出](drivers-v1/SUSTAINED.md) · [接线声明](drivers-v1/WIRING.md) · [交付报告](drivers-v1/DELIVERY.md)

## 现场记录 / Identification

| 项目 / Field | 填写 / Record |
|---|---|
| 操作者、复核人、日期与时区 / Operators and time | |
| LabFlow 标签与提交、操作系统、服务协议 / Build and OS | |
| 插件版本与哈希、依赖和 SDK / Driver and dependencies | |
| 型号、序列号、固件、连接方式、通道 / Device and channels | |
| 工程版本、接线照片、运行 ID、归档目录 / Wiring and run | |
| 手册版本与页码、现场规程、允许范围、停机条件 / References and limits | |
| 参考仪器、允许误差、等待上限及依据 / Reference and tolerances | |

先填写判据，禁止事后为通过而调整。每行记录通过、失败、未测或不适用及原因。任一必要项失败或未知即暂停该项，保留原记录，修复后另开复测记录。

## A · 每台设备 / Per device

- [ ] A1 核对现场规程、授权人、独立保护和现场停止手段。高压由合格人员按设备手册和实验室规程验收。无批准条件时仅做离线检查。软件停止和告警不能替代硬件保护。
- [ ] A2 关闭自动连接，先离线核对插件来源、信任、声明能力、实际端口和接线。明确连接本身及后台查询的副作用。仅在现场批准后连接。
- [ ] A3 从只读身份核对开始。比对铭牌、固件、序列号和原配置，保存快照。身份不明、固件未知或配置不符时不进入写入或采集。
- [ ] A4 检查 GUI、CLI 和 MCP 是否指向同一实物。按插件支持范围，比对面板与带时间戳的独立回读。无回读、过期或断线应显示未知，不得显示为零或已关断。
- [ ] A5 在未授权状态核对权限边界。逐项批准限定设备、通道、范围和时限的动作，保存前后快照、关键日志与独立核验。只读设备将写入标为不适用。
- [ ] A6 在经批准的无危险条件下核对取消、超时、通信中断、重新连接和交接。禁止通过带电拔线或制造故障测试。检查告警、未知状态、无盲目重放、重新核对身份和授权。不能安全验证时记未测。
- [ ] A7 现场按规程结束任务。分别核实采集停止、输出状态、关断回执和必要的独立确认。停止请求、任务结束和通信中断均不能证明输出已关。无法确认时停止自动操作并交现场人员处理。

## B · 按实验选择 / Select applicable experiments

| 编号 | 组合 | 通过依据 |
|---|---|---|
| B1 | 信号发生器 + 示波器 | 对照预先批准的频点、幅度定义、负载和误差。逐点核对通道、单位、读帧时间、实际测量及输出结束状态。保存波形和结果表 |
| B2 | 高压 + 探测器 + DAQ | 在现场批准范围内核对限值、设定与独立回读、监测时效和告警记录。只有满足预先约定的稳定条件后才接受对应采集。逐点关联时间、有效事件数、谱峰拟合及不确定度。无法验证稳定时该点不通过 |
| B3 | 多板独立 DAQ | 核对板号、逻辑通道和时基。保存后端时钟与触发状态、共同参考事件、偏移、漂移、丢失和重复计数，对照预先确定的时间窗及容差。只有画布声明时标未测 |
| B4 | 归档与 Agent 交接 | 用关闭后的归档复核来源、采样间隔、波形、有效计数和分析参数。用另一会话读取运行 ID、告警与待办，核对未重复执行。含映射时检查 Metadata/channel_map.json |

## C · 每个动作一行 / Evidence per action

| 编号、动作与时间 / Case | 判据 / Criterion | 命令回执 / Receipt | 设备回读 / Readback | 独立实测 / Reference | 证据路径 / Evidence | 结论、复核人 / Verdict |
|---|---|---|---|---|---|---|
| | | | | | | 未测 / Untested |

最终签字记录通过范围、禁用项、未测项、问题编号、复测条件、结束时实物状态与交接人。按型号、固件和动作更新[插件交付清单](drivers-v1/DELIVERY.md)，不可将一个通道的通过推广到整个系列。

## English field checklist

Copy this form locally per device, firmware and setup. Define limits and tolerances in advance. Mark each case pass, fail, untested or not applicable with reasons. Pause on missing evidence or failure and retain the original record.

- [ ] A1–A3 Confirm site authorization, independent protection, stop procedures, plugin trust, wiring and connection side effects. Qualified personnel handle HV under local procedures. Verify identity and capture the original configuration read-only before proceeding.
- [ ] A4–A5 Compare GUI, CLI and MCP bindings, timestamps and independent measurements. Check permissions and approve only scoped actions. Save before and after snapshots. Missing or stale data cannot confirm zero output.
- [ ] A6–A7 Check cancellation, loss of communication and recovery only under approved safe conditions. Never disconnect energized equipment to induce faults. Verify alerts, no blind retries, physical output state and final stop receipts independently.
- [ ] B1 Compare generator settings with scope frames against agreed limits. B2 Correlate confirmed stable HV readings with each acquisition, spectrum and fit uncertainty. B3 Require independent DAQ timing evidence, offsets, drift and missing or duplicate counts. B4 Reopen the archive and verify provenance, mapping and agent handoff without replay.
- [ ] C Sign off only the tested scope. Record exclusions, unresolved issues, retest conditions, final physical state and handoff owner. Keep private evidence outside Git.


## 受管偏压逐点调整 / Supervised bias acceptance · 23

- [ ] 逐型号记录序列号、固件、适用手册、硬件限压和独立关断。由具备资质的人员按实验室批准流程使用合适测试负载和独立测量设备，先确认 ON 改压与实际斜率。未完成前不接探测器。
- [ ] 核对首点、上调、下调和最终关断，记录实测斜率、稳定等待、两次采集间隔、关断回读和日志。验证超过原 15 秒行程及降压途中正常释放。确认 CAEN 的 PDWN 和状态位或 MHV-4 的显式 ON/OFF、工程单位和温补状态。
- [ ] 离线核对越界、过期点号、错误通道、取消和授权不足被拒绝。确认调压不延长会话，采集期间不调压，稳定后才可申请新采集。禁止人为制造带电故障。


## 协议 24 现场验收 / Scan and stop

- [ ] 现场人员在批准的测试条件下逐型号确认停止范围、响应延迟、实际输出及独立联锁。未实测不得标称硬件急停。禁止带电拔线或制造故障。
- [ ] 检查固定点列和范围两种授权。核对首点、限流、升降速率、回读、最大步长、次数和时限、实验目录关联以及越权拒绝。核对采集必须等待本点稳定。
- [ ] 在安全条件下分别验证正常撤权与软件急停。逐项记录采集终止、关断命令、端子测量和 OFF 回执。核对服务重启锁存和本机确认后无自动重启。未接管通道须独立检查。
