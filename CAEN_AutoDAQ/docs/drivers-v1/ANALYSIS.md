# 波形与分析插件 / Waveform analysis plugins v1

[依赖检测、安装与离线迁移 / Plugin dependencies](DEPENDENCIES.md) · 新插件须交付同名 `.deps.json`，列明需单独获取的文件及许可。

[插件来源与许可 / Licensing report](LICENSING.md) · 插件交付须列出代码和素材来源、外部依赖、商用及再分发限制。

新增或修改插件后，按[插件交付清单 / Required capability report](DELIVERY.md)向用户报告可读、可控制、缺失功能与实测范围。

[精简 MCP](../CORE.md) · [动作与授权](ACTIONS.md) · [分析插件](ANALYSIS.md) · [数据源 Schema](source.schema.json)

算法放在实验根目录 AnalysisPlugins/<id>.py，每个文件独立。无需修改 LabFlow、驱动或 MCP 服务。参考 [baseline](../../python/labflow/AnalysisPlugins/baseline.py)、[crrc](../../python/labflow/AnalysisPlugins/crrc.py)、[trapezoid](../../python/labflow/AnalysisPlugins/trapezoid.py) 和 [插件 Schema](analysis.schema.json)。

## 输入

使用 get_capabilities(topic="plugins") 获取可用算法、信任状态及 source 的结构。source.path 须为 Linux 绝对路径，trace 是真实波形名、HDF5 数据集或 CSV 信号列。row 是从零开始的波形行号，不是触发编号。channel 可选，提供时检查通道身份。CSV 默认使用 seconds 时间列，可指定 time_column。HDF5 支持经归档的 LabFlow 文件和明确指定的一维或二维数据集。ROOT 先按现有流程导入归档。

get_data 的 waveform_window 用于已关闭 LabFlow 归档的分段访问。trace_window 接收 source、offset、count，返回相同的 labflow.waveform.v1 基本字段及源文件 SHA-256，每次最多返回 8192 点。通用适配器会读取整行并对文件做摘要，大型归档连续访问优先 waveform_window。不要把未知探针解释为 ADC，也不要仅根据板卡标称速率指定时间轴。sample_rate_hz 和 dt_s 只能来自有依据的记录，冲突会被拒绝。

## 插件文件

1. 顶层只定义一次字面量 SPEC。version 固定 1，id 与文件名一致。input 固定 labflow.waveform.v1，requires_clock 为布尔值。operation 使用 label 和 parameters，参数声明沿用仪器规范，禁止设备动作 policy。outputs 是输出字段名列表。
2. 定义 analyze(samples, metadata, parameters)。samples 是只读一维 NumPy 数组。metadata 包括来源、行号、单位、采样间隔、时基来源和摘要。parameters 是通过型号参数规则检查的字典。选填参数的默认值由脚本实现并写入结果。禁止在分析插件中连接仪器、请求授权或修改原始数据。
3. 返回字典，键与 outputs 完全一致，数据须为有限 JSON，最多 64 KiB。运行结果存入 Analysis 下的独立目录 result.json，包含算法指纹、参数、来源和结果。分析结果不自动满足实验验收条件。用 record 的 publish_result 登记运行内的相对路径。大规模研究与独立验证继续使用 run_analysis。
4. 发现文件时仅解析 AST、校验声明和编译语法，不执行代码。单文件上限 128000 字节，不能使用符号链接。发行版原样插件可直接使用，其他脚本需操作者核对源码和指纹后，在本机交互终端运行下列命令。Python 脚本与当前用户具有相同权限，没有沙箱。变更路径或源码需要重新审查。AI 不得自行授权。

```sh
./LabFlow agent core get_capabilities '{"topic":"plugins"}'
./LabFlow devices trust-analysis "$NAME" --sha256 "$DIGEST"
```

## 分析示例

在 analyze 中提交以下形式的请求。把路径、波形名、基线长度及极性替换为现场数据对应的值。此例要求归档本身包含可靠时基。

```json
{
  "operation": "plugin",
  "params": {
    "name": "crrc",
    "source": {"path": "/absolute/path/experiment.h5", "trace": "samples", "row": 0},
    "parameters": {"pre": 512, "sign": 1, "shaping_us": 0.5, "order": 4}
  }
}
```

CR-RC 的默认成形时间为 0.5 µs，按存储波形的采样间隔换算。trapezoid 的 rise 和 flat 使用采样点。两个算法均要求 sign 为 1 或 -1。baseline 只需 pre。不要把单条波形的高度或基线 RMS 当成能量分辨率。

## English summary

Put one trusted Python script per algorithm under AnalysisPlugins. Use a literal SPEC and analyze(samples, metadata, parameters). Discover source and plugin schemas with get_capabilities, then call analyze with operation plugin. Only use verified timing. Shaping is in microseconds for crrc and samples for trapezoid. Results include source and script fingerprints. Custom Python is unsandboxed and requires local review. This synchronous path is for short measurements. Use run_analysis for durable studies and independent validation.
