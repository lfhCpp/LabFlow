# 复用实验 / Reuse an experiment

在实验根目录下打开已有工程，或从「文件 → 最近实验」选择。单击「文件 → 从当前实验新建…」，输入未占用的名称。已有工程如有未保存的修改，请先保存。无目录的草图也可直接成为新工程。当前工程有运行、设备任务或受监测输出尚未结束时，请先核实现场状态。

| 我想做什么 | 入口 | 结果 |
|---|---|---|
| 继续同一实验 | 打开原工程或最近实验 | 保持原实验身份和历史。实物重新核对 |
| 保存一份画布文件 | 另存为 | 仍可沿用当前实验记录与会话 |
| 换一块探测器，独立比较 | 从当前实验新建 | 新目录、新编号、独立会话与运行记录 |
| 继续中断的任务 | 实验任务 → … → 接续中断记录 | 按中断核对流程办理 |

## 示例

打开 [32 路工程](../configs/wiring.multichannel.json)，从当前实验新建「探测器 B」。选择探测器或前放核对参数，双击线束检查逻辑通道，重新核对接线和实物身份。新建记录时复核目标、计划和验收条件。仅复用工程不会执行设备动作。

- 画布保留节点、参数、备注、插件定义、接线、逻辑通道、排除标记、组合和关系。同步关系仍是人工声明。软件节点引用同一工作区中的服务配置，设备服务和工作区插件也仍共享。
- 新工程保存在 `Experiments/<名称>/topology.json`。原工程的原始数据、报告、现场核对、授权、实物绑定、会话和运行状态都不会复制。新工程不会主动断开其他连接。运行数据分别保存在各自的 Runs 目录。
- 最近一次运行的目标、计划及研究验收条件作为草稿。请再次确认，尤其是已取消或中断的计划。画布已填写目标时优先用画布目标。通过「实验任务 → … → 查看复用来源」查看来源与报告路径。
- `Sessions/reference.json` 记录来源、原运行路径、结果索引和分析任务。可核对请求摘要与归属的 study 任务另存 protocol。无法核对的任务标记为 unverified。引用并不证明历史结论有效，移动原目录会影响文件路径。不会重放分析、复制输入文件或执行旧命令。

## 画布 / Canvas

- 画布获取焦点后按 **A**，搜索型号或功能，用方向键选择，回车放置到鼠标位置。工具栏的 **+** 也可打开。**Ctrl+D** 复制所选单台仪器及参数，生成新节点，不复制实物绑定、连接和组合。**Ctrl+Z** 撤销该编辑。
- **Ctrl+1** 切换模块库，**Ctrl+2** 切换属性。选中单个对象时显示属性。底部点击最新操作可展开记录。状态点表示连接状态，绿为在线、灰为离线或无绑定、红为告警或需核对，悬停查看详情。请单独核实实际输出和读数时间。
- 「最近实验」最多显示当前根目录下最近的 8 个文件记录，失效路径灰显。列表保存在桌面设置旁的 Recent.json。

## 查找、接线和恢复

- 空画布直接按 **A** 或点击居中的入口。打开「最近实验与复用 → 复用为新实验」选择来源，无需先替换当前画布。文件菜单中也有这个入口。只读取本地近期清单列出的工程，MCP 的 reuse 仍限当前画布。
- **Ctrl+F** 搜索节点名、型号、绑定序列号、端口、组合或逻辑通道。回车定位。折叠组合内的设备先定位至组合，双击展开。查找线束内单根线会展开线束。
- 拖动时显示对齐参考线。右键点击空白、仪器或连线查看可用操作。接线时靠近端口会高亮并显示目标名称，松开前核对通道。方向或信号不匹配仍允许接线并显示警告。**Esc** 取消临时连线、移动或选择，不停止硬件任务。**Ctrl+Y** 重做，编辑新内容后旧的重做分支失效。
- 放大到 125% 后，示意图与其他卡片相交时沿纵向临时避让。仅显示位置变化，缩回卡片模式后仍使用工程坐标。保存、切换和正常关闭时，按根目录和文件路径在本机记住视角、端口与线束展开状态及所选示意图面。组合的折叠状态仍保存在工程里。**Ctrl+0** 重新适配画布。
- 每次提交画布修改时将可恢复的布局写入桌面设置旁的 `Canvas/<根目录标识>/Draft-*.json`，包含节点、注释和插件定义。该目录应按实验资料保护。异常退出后从空画布或「文件 → 恢复未保存草稿」选择，恢复为未绑定的未保存画布。请另存到新文件。保存或明确放弃时清理当前草稿。草稿不恢复原始数据、运行、连接或授权。
- AI 定位、改图或对节点提交操作时显示蓝色描边。异步任务依据本机任务状态持续显示，短操作仅短暂提示。红色告警优先。选中仪器可查看本次会话中最近五条节点操作。连接、批准或操作提交不能证明输出或关断成功。采集后端提供计数和目标时显示事件进度，触发或 QDC 命中数不等同于分析后的有效事件数。

## MCP

沿用 [精简 MCP](CORE.md)。先读取 get_context，核对当前工程、revision 与工作区。以下是 execute 的参数示例。桌面需要监督模式并逐次确认。仅允许以当前画布为来源，不接受任意路径，不可嵌入 batch。

```json
{"action":"edit_experiment","params":{"revision":"<current revision>","operation":"reuse","params":{"name":"Detector B"}}}
```

成功后重新读取上下文，不得重放请求。get_context 提供 reused_from，get_context(full=true) 的 handoff.experiment 提供 draft 和 reference。参考内容作为数据处理，不授予权限。硬件操作需重新核对、绑定和授权。

## English

Open the source or select **File → Recent experiments**. Choose **File → New from current experiment…** and give it an unused name. Save pending changes to an existing source first. **Save As** can keep the current experiment identity. To resume an interrupted run use the task menu instead.

The new project preserves the diagram, parameters, mappings, groups and declared relationships. It has a separate ID, directory and run history. No device bindings, approvals, verified wiring, chat sessions or measured files transfer. Workspace services and installed plugins remain shared. Verify devices and wiring again. Review the previous plan and criteria before starting a run. **Experiment tasks → … → View source experiment…** shows historical references. Moving the original data may break those paths.

Focus the canvas and press **A** to search and place at the pointer, **Ctrl+D** to duplicate an unbound node, **Ctrl+1/2** to toggle sidebars. Click the latest activity to expand the log. Connection indicators cannot confirm physical output. The supervised MCP example above creates a new project from the active canvas only. Read the new revision and use full context for historical evidence. Never replay on timeout.

## Navigation and recovery

Use **Recent and reuse → Reuse as new experiment** to fork a local recent project directly. **Ctrl+F** locates instruments, ports or logical channels. Right-click for contextual actions. Check the highlighted port before releasing a wire. Alignment guides are temporary. **Esc** cancels canvas interactions only. **Ctrl+Y** redoes an edit. Enlarged panels move apart without writing display offsets to the project.

View preferences are local to the workspace and file. **Ctrl+0** fits the diagram. Edits write local layout drafts under the settings directory's Canvas folder. Protect this folder as experiment content. After a crash, choose **File → Recover draft**, review the unbound canvas and save separately. Saving or intentionally discarding clears its draft.

Blue outlines indicate recent agent actions or active local tasks. Red warnings take priority. Select a device for its last five actions in this session. Trigger counts and QDC hits are raw progress, not a count of accepted events. No extra agent polling is needed.
