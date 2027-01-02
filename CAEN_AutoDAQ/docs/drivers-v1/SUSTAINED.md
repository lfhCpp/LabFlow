# 持续输出与异常反馈 / Maintained outputs · 24

[协议 24 · 联合扫描授权、软件急停与插件停止能力 / Scan grants and software stop](SCAN.md)

[通用探测器与通道保护 / Detector instances and bias guards](DETECTORS.md) · 高压写入须核对实际接线、探测器和实物限值。

设备自行维持输出。服务锁住该实物连接，插件负责回读、监督和关断。没有任务队列。采集卡可另行启动。每台设备一次只允许一个持续输出通道。不同实物的动作没有同步触发或精确时序保证。

## 操作者与 Agent

1. 在现场核对负载、极性、远程模式、限值、联锁、独立保护与关断手段。启用自动监测，核对序列号、固件与接线。先看 [型号限制](CONTROLS.md)。N1419、N1470、N1471 和有明确单位、开关状态及 RTC OFF 回复的 MHV-4 提供 hv_enable。N1410 和 N1471H 仍只读。DG1000Z 提供 signal_enable，核验设置及输出开关，实际波形须另测。AFG31000 仍仅支持 burst。
2. 断态设置。用 get_state 保存 cursor。通过监督桌面或 execute 发起动作，默认逐次确认，已批准的联合扫描按其范围执行。传 channel、seconds（2–3600 秒，开启前开始计时，含爬升）和 stable_s（1–120 秒且小于 seconds）。高压另传与预设一致的 voltage_v 和 current_ua。按手册和现场限值选择。升压、采集、关断需留足时间。首次有效读回只代表启动，任务返回不代表稳定或关断。
3. 从 get_state().devices[设备ID].output 核对本次 id、phase、values 与 remaining_s。用 wait_for_event 传 device、cursor、timeout_s（0–60）和 condition。每次保存返回的 cursor。只有 matched 为真且 id 相同才采用稳定或关断结论。高压要求正幅值、距设定不超过 0.5 V 且状态正常，连续达到 stable_s。等待超时不续期也不关断。
4. 稳定后按原权限独立启动采集。检查采集路径和运行标识，计数条件读取 DT5740 当前或最后一次采集的原始计数，不能代替有效事件筛选。先结束采集，再用 stop(operation="release_output", params={"device":"设备ID","output_id":"本次ID"}) 提前结束。监督权限下才可调用。请求受理后仍须等 off 回执。仅已声明 hv_adjust 的插件可按下节在同一次输出内改变目标偏压。其他情形必须先验证关断。所有输出禁止自动续期。

| condition | 作用 |
| --- | --- |
| `{"state":"stable","output_id":"本次ID"}` | 指定设备有新鲜回读且稳定 |
| `{"state":"off","output_id":"本次ID"}` | 本次输出已验证关断 |
| `{"state":"events","minimum":10000}` | DT5740 计数条件 |
| `{"state":"alert"}` | 等待告警，返回 reason=alert、matched=false |

任一设备的新告警优先打断等待，即使指定其他设备。返回首个告警，可能跳过普通事件。用原游标调用 get_history 补读。程序不主动唤醒离线 Agent。历史位于实验根目录 Monitoring/history.sqlite3。关键状态在桌面显示，授权与执行记录见动作目录 audit.jsonl。

```sh
./LabFlow devices summary
./LabFlow devices wait --device "$DEVICE" --cursor "$CURSOR" --seconds 30 --condition '{"state":"alert"}'
./LabFlow devices release-output "$DEVICE" "$OUTPUT_ID"
```

## 带电逐点调压 / Supervised bias steps

协议 24。仅限 N1419、N1470、N1471 和满足回读条件的 MHV-4。尚未实机验收。现场先确认具体固件支持在 ON 状态改设定值且遵守硬件斜率。禁止以探测器作为首次验证负载。未确认时沿用关断后设定的方式。N1410、N1471H 不开放写入。

