# CoMPASS 功能边界审计

[CoMPASS 官方资料](https://caen.it/products/compass/) 将 x740D 列在兼容系列中。软件提供多板管理、通道相关、能量及时间选择、统计、波形和谱显示、ROI、扣背景与峰拟合、导出 ROOT 以及已保存数据回放。具体可用选项受硬件、固件和软件版本限制。通用页列出的 PSD、细时间或 PHA 能力没有逐项绑定到本机板卡。

| 任务 | 官方依据 | AutoDAQ 的处理 |
|---|---|---|
| 标准波形记录 | [DT5740](https://caen.it/products/dt5740/) 列有 WaveDump / WaveDump2 | 标准 UINT16 记录、软件成形、同触发相关。待核对启用组与通道映射 |
| 电荷积分 | [DT5740D](https://caen.it/products/dt5740d/) 与 [DPP-QDC](https://caen.it/products/dpp-qdc/) 对应 | 按 QDC 事件类型取电荷及可用探针，尚未用实物验证 |
| 硬件梯形及同时输出原始输入 | 官方系列页不足以确认 | 暂不提供硬件梯形假定和参数写入 |
| 真实文件 | 本机历史 ROOT 的 Data_R 树含 Board、Channel、Timestamp、Energy、Flags、Probe 及 Samples | 逐行导入，保留原命名含义并记录来源。未实现所有 CoMPASS 版本和二进制格式 |

没有在此环境发现可现场对照的 Linux CoMPASS 程序。以上是文档和文件结构审计。后续采用相同设备、固件、端接、时钟与触发条件，通过分开的运行比较通道、时标、选门及速率。不要让两套软件同时占用 USB。
