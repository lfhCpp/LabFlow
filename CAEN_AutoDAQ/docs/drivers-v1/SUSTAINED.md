# 持续输出与异常反馈 / Maintained outputs · 22

[通用探测器与通道保护 / Detector instances and bias guards](DETECTORS.md) · 高压写入须核对实际接线、探测器和实物限值。

设备自行维持输出。服务锁住该实物连接，插件负责回读、监督和关断。没有任务队列。采集卡可另行启动。每台设备一次只允许一个持续输出通道。不同实物的动作没有同步触发或精确时序保证。

## 操作者与 Agent

1. 在现场核对负载、极性、远程模式、限值、联锁、独立保护与关断手段。启用自动监测，核对序列号、固件与接线。先看 [型号限制](CONTROLS.md)。N1419、N1470、N1471 和有明确单位、开关状态及 RTC OFF 回复的 MHV-4 提供 hv_enable。N1410 和 N1471H 仍只读。DG1000Z 提供 signal_enable，核验设置及输出开关，实际波形须另测。AFG31000 仍仅支持 burst。
2. 断态设置。用 get_state 保存 cursor。通过监督桌面或 execute 发起动作，现场逐次确认。传 channel、seconds（2–3600 秒，开启前开始计时，含爬升）和 stable_s（1–120 秒且小于 seconds）。高压另传与预设一致的 voltage_v 和 current_ua。按手册和现场限值选择。升压、采集、关断需留足时间。首次有效读回只代表启动，任务返回不代表稳定或关断。
3. 从 get_state().devices[设备ID].output 核对本次 id、phase、values 与 remaining_s。用 wait_for_event 传 device、cursor、timeout_s（0–60）和 condition。每次保存返回的 cursor。只有 matched 为真且 id 相同才采用稳定或关断结论。高压要求正幅值、距设定不超过 0.5 V 且状态正常，连续达到 stable_s。等待超时不续期也不关断。
4. 稳定后按原权限独立启动采集。检查采集路径和运行标识，计数条件读取 DT5740 当前或最后一次采集的原始计数，不能代替有效事件筛选。先结束采集，再用 stop(operation="release_output", params={"device":"设备ID","output_id":"本次ID"}) 提前结束。监督权限下才可调用。请求受理后仍须等 off 回执。更换电压点必须先确认关断，禁止自动续期和带电改压。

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
