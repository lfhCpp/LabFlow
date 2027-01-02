# 仪器动作与运行授权 / Action contracts

[协议 24 · 联合扫描授权、软件急停与插件停止能力 / Scan grants and software stop](SCAN.md)

[通用探测器与通道保护 / Detector instances and bias guards](DETECTORS.md) · 高压写入须核对实际接线、探测器和实物限值。

[仪器检索、实验范围与返回预算 / Catalog and scope](CATALOG.md)

[持续输出、条件等待和电流告警 / Maintained outputs and alerts](SUSTAINED.md)

新增或修改插件后，按[插件交付清单 / Required capability report](DELIVERY.md)向用户报告可读、可控制、缺失功能与实测范围。

设备服务协议 24 · [型号 Schema](instrument.schema.json) · [示例](examples/ds1054z_read.instrument.json) · [驱动入口](README.md) · [精简 MCP](../CORE.md)

[控制与验收清单](CONTROLS.md) · 控制动作使用独立验证快照。跨通道操作必须显式标明影响范围。

受管高压的 hv_adjust 使用 lifecycle=adjust，沿用逐次审批或已批准的联合扫描范围。它沿用原会话的互斥、到期和关断验证。禁止通过单次 configure 绕开输出保护。详见[持续输出协议](SUSTAINED.md)。

## 给生成插件的 AI

先查准确型号、固件和选件的官方编程手册，列出命令副作用、范围、单位、完成条件、失败处理、恢复步骤和来源页码。不能验证的写动作不要发布。监测能力按 [MONITORING.md](MONITORING.md) 单独声明。SOUR 设置、端子实测和操作员填写的值必须分开。没有实物回读时不能把命令成功、缓存刷新或设定值当成实测。

型号文件 operations 下每个自定义动作可以带 policy。新插件应显式填写，旧插件省略时仍保留逐次确认和快照。示例如下。

```json
{
  "label": "读取传输设置",
  "parameters": [],
  "policy": {
    "effect": "read",
    "conditions": "已核对身份，当前无传输任务",
    "settling_s": null,
    "readback": "snapshot",
    "recovery": "retain",
    "retry": "never"
  }
}
```

| 字段 | 约定 |
| --- | --- |
| effect | read 查询、capture 采集、configure 修改设置、output 输出。configure 和 output 要求 verify，数值参数须有上下界和单位，不允许自由文本参数 |
| conditions | 用简短文本说明接线、负载、触发、固件及现场条件。脚本负责执行可检查的前置条件，操作者确认现场条件。文本本身不执行 |
| settling_s | 0 到 300 秒。verify 模式在执行返回后、验证前等待，可取消。null 表示未约定固定延时。需要稳定判据时由驱动在有界时间内验证 |
| readback | snapshot 只保存前后状态。verify 调用专门的验证钩子。unavailable 明示结果无法核实，不能用于配置或输出。即使结果不可读，通用执行路径仍要求可核对的非空设备状态快照 |
| recovery | retain 保留末次配置。restore 要求清理后状态等于初始快照。off 要求确认输出已关。manual 需现场处理。output 必须使用 off |
| retry | 只允许 never。超时或断线先核对设备与记录，不重放命令 |

脚本接口沿用 [PLUGINS.md](PLUGINS.md)。settings(dev,p,info) 应返回可稳定比较的配置快照。连续变化的仪表值另放 telemetry。execute(dev,p,action,params,folder,cancel) 只操作本次审核的目标，按需保存原始数据并返回小型 JSON。verify(action, params, before, observed) 比较目标、实际值、单位及容差，严格返回 True。cleanup(dev,p,action) 在成功、失败或取消时均应能安全调用，restore 与 off 必须提供。需要恢复的配置由驱动在修改前保存。verify_off(action, after) 必须明确返回 True。任何核验失败保留待核对记录。操作日志在本次动作目录 audit.jsonl。

连接设备只加载已信任脚本。policy 无法提高权限，也无法沙箱隔离 Python。审核者必须检查脚本是否符合声明。标准接口的动作由驱动现有校验执行，能力查询中的 contract 显示实际策略。遇到 driver_defined 或 unknown 应继续核查，不能推断可自动恢复。

## 有限授权

通过 get_capabilities(topic="authorization") 查看结构。监督模式下，record(operation="authorize", params=...) 可请操作者确认以下字段。参数必须来自当前实验，范围由操作者核实。这里仅列结构，不提供可直接下发的阈值。

- run_id、revision 对应 get_context 的 active_run_id 和 revision。必须绑定唯一受支持的 DT5740 连接。
- limits.minutes 为有效分钟，seconds 为单次上限，starts 为最多启动次数，targets 为累计申请的原始事件数。每次 start 都要明确 seconds 和 target_events。
- 可选 limits.raw_mib 限制本授权累计 SDK 原始包字节数。完整包读完再停止，可能超出一个包。它不限制解码文件大小或整个磁盘。目标数也可能因完整包读出而超出。有效事件另作分析。
- 可选 limits.threshold 指定单个 group、minimum、maximum 和 writes。只有标准波形固件且能读到原始阈值时才可批准。每次 configure 复核运行、配置、授权和序列号，写后读回整个配置。遗漏 threshold 表示没有写入授权。
- local GUI 授权按钮保留原有固定配置采集。AI 可提交有限阈值方案，授权只在现场确认后生效。授权之外的操作不自动降级重试。暂停、撤销、超时、连接变化或执行异常后重新核对。单独的采集授权调用 record(operation="revoke") 不会停止已经启动的采集，如需停止使用 stop。
- 结束时保留最后一次核实的阈值。若需恢复，请在授权内预留一次写入且原值须在范围内，否则单独请求确认。不要在失联后自动写回。联合扫描使用 limits.scan，撤销会请求停止采集和受管高压。信号输出、任意波上传及其他插件动作沿用各自的人工确认。

## English summary

Declare effect, conditions, readback, settling_s, recovery and retry in operations.<name>.policy. Validate writes through verify and verify_off as applicable. Record physical prerequisites and units. Conditions are descriptive and must be enforced in the driver or checked on site. A reviewed DT5740 run may include a bounded threshold group and a cumulative raw packet budget. Raw counts differ from accepted events. Revoking a capture-only grant prevents future use. Revoking a joint scan also requests capture stop and HV release. No plugin can grant itself permission.
