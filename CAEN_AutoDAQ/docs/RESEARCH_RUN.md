# 从历史波形到可复核的实验报告

在 LabFlow 任务面板新建计划，或在 Codex 里说明文件、测量目的和判据，由 Codex 申请建立记录。只读预检可单独执行。离线研究使用工作台进程托管，切换 Codex 客户端时保持工作台打开。已有实验从「任务 → … → 运行历史与报告」按运行选择。

## 给 Codex 的工作说明

> 先读取当前实验 ID 和最近的任务，核对接线、测量通道、波形来源、时基与单位。只用已有归档，禁止操作设备。列出能直接确认的事实与仍需核实的设置。按预先确定的筛选、峰区和质量要求，比较参考梯形与 0.5 μs CR–RC⁴。目标为 10,000 个通过筛选的验证事件。冻结候选参数，在未使用区段复验，分开报告各段有效数、峰区计数、分辨率及不确定度。若只有同源数据，说明还缺新采集验证。核对事件账本和报告后再结束记录。

实际使用需指定归档及适用于当前信号的协议。请勿将历史示例的量程、采样率、极性、阈值或峰区直接套用到其他仪器。

## 可复用的调用顺序

| 步骤 | 接口与判断 |
|---|---|
| 接续 | get_experiment_context、experiment_tasks 核对实验 ID、画布版本、运行 ID、当前分析和最近 50 条分析摘要。run_history 按实验 ID 分页取运行目录。 |
| 确认输入 | describe_archive(path) 汇总关闭的 LabFlow HDF5 归档中的板号、通道、探针、波形和单位。通道计数可能包含无波形事件。 |
| 检查统计量 | preflight_study(path, protocol, validation_path) 校验文件、时基、训练段和验证段的行范围。upper_bound 只考虑匹配、波形存在性和标志。筛选后有效数可能更低。检查 blockers 和 warnings。未在预检中选形或拟合。 |
| 建立记录 | 桌面启用逐次确认，申请 create_run。每行一个步骤。用 set_step 按从零开始的序号更新。建立记录本身不启动硬件。 |
| 提交 | run_analysis(run_id, kind, params, request_id) 返回 job_id。可提前生成 UUID 作为 request_id，连接中断后原样重发会返回原任务。改变参数请使用新的编号。 |
| 监控 | analysis_status(run_id, job_id) 返回阶段和扫描进度。仅查询当前记录或最近一次记录。暂停或停止会请求取消托管分析，恢复计划不会重算。单独终止分析用 cancel_analysis。长文件核验或导入期间可能要等到下个可取消点。 |
| 复核 | 核对 result、audit、决策与有效数。completed 表示研究完成，inconclusive 仍可有合格的审计记录。目标不足或拟合未通过不得宣称改进。 |
| 结束 | finish_run 后打开 Report/LabFlow.html。audit_run(directory, recompute=true) 从归档重新计算每一项托管研究并核对冻结复验关系。已取得足够证据才报告结论。 |

## 分析类型

- study 接受 path、protocol 及可选 validation_path。文件路径使用 WSL 绝对路径。两段同文件时省略 validation_path。protocol 为完整 JSON 对象，示例见 [0.5 μs 协议](../configs/lu-0.5us.json)。
- replicate 接受 parent，值为首次分析 result.folder。选择 later=true 使用同一文件后段，或传入 validation_path 使用其他关闭归档。两者只能选一个。训练结果、增益、滤波器和候选选择必须重现，复验波形不得重复。
- campaign 接受完整文件实验方案，支持 ROOT、已关闭归档和有明确数据集的 HDF5 矩阵。按实际绝对路径改写 [样例](../configs/lu-campaign.json) 中的文件名。设备采集流程使用另行批准的现场控制接口。

原有 start_study 和 study_status 面向同一个 MCP 进程，重连场景优先用 run_analysis。工作台重启时保留已有文件和历史记录。异常中断的任务不会在重启时自动重做。

## Windows CLI 复核

从项目根目录运行，下面的命令只读当前工作台记录和已结束的运行。PowerShell 通过 UTF-8 标准输入传递 JSON。

```powershell
$OutputEncoding = [Text.UTF8Encoding]::new($false)
[Console]::OutputEncoding = $OutputEncoding
$state = .\LabFlow-CLI.cmd agent experiment_tasks | ConvertFrom-Json
@{experiment_id=$state.experiment.id} | ConvertTo-Json -Compress |
    .\LabFlow-CLI.cmd agent run_history -
$directory = $state.experiment.last_run.directory
if ($directory) {
    @{directory=$directory; recompute=$true} | ConvertTo-Json -Compress |
        .\LabFlow-CLI.cmd agent audit_run -
}
```

## 核查范围

