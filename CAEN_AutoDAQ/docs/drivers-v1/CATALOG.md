# 仪器检索与实验范围 / Catalog and experiment scope

[端口组、线束、逻辑通道和实验关系 / Multi-channel wiring](WIRING.md)

适用于精简 MCP 与 `./LabFlow agent core`。沿用 10 个工具和设备服务协议 21。升级后重启桌面和 MCP 客户端。旧版完整 MCP、`devices models` 和 `devices summary` 仍可显式查看全库或全工作区。

## 先找型号，再读动作

1. 先读 get_context 核对当前画布的 node、kind、device、revision、授权与告警。kind 是型号 ID，device 是实物配置 ID。安装或检索型号都不会连接实物。
2. 未确定型号时用 topic=models 搜索。query 支持型号 ID、名称、接口、驱动、动作名、动作标签、身份匹配字段和 search_terms。按空格拆词，忽略大小写，全部词须匹配。offset 从 0 开始，limit 默认 12，可取 1–50。结果按文件名排序，含 items、total、next_offset、error_count 和最多三条错误。修改目录后从首页重新查。
3. 已知型号时传 instrument。detail=summary 看摘要，actions 看按副作用分组的动作和能力缺口。传 operation 查单个动作的参数、审批、恢复和验证约定。仅传 instrument 保持原有 full 报告。交付新驱动前仍须核对完整报告、资料、硬件限制和验证等级。
4. 执行动作仍须核对当前绑定、现场限值、回读与审批。以画布 node 和 revision 调用 execute。未知动作不推断。发现端点时，精简模式的 discover_connections 只提供候选资源和查询入口。

```sh
./LabFlow devices search "CAEN hv_enable" --limit 5
./LabFlow agent core get_capabilities '{"topic":"models","query":"示波器","limit":5,"offset":0}'
./LabFlow agent core get_capabilities '{"instrument":"n1419","detail":"summary"}'
./LabFlow agent core get_capabilities '{"instrument":"n1419","detail":"actions"}'
./LabFlow agent core get_capabilities '{"instrument":"n1419","operation":"hv_enable"}'
```

以上命令只查定义。仪器 JSON 可选加 `"search_terms": ["示波器", "oscilloscope"]`。最多 16 项，每项 1–64 字符。只写经核对的别名和用途。禁止利用关键词声明控制能力、填入密钥、地址、现场信息或指令。沿用一个型号一份文件，单文件最多 128000 字节，取消全库 1 MB 上限。单张画布的节点、接线和文件容量约束仍生效。

## 状态和告警

- get_context、get_state、wait_for_event、get_history 默认只看当前画布关联的设备和实验根目录中的公共事件。离线绑定按型号和序列号匹配。桌面关闭时没有画布范围。可显式指定 device 或 workspace=true。get_history 指定 run_id 时按归档区间检索。切换画布、绑定或过滤条件后重新获取快照及 cursor。
- 当前根目录内的跨设备告警保留。get_state 的 alerts 和 supervised_outputs 分别列出关键告警与常规设备列表以外的受管输出。查询范围不改变设备授权和监测。等待时新告警优先，reason=alert 时核对现场和日志。指定 device 或 run_id 查归档时按该过滤条件精确回放。
- get_state(cursor=...) 忽略心跳。events_only=true 略过普通读数。partial=true 表示仅包含变化字段，channels 按 channel 合并。字段消失、来源或结构变化时回传整组。游标中断、无法合并、等待被打断或只看过重要事件时，重新读取快照。more=true 要继续翻页。使用 get_history 获取完整原始事件。所有安全判断仍需有效新鲜回读。

## 返回大小与分页

精简接口的字典结果以 UTF-8 JSON 字节计，默认上限 24 KiB。MCP 还检查缩进后的体积。字节预算不代表模型 Token 总数。优先用小窗口读取波形和事件。

- oversize=true 的回执不完整，不能据此判定动作成功。用返回的 operation 和 params 调用 get_data，按 next_offset 继续，每页最多 1500 个字符。拼接 json_text 后解析 JSON。仅限当前 MCP 进程和工作区，最多缓存 16 份、合计 16 MiB，5 分钟后失效，容量不足时先淘汰旧结果。超过 16 MiB 的结果标记 available=false。
- 单次 CLI 进程退出后不能继续翻页，因此超出预算时将完整 JSON 写入仅当前用户可读写的临时文件，返回 local_json。用完后按实验数据管理要求清理。结果失效时查实时状态、审计记录或本地原始文件，禁止为取回回执重复启动采集或写设备。

## Index and client contract

The desktop and compact MCP share the same instrument metadata and optional search_terms. Discovery never executes driver scripts. Per-process metadata caching uses file identity, size and nanosecond timestamps, with up to 4096 validated entries. Directory enumeration and GUI list construction still scale with the number of files. Force a rescan after restoring files with preserved timestamps. Live device checks reopen the selected definition and profile independently of the index.

Use topic=models for paginated search, then instrument plus detail=summary, detail=actions or operation. The compact state defaults to canvas bindings. Explicit workspace=true widens the scope. Cross-device alarms can interrupt waits. Merge partial changes by channel and refresh on scope changes. Requests to get_history can retrieve complete records. Oversize MCP replies provide get_data result_page arguments for the current process. Offsets count characters. Read the receipt before continuing and never replay a write to obtain more output.