1. 首点按上文使用 hv_enable，读取 output.id、step（从 0 开始）、target_v、values、remaining_s。target_v 是设定幅值，values.voltage_v 才是实测幅值。桌面选择“带电调压”时自动填入只读的通道、输出 ID 和当前序号。只有绑定至唯一探测器且已稳定的受管输出可用。手动面板开启的电源无法接管。
2. 停止采集并核实回执。保存事件游标。调用 execute，传当前节点、画布 revision、action=hv_adjust，params 仅传 channel、output_id、step（**当前**序号）、voltage_v（新目标正幅值，V）。不允许同值、换通道、改极性、改速率、改限流、改稳定时间、续期或排队。默认每点单独监督批准。已批准的联合扫描可按原授权逐点执行。拒绝确认不会改变原输出时限。不要把拒绝当作已关断。
3. 先查 get_state(task=true) 确认操作完成。写入并核对预设后，原 id 保持不变，step 增加 1，phase 回到 settling。使用 wait_for_event 指定原设备和条件 `{"state":"stable","output_id":"<id>","step":1}` 等待第二点。省略 step 只匹配首点。过期序号返回 step_changed。核对 matched、id、step、目标、实际回读和剩余时间后，按原权限重新申请采集。每次调整撤销独立的旧批量采集许可。联合授权保留已批准的剩余额度。调压期间禁止采集，电流漂移基线按点重新学习，过流和电压上限保护全程保留。
4. 提前结束或到期时按最后设定关断并验证 OFF 和近零读数。关断后保留最后预设，下次开启须重新审批。到期是开始请求关断的时刻，放电和确认还需要时间。调压命令失败、回读不符或超时不可重放，核对告警、现场输出和 audit.jsonl。不能确认关断时按现场应急程序处理。
5. 预计行程秒数为电压幅值差的绝对值除以对应方向的实际速率。等待上限取 20 秒与「预计行程乘 1.2 后向上取整再加 5 秒」的较大值。单程预计超过 3600 秒或剩余授权时间无法覆盖预计变压和稳定等待时拒绝。不会延长原授权。CAEN 开启要求 PDWN 回读 RAMP，禁止自动切换。N1470 按 0.2 V 步进，其余目前保守使用 0.1 V。只接受硬件可用的斜率，不模拟低于硬件下限的速度。

### Plugin contract

Declare hv_adjust with policy.lifecycle=adjust, effect=output, readback=verify, recovery=off and retry=never alongside hv_enable. Only the four required arguments channel (integer), voltage_v (number), output_id (text) and step (integer) are accepted. See [N1419](../../python/labflow/Instruments/n1419.instrument.json). Implement adjustment_plan(profile, approved_settings, measured_v, target_v, remaining_s, stable_s) as a pure bounds and timing check. Never perform I/O there. Fail closed for unknown limits, unsupported precision or insufficient time.

Within sustain, call guard.consume_adjustment(expected, live, apply) after guard.sample. Only the lease owner performs I/O. The callback apply(target_v) rechecks the live settings, deadline, cancellation and limits, issues exactly one setpoint write, verifies readback and returns the expected OFF snapshot and actual live snapshot. Keep all other settings fixed. Reset ramp timing after a successful change. Preserve the original output expiry, emergency release and final OFF checks. A verified setpoint is not proof of stability. Wait for the same output ID and next step before acquiring. Record every approval, before/after snapshot and failure. No physical acceptance is implied.

## 电流变化能说明什么

- 硬保护依据来自仪器故障位、已批准的限流值、现场限值和有效回读。受管高压达到限流、失稳或丢失可靠读回时，服务撤销采集授权、请求停止采集并尝试关闭对应输出。空闲监测发现异常只告警并阻止继续采集，不接管手动开启的电源。故障后核对现场、未确认操作和日志，再断开重连。
- 可选 warn_delta_ua 为绝对变化量，warn_seconds 为持续时间（1–120 秒，默认 5）。未设置变化量不判断漂移。仅在稳定后取首个覆盖该时长且至少五次读数的窗口中位数。相对基线的绝对偏差连续达到阈值才产生 current_warning，回到带内后才可再次提醒。查看 watch、baseline_ua、last_warning 和原始记录。每次输出重新学习。没有可信基线时不推断正常。
- 提醒不关断。源强、温度、负载和偏压都会影响电流。初始窗口本身也可能有异常。Agent 应结合实验阶段与历史记录报告证据，不能据此自行提高限流或屏蔽保护。短暂尖峰可能漏采。
- 软件保护受总线、进程和硬件响应限制。到期或释放会中止相关工作并请求关断。进程退出、链路故障或读回不明时输出可能仍在，须立即现场核对。禁止依赖 AI、软件计时或 GUI 作为唯一保护。

## 插件作者 / Driver contract

Declare policy.lifecycle=maintained, effect=output, readback=verify, recovery=off, retry=never, mandatory integer seconds and stable_s in seconds, and automatic readback with a bounded TTL. Omit lifecycle for a single action. Implement the ordinary approval snapshot, cleanup, verify and verify_off hooks plus:

- sustain(dev, p, action, params, folder, guard) checks the approved OFF preset and limits. Call guard.arm() once immediately before enabling. Never retry ON. Bound every I/O and check guard.wait or is_set between polls.
- Submit guard.sample(settings, stable, **values) with fresh readings, a Boolean stability check and finite numeric values in declared units. Use voltage_v and current_ua for HV. Implement check_limits(profile, settings) for board-wide checks where applicable. Return None or a dict containing reason and measured fields. Never treat absent data as zero.
- Call guard.trip(reason, **fields) on faults and raise. On release or expiry disable the controlled output, verify discharge, and return a small dict. Cleanup must also work on exceptions. Report unknown shutdown explicitly. Document cadence, stability, event fields, advisory limits, missed transients and manual recovery.

Wait with a fresh cursor. Cross-device alerts interrupt even filtered waits. Warnings are advisory and do not diagnose leakage. Review the equipment locally before resuming. No automatic renewal, unattended HV operation, hard real-time shutdown or wake-up of offline agents. Physical validation pending.
