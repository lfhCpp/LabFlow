# 03 · 实验记录规范 v1

[运行记录结构](run.schema.json) 可含 checkpoint，保存最近的交接时间、摘要和待办。设备状态须重新查询。详见[交接流程](PLANNING.md)。

## 目录与归属

首次打开 LabFlow 时选择一个可见目录。WSL 中 Windows 的 E 盘对应 /mnt/e。可通过顶部按钮更换。路径偏好存放在 Linux 用户目录的 LabFlow/Settings.json。切换前保存项目、结束记录、解绑并断开实物。首次保存建议使用默认位置。

```text
<根目录>/
  Instruments/
  Experiments/
    <项目名>/
      experiment.json
      topology.json
      Sessions/experiment.json
      AGENTS.md
      Plan.md
      Notebook.md
      MEMORY.md
      Runs/Run_<本地日期时间>_<短编号>/
        run.json
        Report/LabFlow.html
        Analysis/Job_<编号>/request.json
        Analysis/Job_<编号>/status.json
        Metadata/context.json
        Logs/events.jsonl
        Raw/
        Analysis/
        Figures/
        Report/
```

项目名中不适合作为文件名的符号替换为下划线。每次运行新建目录。联动的 DAQ 和泰克采集使用 Raw，MCP 默认分析输出使用 Analysis。手动操作和独立 Analysis Studio 默认使用 Experiments/Manual 下的 Raw 或 Analysis。明确传入的输出路径优先。未选择根目录时可画图，无法创建正式记录。

[任务与会话](TASKS.md) 说明实验 ID、会话关联、暂停与停止。

## 交给 Codex 的操作规约

1. 读取最新上下文。确认目标、现场限制、有效事件定义与停止条件。确认设备已准备并按需绑定。用 create_run(revision, plan, goal) 建立记录。plan 写清步骤、判据、失败处置和验证方式。goal 可取画布目标。两项各不超过 2000 字符。创建须逐次确认，不会启动设备。
2. 保留返回的 id 和 directory。Metadata/context.json 是创建前的完整快照，记录型号、绑定和接线警告。日志每行是包含 UTC 时间 time 和消息 message 的 JSON。设备操作另保留各自的审计文件。
3. 仅在关键节点调用 update_progress(run_id, progress, message)，progress 为 0 到 100 的整数。消息最多 500 字，区分已提交、已确认、已完成和异常。有效事件与读取行数分别统计。实验中的输出写入返回目录，使用 publish_result(run_id, result, message) 登记已存在的相对文件名，禁止跨目录引用。
4. 原始文件只读分析。Analysis 保存脚本、参数、算法版本、接受和剔除统计及独立验证依据。Figures 放图件。Report 保存包含目标、接线、方法、结果、误差、异常和证据位置的报告。上述成果由 Agent 实际产生，建目录不会自动产生报告。
5. 核对停止与关断反馈，确认后台分析完成。调用 finish_run(run_id, state, message)，state 仅取 completed、failed、cancelled，说明完成证据或终止原因。取消记录不能替代硬件停止。异常退出后保留现场文件，running 不能作为仍在采集的证据。重启不会自动恢复或重放设备操作。

## run.json

0.11 增加 context_sha256、analysis_ids 和结束时的 index 或 index_error。索引生成失败会保留记录和原因。复核方法见[科研工作流](RESEARCH_RUN.md)。

version 为 1。id 唯一，directory 为绝对路径，goal、plan 是批准的目标和计划。started、updated、finished 为 UTC ISO 时间，后两项按阶段出现。state 初始为 running，progress、message 表示最近一次 Agent 更新，results 是登记过的相对文件名。completed 表示 Agent 已报告完成，科学结论仍须核对原始记录和分析证据。

[运行记录 JSON Schema](run.schema.json) 适用于 run.json。下列交接语可以直接给 Codex 使用。

> 读取 get_experiment_context，复述目标、关键路径、缺失量和接线警告。只询问会影响实验的事实。给出计划并在监督模式下申请 create_run。按已确认条件执行，每完成一个阶段更新进度。将数据、脚本和报告存进返回目录，登记成果。遇到设备状态未知时停止后续输出并通知我。核对仪器与文件后结束记录，明确报告未完成部分。

## 0.12 起的原始文件清单

空闲时按文件状态变化在后台核对 Raw，记录完成时写 Metadata/raw.json，run.json 的 raw_inventory 保存其 SHA-256、文件数和总字节数。清单含相对路径、长度、SHA-256。链接文件或目录不会被跟随。LabFlow 归档另核对内容清单、关闭状态、采集概况和可用的接线摘要。外部格式仅登记文件身份。旧归档缺少内部清单时保留 legacy 标识，无法用新摘要追溯旧修改。

run_files 读取当前或最近的运行编号，offset 从 0 开始，limit 为 1 到 100，next_offset 为空时结束。ready 是本次检查暂存状态，sealed 表示已写清单。可先在 experiment_tasks 查看核验进度。遇到损坏、不完整、目标未达或停止记录异常时禁止标记完成。失败和取消保留问题，核验未结束时可能只留下 incomplete。audit_run 在结项后重新计算摘要并检查文件增删。摘要用于检查一致性，不提供数字签名或设备身份认证。

接续记录的 continuation 保留 previous、record_sha256、context_sha256 和 warnings。复核时同时检查父运行编号、实验归属和两份文件的摘要。旧运行的实验数据不会计入新运行。

## 0.13 研究验收

receipts 按任务 ID 保存已结束的 status.json 摘要。requirements、requirements_sha256 在用户选择预先验收条件时一起记录。acceptance 为结束时的逐段判定。评估规则和移动目录复核见[研究验收](RESEARCH_RUN.md)。运行历史中已登记的普通文件只核对存在性，不能替代托管研究的内容校验。
