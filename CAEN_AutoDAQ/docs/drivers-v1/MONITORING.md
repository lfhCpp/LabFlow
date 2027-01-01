# LabFlow 设备监测接入规范 v1 / Monitoring contract

[仪器检索、实验范围与返回预算 / Catalog and scope](CATALOG.md)

[持续输出、条件等待和电流告警 / Maintained outputs and alerts](SUSTAINED.md)

新增或修改插件后，按[插件交付清单 / Required capability report](DELIVERY.md)向用户报告可读、可控制、缺失功能与实测范围。

设备服务协议 18 · [型号 Schema](instrument.schema.json) · [实物 Schema](device.schema.json) · [显示协议](PANELS.md) · [N1419](../../python/labflow/Instruments/n1419.instrument.json) · [MHV-4](../../python/labflow/Instruments/mhv4.instrument.json)

## 给接入新仪器的 AI

1. 先列证据。记录完整型号、选件、固件、传输方式、手册版本、页码、命令、返回类型、单位和最大查询频率。逐项核对身份、量程、通道编号、极性、读清零行为、触发副作用、面板锁定和共享总线限制。把无法确认的项目写入 unknowns。
2. 从下表选择最保守的可用模式。单次查询成功不能证明适合后台重复执行。读操作若会启动测量、清除事件寄存器、改变输出、阻塞采集或需要现场判断，禁止放入自动监测。手动操作也必须满足原有授权和记录要求。
3. 型号能力放在 Instruments/<id>.instrument.json 的可选 monitor 中，通信实现放在 Drivers/<driver>.py。地址、序列号、超时和 auto_monitor 属于 Devices/<device>.device.json。面板文件只消费缓存，不能发命令。不要在定义或日志里放入密码、令牌、完整波形或任意可执行表达式。
4. 用 MCP driver_contract 校验型号及实物配置。Schema 检查结构，运行时还检查字段集合、周期、接口和信任。生成后请求本地审查脚本和授权。不得为验证而自动连接实物。已有命令和写操作的校验不能弱化。
5. 交付时列明不可读字段、字段意义、轮询成本、过期策略、停止条件、现场验收步骤。没有回读能力的旋钮或开关保留为静态图形。

## 选择来源

| monitor.source | 行为 |
| --- | --- |
| 未提供 monitor | 无后台读取。旧插件已有的手动功能保留。缺少声明不代表设备不支持 |
| unsupported | 明确无可用状态回读。允许只接线或只识别。不能把最后一次命令值填成设备读数，也不能借此绕过写入前后检查 |
| manual | 不轮询。只允许经单独审核的现有手动读接口。监测日志不收集未声明字段 |
| settings | 使用现有可信驱动 settings(dev, p, info)。须确保整个调用和身份查询都可重复只读，字段白名单不能阻止函数内其他查询 |
| telemetry | 脚本另提供 telemetry(dev, p, info)，专门实现低成本只读子集。手动和操作前后核验仍使用 settings |
| acquisition | 仅适用于现有共享采集接口。读取服务的计数缓存，不访问 SDK |

无回读示例为 `"monitor": {"source": "unsupported", "note": "No verified readback"}`。未知时省略 monitor。声明 unsupported 或 manual 时省略字段、周期、单位和报警规则。纯查询 SCPI 定义不会自动轮询。若确需监测，应使用审核过的独立 Python 插件。

下例为 N1419 监测声明的精简子集，实际发行版还记录电流、极性及通道状态。完整定义见上方链接。

```json
{
  "monitor": {
    "version": 1,
    "source": "settings",
    "interval_s": 2,
    "ttl_s": 6,
    "fields": ["interlock", "alarm"],
    "channel_fields": ["VMON_V", "polarity"],
    "units": {"VMON_V": "V"},
    "meaning": {
      "interlock": "status",
      "alarm": "status",
      "VMON_V": "measured",
      "polarity": "status"
    },
    "alarm_nonzero": "alarm"
  }
}
```

- interval_s 为相邻查询之间的最短休息时间，范围 1 至 300 秒。ttl_s 为最大缓存年龄，范围 2 至 900 秒，至少为间隔的两倍。画布同时受面板 max_age_s 限制。设备忙时可延迟，不能保证固定频率。
- fields 为返回字典顶层原样键。channel_fields 对应 channels 列表内的键，channel 为唯一整数 0 至 4095。两个集合不得重名。空缺或 null 保持未知。单次过滤后 JSON 上限 32 KiB。嵌套对象必须自行去除无关字段。仅返回有限数值及小型 JSON 数据。
- meaning 必须覆盖全部字段。measured 为仪器测得值，setting 为配置，status 为状态，counter 为计数或统计，raw 为尚未定标或解析的回复。units 只标已确认的单位。raw 禁止附加推断单位。VMON 和极性需一起解释。输出设置不能证明端子实测电压。
- alarm_nonzero 仅适用于明确规定非零为报警的顶层十进制无符号寄存器。只记录初次非零、进入和退出报警。寄存器归零不能证明现场安全。不得猜测联锁极性或把通信中断解释为输出关闭。
- 自动读取应返回独立快照。明确不支持当前固件可返回空对象，停止此连接的后台监测。通信、身份、格式错误必须抛异常，不能吞错或回填旧值。禁止在错误文本中泄露密钥。


