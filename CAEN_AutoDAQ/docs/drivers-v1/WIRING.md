# 多通道接线和实验关系 / Multi-channel wiring and relationships

[从当前工程新建 / Reuse wiring](../REUSE.md) · 复用保留接线映射，不继承实物绑定与核对结果。

[打开示例工程](../../configs/wiring.multichannel.json) · [首束 CSV](../../configs/wiring.bank1.csv) · [精简 MCP](../CORE.md)

在 Ubuntu 运行 `./LabFlow`，从「打开」选择示例。它只描述两台 MPR-16 和两张 DT5740 的接线，不绑定实物。请另存为自己的实验。所有同步信息都是实验声明，独立 DAQ 后端负责配置、启动、时钟验证和事件对齐。

## 在画布上操作

- 拖动卡片上带 × 路数的端口组，或打开「接线与分组 → 批量接线」。两边可按 Shift 连选、Ctrl 多选。选择等长端口列表，按需要勾选逆序、填逻辑通道起号，再点「生成映射」。最终以表格为准。编辑单元格即可处理交叉接线或排除某一路。切换选择后重新生成会覆盖表格。实物示意模式也能用菜单接线。
- 双击线束查看和修改映射。菜单可以展开或折叠线束。线束只合并显示，端口方向、信号类型不匹配或一口多线仍能保存，橙色虚线提示核对。不存在的端口和不等长的对应表会报错。
- 按住 Shift 在空白处框选设备，或 Ctrl 多选，按 Ctrl+G 组合。折叠时可以整体移动，双击展开。可从菜单编辑或解散组合。组合互不嵌套，每个设备至多属于一个显示组合。绑定、回读和保护仍由原设备负责。
- 选中设备后声明关系，也可在关系对话框内直接选择成员。同步关系支持分别声明时钟、触发为共用、独立或未知。无需绘制时钟和触发线路。可控同步器按普通插件接入。
- 同步、辅助观测、人工控制、排除标记和备注是给操作者与 Agent 的实验约束。Agent 必须尊重人工控制和观测范围，不得对人工控制设备发操作命令，不得向辅助观测设备写配置。界面标记不修改底层权限或实现硬件联锁。排除标记不关闭物理通道，不删除原始数据。分析前检查具体分析插件是否应用了排除清单。
- 保存后随项目持久化。建立带组合、关系、线束或逻辑标记的运行记录时，除 Metadata/context.json 外额外保存 Metadata/channel_map.json，包含节点、绑定、线、逻辑标识和声明。归档以原始上下文为准。

## 插件作者

一个仪器仍用一个定义文件。可选 `port_groups` 以组名为键，值是按接线顺序排列的端口名数组。每组至少一个端口，组内不得重名，所有名字必须已在 ports 中声明。组名遵循 Key，最多 64 个英文字母、数字、下划线或连字符。下例为字段片段。

```json
{"port_groups":{"odd":["CH1","CH3"],"even":["CH0","CH2"]}}
```

未指定时，卡片按公共前缀、方向和信号类型识别末尾带数字的端口，按数字排序，跳过有歧义的前缀。实际编号以插件为准。声明组后只使用声明的分组。线束会保存解析后的逐线端口名。更换插件不能重新解释历史接线。

一束连接一对节点，最多 128 行。CSV 为 UTF-8，可含 BOM。表头固定为 `output,input,logical,excluded`。logical 可为空或使用唯一的实验标签，如 Front-07。excluded 为 0、空或 1。可分别导入导出每束。不同级的线使用相同逻辑标签即可按标签查完整记录。程序不从端口编号猜测仪器内部通路。多条同名结果必须核对。每个项目最多 128 个节点、4096 根线，紧凑项目文件上限 1500000 字节。

## Agent 读写

先 get_context，普通线见 cables，线束摘要见 bundles，组合和关系见 groups、relations。warning_count 是带警告的线数，概览至多显示 20 条。通过 record(operation="channel_map", params={...}) 查逐线警告和对应关系。node 返回端口和分组，bundle 按束过滤，logical 是精确字符串。offset 从 0 开始，limit 1–64，默认 32。使用最新 revision，跨页检查版本。有接线核对记录时，带线束的精简上下文只显示现场观察计数，逐线信息见 experiment_tasks。

示例仅适用于示例工程的节点 ID。在监督模式下，用 execute 调用下列参数。把 revision 换为当前值。操作仅修改画布，需桌面确认并保存项目。

```json
{
  "action":"edit_experiment",
  "params":{
    "revision":"CURRENT_REVISION",
    "operation":"batch",
    "params":{"steps":[
      {"operation":"bundle","params":{"id":"bank1","name":"Strip 0–15","source":"pre1","target":"daq1","outputs":"OUT","inputs":"CH[0:16]","logical_start":0}},
      {"operation":"group","params":{"id":"preamps","collapsed":false}},
      {"operation":"relation","params":{"id":"timing","clock":"common","trigger":"common"}}
    ]}
  }
}
```

- bundle 不传 id 为新建，传 id 替换整束。outputs、inputs 可传端口名数组、组名或组名加零基位置切片，右端不含。OUT[0:16] 对 MPR-16 是 OUT1 至 OUT16。reverse=true 反转目标顺序。可改用 rows 数组或 csv_text 文本，不能混用。rows 项包含 output、input，可选 logical、excluded 和 note。更换对应关系后重新核对。
- group 新建传 name、members，collapsed 默认 true。relation 新建传 name、members、type，可选 note。类型为 synchronized、monitor_only、manual、note。仅 synchronized 接受 clock 和 trigger 的 common 或 independent，默认 unknown。source 只能为 declared。不得把共同触发声明作为事件同步证据。
- group 和 relation 传 id 局部更新。update 可修改单线的 logical、excluded。remove 传 id 删除线束、单线、关系或解散组合。删除节点会清除关联线和成员不足的组合、关系。
- batch 最多 64 步，按序验证后一次确认、一次撤销。失败不提交。步骤使用已有节点 ID，新增节点后先读取返回的 ids。批次不能包含仪器命令。完整 MCP 可直接调用 channel_map 与 edit_experiment。不会执行同步采集。

## English quick start

Open the sample from File → Open. Drag a port bank or choose Wiring → Connect channels. Select equal counts with Shift or Ctrl, build the table, edit individual rows and save. Double-click a bundle to edit it. Shift-drag a selection and press Ctrl+G to group devices. Double-click a folded group to expand it. Use Wiring to declare common or independent clocks and triggers, monitoring, manual operation and notes.

Plugins may declare ordered port_groups. Omitted groups use unambiguous numeric suffixes. CSV uses the exact four-column header above. Slices use zero-based positions, excluding the upper bound. Query channel_map for the actual names and warnings. Logical labels link explicitly declared segments. Never infer physical continuity, synchronization, authority or acquisition settings. Respect manual and monitoring roles. Exclusions are metadata for downstream tools. Batch edits require one supervised review and can be undone together. Save the project to persist changes. DAQ execution remains external.
