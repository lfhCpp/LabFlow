# 一次授权的偏压扫描与软件急停 / Supervised bias scans and software stop

设备服务协议 24。仅限现场值守。当前只对一台 DT5740 和一台受支持电源的一个受管高压通道开放联合授权。N1419、N1470、N1471 或符合回读条件的 MHV-4 必须直接且唯一接入已填写保护参数的探测器。其他采集后端仍采用原有确认方式。未完成实机验收。

## 操作者

1. 现场核对负载、接地、极性、布线、独立限压限流、联锁、供电恢复行为和安全关断手段。先用经批准的测试负载验收。按[驱动限制](CONTROLS.md)完成设备绑定、固件核对与监测。断态确认硬件限流、斜率和关断模式。设置 DT5740，建立运行记录，开启监督模式。
2. 让 Agent 提交扫描计划。弹窗中核对运行、设备、通道、原始配置、探测器限制、首点、扫描区间或有序点列、采集和时间预算。范围授权允许在区间内改变方向和提前结束。步长约束适用于相邻偏压点，首次上电和最终关断使用硬件斜率。批准后只在本次范围内免逐次确认。
3. 实验任务面板显示已下发点数和剩余额度。下发并不代表稳定。正常提前结束用“撤销授权”或“暂停”，这也请求停止本次采集、释放本次受管偏压。重新申请须先等待已验证关断。禁止在输出期间扩大授权。任何申请均不能突破探测器、设备和驱动限制。

## Agent / MCP

- 先查 get_context、get_capabilities(topic="authorization")、两台设备的动作和 emergency_stop 声明。只使用现场确认的参数。record(operation="authorize", params=...) 传当前 run_id、revision、limits。桌面保管令牌，不写入工程。服务重启不恢复授权。
- limits 必填 minutes（1–120）、seconds（每次采集上限，1–3600 秒）、starts（1–100）、targets（累计原始目标事件，1–10000000），可选 raw_mib。最后一包可能超过目标。联合扫描期间不能同时授权阈值写入。只读分析数据继续由 Agent 按需处理。
- limits.scan 必填 node（电源画布节点 ID）、channel、current_ua（匹配现场硬件限流）、stable_s、output_s（单次高压授权含升压，不超过总时限，最长 3600 秒），可选 idle_s（等待下一步动作，10–600 秒，默认 120）。二选一传 points（1–100 个正幅值，V，按给定顺序）或 first_v、min_v、max_v、max_step_v、max_points（1–100）。不得混用。电压幅值与极性分开。禁止自行推定限值。
- 断态预设不同可执行一次 hv_voltage，参数为 channel 和首点 value。hv_enable 必须精确传 channel、voltage_v（首点）、current_ua、stable_s 和 seconds=output_s。只允许一次开启。服务在人工审核前后读取配置，开启前再核对设定、原通道与画布。输出动作异步提交，先用 get_state(task=true) 核对结果。
- 按[逐点协议](SUSTAINED.md)等待同一 output_id 和正确的 step 稳定。用 execute 调用 DT5740 节点的 start，显式传 seconds、target_events。必须确认采集结束，核对路径和告警后再调压。可在预算内补采。用尽次数或目标额度且最后一次采集结束后，服务请求释放本次受管输出。hv_adjust 提交当前点号和新目标，调压后等待下一点，不能提前采集。每次采集目录的 experiment.json 含 bias_point，运行目录 scan.jsonl 记录授权、尝试和采集路径，写入结果另查动作目录 audit.jsonl。
- 最后用 stop(operation="release_output", params=...) 并核对同一输出的 off 回执。也可 record(operation="revoke")。遇到越界、超时、读回不符或失联，停止推进并报告，不能重放。需要调整范围时结束原授权，现场复核后提交新计划。拒绝越界并不证明已关断。
- get_state() 返回 scan、emergency、各通道输出和告警。桌面每秒向服务报到，连续 10 秒失联撤权。Agent 没有独立常驻心跳，靠操作空闲时限兜底。受管输出等待稳定及正在采集期间不计空闲，始终受总时限和输出期限限制。暂停、撤权、采集故障、关键告警或会话中断时请求停止。普通电流漂移提醒仍需人工判断。