## 运行和事件

连接管理可在保存实物配置前取消「连接后自动监测」。已有连接请先断开再改。显式 auto_monitor=false 关闭后台总线查询，仍可手动读取。采集计数来自服务内部缓存。未保存的旧式临时连接不轮询。关闭 GUI 或 Codex 后，独立服务仍可继续工作。断开设备结束监测。插件、配置或身份变化须重新核对和连接。升级只迁移未修改的发行版定义，旧信任、自动连接和实机验收依赖指纹，变化后需重新确认。

同一连接串行访问，前台操作期间无后台查询。正在读回时前台最多等 3 秒，超时保留原任务并报告忙。各连接最多四个工作线程并行。每轮核对配置、驱动信任和身份。自动读取失败即停止相应轮询，连接标为未知。通信超时后不自动重试，以免延迟回复被下一条命令误用。设备服务不为此自动清错、重新连接、调压或关闭输出。服务监测不替代独立硬件联锁。

| 发行型号 | 默认间隔 | 数据来源及限制 |
| --- | --- | --- |
| CAEN N14xx | 2 秒 | MON，四路电压、电流、极性、状态、板级联锁和报警。实机验收仍需手动获取且确认指定快照 |
| mesytec MHV-4 | 3 秒 | RU、RI、RP 原始文本。画布只显示可确认单位和正负号的电压 |
| Tek、RIGOL、Keysight | 3 秒 | 按型号查询状态或配置。不会触发波形采集，不自动截屏 |
| CAEN N1081B | 10 秒 | 逻辑分区配置。序列号为人工登记 |
| CAEN Dig2 | 15 秒 | Scope 固件配置，启用通道查询成本较高 |
| DT5740 | 1 秒 | 采集缓存统计，计数口径见 event_unit。画布复用已有服务刷新 |

历史位于实验根目录 Monitoring/history.sqlite3。按首次读回、值变化、约每分钟一次的未变化确认和重要事件写入。保留 UTC 时间、设备编号、型号、序列号、来源及声明的字段。读回记录不是连续波形。变化只能确定在两次读取之间发生，不能据此判定操作人。会漏掉轮询间隔内的短暂变化。数据库不自动清理，应监测磁盘占用并在停服后备份。

运行窗口由 run_started 和 run_finished 两个事件界定。run_id 查询返回该窗口的全实验室记录，包括同时连接的其他设备。按设备编号和序列号核对归属。暂停期间继续记录。窗口没有结束标记时按开放窗口处理，崩溃后必须核对运行记录。短运行可能没有新的读数。历史记录失败不会改变硬件动作结果，出现错误请核对日志缺口。

## 给 Agent 的调用约定

1. 精简 MCP 使用 get_state 读取画布摘要，全部设备用 workspace=true，检查 service_running、protocol、guarded、history_error、state、monitor、at 和 stale。无数值、过期、状态未知均不得当作零。查询不会启动或连接硬件。
2. 保存 cursor。用 get_state(cursor) 获取增量。用 wait_for_event(cursor, timeout_s=20) 等待重要事件，包含报警、连接变化、读取异常、设备任务、采集、分析及运行结束。默认跳过普通样本。需要这些变化时传 include_changes=true。单次最长 60 秒。调用结束后需要 Agent 主动再次等待，不会主动启动 AI。
3. 使用 get_history(device, run_id, cursor, limit) 按页回看。device 和 run_id 均可省略。每页 1 至 100 条，默认 20。空 cursor 从首条开始。more=true 时继续使用返回的 cursor。游标属于当前数据库，按过滤条件分别维护。切换根目录后重新读取摘要。设备过滤不含无设备编号的运行级事件。
4. 需要立即核对且驱动支持时才通过 execute 调用 read_instrument。后台读数与人工验收、写操作审批快照分开，不能替代后两者。

```sh
./LabFlow devices summary
./LabFlow devices changes --cursor "$CURSOR"
./LabFlow devices history --device "$DEVICE" --run-id "$RUN" --limit 20
./LabFlow devices wait --cursor "$CURSOR" --seconds 20
```

## English integration checklist

Declare monitor only after reviewing the exact model, firmware, command side effects and bus costs. Omission disables polling. Choose unsupported, manual, settings, telemetry or acquisition. Specify field meaning, verified units, interval and expiry for automatic reads. Never promote setpoints to measurements. The service owns each connection, serializes reads and stops polling on transport or identity failure. Set auto_monitor to false in a saved device profile to disable background queries. Use get_state, then keep a cursor per filter for get_state or wait_for_event. Use get_history for the workspace timeline during a run. Confirm serials and timestamps. Samples cannot prove continuous conditions. No AI session is needed to collect changes.