每个 Analysis/Job_… 目录保留 request.json、status.json 以及独立研究目录。工作台记录上下文与请求的 SHA-256，报告登记去重。audit_run 核对上下文、请求、任务归属、已登记文件存在性及托管研究。用户自行登记的外部文件只检查存在性。旧运行没有上下文摘要时可单独使用 audit_study。摘要不能证明文件作者或现场接线。详见[研究结果复核](REPRODUCIBILITY.md)。

统计时区分扫描行数、通过筛选的事件数和峰区条数。时基来自协议时应注明依据。只有具备实际标定与探针语义才可将相对峰宽用于仪器能量分辨率结论。旧研究的重复回放不会增加独立样本量。

## 先查证据，再决定下一步

1. 现场检查波形时打开 WaveDAQ，读取 get_display_analysis。结果不可用或 age_s 过大时先检查通道、选中探针、采样率及采集状态。不要为了刷新画面自行发触发。
2. 采集停止后查询 run_files，分别记录原始事件及其单位、解码行数、完整性和停止原因。发现异常时保留现场日志。若只需比较若干文件，使用 batch_analyze 查看逐文件报告，禁止将选中行数直接当成有效事件数。
3. 进入正式验证前，使用 describe_archive 与 preflight_study。研究任务用 run_analysis 托管。普通批处理是同步调用，客户端中断后需先核实文件，不具备托管作业的请求去重和自动登记。工作台意外退出时使用[中断接续](TASKS.md)。

## 预先约定完成条件

在新建计划时可勾选「约定波形研究验收条件」。Codex 可在 create_run 中使用同一组 requirements，桌面确认框显示实际条件。以下对象适用于本项目历史复算示例，波形名和峰区下限应按具体实验核实。

```json
{
  "channel": 0,
  "trace": "samples",
  "min_valid": 10000,
  "min_roi_entries": 200,
  "verification": "replicate",
  "require_interval": true
}
```

| verification | 所需证据 |
|---|---|
| holdout | 一项本次运行登记的研究，使用留出验证段 |
| replicate | 首段研究及同一运行内直接引用它的冻结参数复验。允许同源不重叠后段 |
| separate_archive | 首段研究及另一来源归档的冻结参数复验。核对来源、输入摘要及重复波形。不同归档本身不能证明重新采集或统计独立性 |

每段必须独自达到约定的有效事件下限和该研究协议目标，且参考与候选两套拟合都通过，各自满足峰区计数。require_interval 默认开启，需要候选减参考的分块区间。是否改善不影响完成判定。按登记顺序选第一个有研究结果的原研究、首个来源符合的直接复验。无结论结果不能由其后的更好结果覆盖。如需修改条件，结束原记录并另立计划，保留未通过的证据。未启用该选项时仍可记录接线、连接排障和普通分析。

experiment_tasks.acceptance 给出缺项、任务编号及各段计数。托管作业结束时保存回执摘要。finish_run 的 completed 在证据不足时拒绝结项，failed 和 cancelled 保留结果。启动时约定存入 Metadata/requirements.json。结项快速检查回执、请求、清单、摘要和报告。对原始输入和完整分析文件的复查应运行 audit_run。此机制不认证人员身份，亦不防范有目录写权限的人整体替换档案。

## 换电脑后复核

在原电脑调用 audit_run(directory, local_only=true) 检查研究输入和上游研究是否均在当前运行内。可先在普通模式查看 external_inputs。复制包含 Raw、Analysis、Metadata、Report、Logs、Figures 与 run.json 的整个运行目录，保留运行目录名。若有接续关系，一起复制对应的旧运行目录。保留原始路径和文件内容，不改写请求。到新位置执行 audit_run(directory, recompute=true, local_only=true)。原来位于运行目录内的输入优先按相对位置核对，缺失时直接失败。relocated 列出重新定位的路径。运行外的输入不会自动打包，严格模式遇到此类依赖会拒绝。外部 ROOT 来源以及新仪器连接配置需要单独管理。

复制实验历史不代表转移 Codex 账号、硬件配置、授权或操作权限。

## 分段核查

0.14 起，每项具有验证账本的新托管作业自动输出 validation.html 和 validation.json，运行总览提供入口。review_validation(folders, blocks=8, target=None, export=False) 可单独复查 1–6 个研究文件夹，另存报告需指定 export=true。先核对归档行、通道及探针，有效事件按首项排除原因统计。按记录行号等分，横轴并非物理时间。每段基线、RMS 统计匹配波形，含被排除行。可用 row_examples 返回的原始行号复查波形。分段外推只在条件不变时具有参考意义，不能直接设置触发数。该接口核对内部账本，原始来源和复验关联请用 audit_run 核实。

describe_archive 按波形字段抽查开头最多 12 条，preflight_study 仅检查训练段前 12 条符合基本字段要求的波形，分段报告检查验证账本所存示例。检查每条前 2048 点中非恒定、至少 64 点的片段，若从第 0 点起每对存储值均相等则提示。重复点不能单独确定真实采样率，未做自动去重或时间校正。
