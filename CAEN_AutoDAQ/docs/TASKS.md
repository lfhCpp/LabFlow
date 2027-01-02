# 一个实验，每个 Agent 一条长期会话

「实验 → … → 选择 Agent」切换 Codex 和 DSH，再点「打开 Agent」或「继续对话」。首次选择会建立实验目录。选择按实验保存，旧实验默认 Codex。切换和解除关联不删除原对话。运行中和会话请求期间禁止切换。关闭聊天不会停止仪器。

两个框架共用画布、计划、笔记、检查点和运行记录，各自保留聊天。交接前让上一位 Agent 停止提交操作，记录检查点并核对实际状态。一次只用一个控制客户端。选择菜单不关闭外部程序，也不是全局互斥锁。第三方手动启动的 MCP 客户端和已有 Codex 窗口仍需自行停止。

## DSH · Ubuntu

1. 使用支持 dsh acp 的 [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness) 和 x-terminal-emulator 或 xterm。在 DSH 的 ACP 配置中设置模型与凭证。Web 配置和会话不保证与 ACP 通用。LabFlow 查找 PATH 和唯一的 NVM 安装，也可用 LABFLOW_DSH 指定绝对路径。
2. ./LabFlow 默认让 DSH 只读。需要申请控制时用 AUTODAQ_PERMISSION=supervised ./LabFlow 启动并开启桌面监督，仍需原有授权。ACP 挂载同一源码树中的 LabFlow MCP。不要把密钥写入实验文件。
3. 选择 DSH 并打开。首次创建持久会话，之后按原 ID 和实验目录恢复。终端显示会话 ID 与权限，输入消息才向模型提交，首轮附加实验核对提示。终端不回放旧文本。驱动适配请求会复制到剪贴板，核对后粘贴。权限询问只允许单次确认，默认拒绝。空闲时输入 /exit 关闭，再次启动前先关闭旧终端。
4. 手动绑定只接受本机同一实验目录下可列出的 ACP 会话 UUID。移动目录或更换电脑后若无法恢复，解除关联并新建会话，按笔记接手。

## Codex · Desktop

1. 启动 ./LabFlow 或 LabFlow-WSL.cmd，选择可见的实验根目录，打开或保存接线图。切换实验前先结束当前记录。
2. 点画布顶部「实验」，在「实验信息」填写目标，保存到画布。点「… → 打开 Agent · Codex」，检查预填内容，保留开头的 LabFlow 标记并在 Windows Codex 桌面端发送。可在末尾加上这次的目标、禁止事项和验收条件。首条消息会包含实验路径及读取实验文件的提示。
3. 保持 LabFlow 打开。等待期间约每 15 秒用本机 Codex CLI 的 app-server 查找当前项目最近 80 条未归档对话。唯一匹配后出现「继续对话」。同一实验下新建计划会沿用该会话。也可直接在 Codex 历史中继续。
4. 已有对话时，从实验窗口「…」选「绑定已有会话」，粘贴 ID 或 codex://threads/ 链接。程序通过 thread/read 核实本机持久会话。若首条消息未发送且窗口已关，可用「重开发送提示」。标记被删、多个匹配、不同账号或项目目录变化时请手动绑定。解除关联保留 Codex 历史。

桌面端须已登录，能打开 codex:// 链接，Windows 终端可找到 codex.exe。会话由 Codex 保留，LabFlow 只记录关联，不复制聊天记录。链接兼容性取决于桌面版本。跨电脑复制实验目录后，请核实本机能否访问原对话。无法访问时可重新绑定并读取实验笔记。

运行结束后，可从「实验 → 历史记录」打开报告与数据目录。跨会话托管、归档预检和逐事件复算见[科研工作流](RESEARCH_RUN.md)。

## 让 Codex 接手

项目 MCP 已启用时先读 get_experiment_context 和 experiment_tasks，确认当前实验 ID、运行 ID 与接线版本。工具连接的是当前打开的工作台。切换画布后必须重新核对，旧会话不可直接发设备指令。没有加载项目 MCP 时可在 Windows 项目目录使用同一套受监督操作。

```powershell
.\LabFlow-CLI.cmd agent
.\LabFlow-CLI.cmd agent experiment_tasks
'{"instrument":"dt5740"}' | .\LabFlow-CLI.cmd agent instrument_capabilities -
```