## 软件急停

主窗口红色“急停”或窗口内 F12 立即发出请求。也可以在相同 Ubuntu 用户和运行环境用 `./LabFlow devices emergency-stop`，不经过 Agent 或桌面任务队列。正常停止采集只停当前采集。软件急停是全服务动作，会影响其他工程的受管任务。

服务锁存、撤销授权、通知各连接持有者执行已有取消和清理逻辑，禁止新的开启、调压、采集和配置写入。锁存保存在 ~/LabFlow/DeviceSafety/Emergency.lock。核对设备列表、状态回执、真实输出和告警。pending、stopping、unknown 和失联均不能视为已关断。写盘失败时须现场处理，不保证重启后仍锁存。独立软件、其他服务实例、面板手动开启的输出和未接管通道没有自动关断保证。

任务结束且无未处置异常后，点“解除急停”，在服务发起的本机窗口确认一次。未确认、无图形会话、任务未停或回读未知均保持锁存。再次按急停会使旧确认失效。解除只允许后续重新授权，不恢复输出、采集或旧计划。MCP 和 CLI 没有解除操作。本机同权限任意代码、GUI 自动化和直接访问串口不属于这条 API 权限边界。

软件只能请求停止。通信、操作系统、进程和仪器均可能失效，高压下降和放电需要时间。现场必须具备独立于电脑的保护和关断手段。

## 插件交付

新 adapter=plugin 的型号文件必须声明 emergency_stop。未修改的内置版本按摘要迁移。自定义文件须由维护者核实后自行声明并重新审查，不能只复制一个枚举值。

| 值 | 受管动作的实际含义 | 当前插件 |
|---|---|---|
| ramp_off | 取消持有并请求按设备斜率关断，核对 OFF 及近零读数 | N1419、N1470、N1471、MHV-4 |
| stop_capture | 请求终止采集，检查停止或解除武装回执 | DT5740 和已接入的 Dig2 Scope |
| output_off | 结束受管输出并检查输出状态，已经发出的脉冲无法撤回 | DG1000Z、AFG31000 限时突发 |
| cancel_task | 仅取消当前软件任务，不能保证仪器停止自由运行 | 示波器 |
| none | 无受管停止动作 | 只读电源、N1081B 等 |

声明本身不产生设备命令。所有受管插件必须在每次写入、开始和触发前检查取消，限制阻塞时间，在 finally 中通过原连接执行清理，核对实际回读并报告失败。不得从急停线程并发操作同一串口。涉及输出时实现 cleanup、verify_off 和原有受控生命周期。可扫描的高压驱动另实现纯函数 scan_settings(profile, snapshot, first_v)，核对断态、模式和速率，只替换首点预设，返回开启前期望快照。禁止在该函数执行 I/O。交付时分开汇报支持的实际动作、不可停止部分、超时、故障处理和实测范围。

## English

Protocol 24 binds one supported HV output, one protected detector and one DT5740 to a volatile run grant. The operator reviews limits.scan once. Use either ordered points or first_v, min_v, max_v, max_step_v and max_points. Shared fields are node, channel, current_ua, stable_s, output_s and optional idle_s. Fixed DAQ settings, capture count, raw event targets and expiry remain enforced. Allow one optional first preset and one enable. Stop acquisition before adjusting. Wait for fresh matching output ID and step before each acquisition. Revoke and verify OFF before requesting a new scope. A lost desktop heartbeat expires after ten seconds. Idle and absolute deadlines bound a missing agent.

Use the desktop stop button, F12 or `./LabFlow devices emergency-stop`. The service cancels managed jobs and latches across restart. Check actual readback. Only a local operator confirmation clears the latch. Reset never resumes work. Declare emergency_stop for every new plugin. Use ramp_off, stop_capture, output_off, cancel_task or none. Implement bounded cancellation, cleanup and verified recovery on the owning connection. Unmanaged outputs, communication failure and arbitrary local code are outside this guarantee. Independent hardware protection and attended acceptance remain mandatory.
