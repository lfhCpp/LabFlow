# 会话与归档验收边界

本机 Linux 的 CAENDigitizer 2.17.3 和 CAENComm 1.7.0 已链接并读回版本。设备未打开。USB 文件锁仅协调同一用户的 AutoDAQ 进程，仍需人工确认板卡空闲。采集与重解码独占会话。阈值写入前检查授权、序列号、配置与旧值，写后回读。禁止推断未能读取的配置。

本机 CAEN UM1935 Rev.22 印刷页 48、78、79 分别给出标准记录减采样、QDC 模式限制和六路探针编号。x740D QDC 仅允许 SDK 报告 List 或 Mixed 且保存参数为 ChargeAndTime。若 SDK 返回其他值，停止并核对。设备、模式、探针语义均待实机验证。

Session.start 保留 seconds、serial，增加可选 target_events 和 idle_timeout_s。标准模式按全局触发计数，QDC 按通道命中计数。达到目标后保留完整末包，excess_events 记录超额。均不代表筛选后有效数。标准计数器重复、倒退或跳号保留示例，未假定回卷位宽，不推断丢失总数。限时只在 SDK 调用间检查，无法中断挂起的驱动。零事件、超时、未达到指定目标和读出异常会报错。

检查 Run 内 operations.jsonl、HDF5 的 run_summary 属性、归档状态和停止确认。停止失败后需人工检查。测试覆盖锁、参数拒绝与未连接保护，不覆盖硬件启停、包解码、时序或吞吐。