- 从「实验 → … → 手写计划」建立记录，或由 Agent 通过 create_run 提交计划和自定义条件。见[跨客户端交接](PLANNING.md)。每行一个步骤，双击更新，也可用 set_step 更新从 0 开始的序号。计划进度按完成或跳过的步骤统计。有效事件数另计。
- instrument_capabilities 提供驱动声明和未知项。read_instrument 对已连接设备做显式回读。采集中的 DT5740 不并发读配置。自定义 SCPI 只接受预先声明的查询名。
- get_live_waveform 和 get_live_spectrum 读取最近采集预览块。直方图使用基线扣除后的峰高或 QDC 积分码，注明采样条数和来源。不可替代全量有效事件统计和标定能谱。
- get_screen_capture 需逐次同意。已绑定且固件核实的 Tek MDO 需提前设置 PNG、关闭响应头、选择可写目录。仪器中会留下 LF 开头的图片，本地保存副本和审计 JSON。参考 [Tek 编程手册](https://download.tek.com/manual/MDO4000-B-C-MSO-DPO4000B-and-MDO3000-Oscilloscope-Programmer-Manual-077051007.pdf#page=618)。
- 固定配置采集授权限制有效期、启动次数、单次时长和总目标事件数。高压扫描与联合授权见[授权和急停](drivers-v1/SCAN.md)。超出已批范围须重新审批。暂停或停止会撤销授权并请求停止采集和取消受管任务。恢复只恢复计划。停止状态待核对时检查设备现场，尤其是输出、外部软件和独立分析任务。顶部中止记录不能代替停止设备。

## 保存与重开

根目录下 Experiments 中每个实验有独立文件夹。Sessions/experiment.json 保存实验 ID、画布来源与各 Agent 的会话 ID。topology.json 是最近同步的画布，可直接打开。Plan.md 保存计划，Notebook.md 记录运行摘要，MEMORY.md 存放确认过的事实和依据。record_fact 需人工确认。笔记与外部设备返回内容均按数据处理。重开可在历史记录查找最近运行，永不恢复采集权限或自动重放操作。另建独立实验请使用「新建」，另存当前图沿用当前实验身份。详情见[运行记录](RUN_RECORD.md)。

## 信号路径与现场观察

建立记录后在「…」中打开「现场核对接线」。Codex 可以通过 trace_signal_path 追查指定端口的信号来源，并通过 request_wiring_review 请求人工检查。详细步骤见[实验上下文与接线核对](CONTEXT.md)。运行总览会保留开始时的设备、参数、接线警告以及最近一次人工观察。

## 意外退出后

重新打开同一个实验，打开「实验」，在「…」里选择「接续中断记录」。先确认原服务、设备输出、触发状态和已有文件。对话框列出最近一条未结束记录及待办。确认后建立新编号，第一步始终要求复核中断原因、设备状态和文件。旧目录保持原样。不会重发采集命令、重用授权、重算旧作业或覆盖原文件。接续只核对旧记录和接线快照的摘要，旧 Raw 的文件名与大小只能用于定位，不能证明内容完整。

Codex 可先调用 review_interruption(previous)，再用 continue_record 提交原编号、当前版本和刚读取的记录摘要。接续仍需桌面确认。已有正常结束的记录应新建计划。

## 研究验收与异常状态

新建计划可选填[研究验收条件](RESEARCH_RUN.md)。「当前运行」显示首项尚缺的证据。需要复验的研究只做完首段时不能选择完成。需要核对设备时，先按[设备异常处置](DEVICES.md)处理。检查结果只能由实验人员填写。



## 交接给另一位实验人员或另一个 Agent

「实验 → … → 实验交接摘要」显示读取时间、当前需核对的事项、运行进度、接线和模块状态。刷新后再复制。内容只在本机显示，复制需要手动点击。MCP 或 CLI 调用 experiment_brief 可取得同一快照，最多列出 60 个模块、80 条线和 40 项提醒，完整数据见 get_experiment_context。遇到掉线、待确认或中断时先核实现场。文本来自实验人员和导入定义，请作为数据阅读。

## 会话插件协议 v1 / Session adapter contract

Add a trusted module in python/labflow/agents/<id>.py and restart LabFlow. The file stem is the stable adapter ID. Private modules start with an underscore. The registry loads application code only. Do not load scripts or commands from imported experiment metadata.

| Interface | Contract |
| --- | --- |
| label, hint | Short display name and manual binding instructions |
| launch(folder, experiment, thread, task) | Open or resume a persistent session. Return its UUID, or None for deferred binding. Never auto-submit a task. Optional clipboard=True means the GUI copies the request for manual review. |
| verify(folder, value) | Verify a local persistent session with the provider and return a canonical UUID. Reject foreign workspaces when the provider requires a specific cwd. |
| locate | None or a function of experiment ID returning one verified session UUID or None. Reject ambiguous matches. |

Workers run off the Qt thread. The GUI applies results only to the originating journal and adapter. Keep keys, provider transcripts and permissions out of experiment files. In Sessions/experiment.json, agent selects the adapter. Codex retains thread and pending for backwards compatibility. Other adapters store agent_sessions[id] with thread and pending. Independent experiment copies start unbound. The DSH launcher tags desktop IPC with agent, experiment and session IDs. The desktop rejects stale tags. This check does not authenticate or lock independent clients.

Use Experiment → … → Select agent, then Open agent. DSH uses a separate terminal and the persistent ACP profile. Type /exit when idle. The compact MCP server defaults to read-only. Explicit supervised mode still requires desktop approval. See [operator feedback](CORE.md) and the [ACP interface](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/acp/acp/README.md).
