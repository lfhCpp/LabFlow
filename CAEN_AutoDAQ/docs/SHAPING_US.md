# 按微秒设置 CR–RC 成形时间

从 LabFlow 0.3.1 开始，单波形测量和采集预览中的 CR–RC 默认使用 **τ = 0.5 μs**。这里 τ 表示每级 RC 的时间常数 R₂C₂。CR 的 R₁C₁ 默认取相同值，也可以单独指定。m 默认 4，取值 1 到 16。PZ 默认关闭，开启后另填 Rₚ𝓏C₁。算法对应 Lu 等，JINST 21 (2026) P01018 第 3.7 节式 (3.4) 和 (3.5)。

这是一项软件参数约定。每级 RC 的时间常数与成形输出峰值出现的时间是两个量。若要对应一台指定模拟放大器的面板读数，应按该放大器的定义核实。

## 换算

等效采样点数 = τ（μs）× 有效采样率（MS/s）。递推滤波直接使用浮点系数，不对时间常数取整，也不改动波形采样点。

| 波形采样率 | 时间间隔 | 0.5 μs 等效点数 |
|---:|---:|---:|
| 50 MS/s | 20 ns | 25 |
| 62.5 MS/s | 16 ns | 31.25 |
| 500 MS/s | 2 ns | 250 |

请使用实际存储的波形速率。已做减采样的记录应填减采样后的速率。程序不根据板卡型号、事件时间戳或探针编号猜测时间轴。读取 CSV 或普通 HDF5 中的等间隔秒时间轴、文件或归档里的 dt_s 和 sample_rate_hz。只有 sample 序号时仍需速率。手填时基与记录冲突时拒绝计算。

## 工作台

在“单波形”或“波形与能谱”中选择 CR(PZ)–RC^m 和 μs。文件有时基时可留空采样率。手动输入按 MS/s，例如 62.5。设定 τ，CR 保持“跟随 τ”，或单独填写 CR。选择“采样点”可使用旧协议数值。梯形的上升和平顶长度仍以采样点为单位。



## Python、CLI 和 MCP

```python
from labflow import Shaper, crpz_rc, process

# fs_hz 来自实际波形的采样率
s = Shaper.from_us(sample_rate_hz=fs_hz, shaping_us=0.5)
result = process(samples, s, pre=pre, sign=1)
y = crpz_rc(result["corrected"], sample_rate_hz=fs_hz, shaping_us=0.5)
```

```bash
# 文件有时基时可省略 --sample-rate-msps
bash scripts/labflow waveform "$FILE" --trace "$TRACE" --pre "$PRE" --sample-rate-msps "$MSPS" --shaping-us 0.5
```

MCP 的 waveform_measurement 可省略 shaper 使用默认值。若需指定采样率，Python、JSON 和 MCP 均传 Hz，例如 62500000。协议的 reference 或 candidates 数组元素使用如下形式。

```json
{"kind":"crrc","shaping_us":0.5,"order":4}
```

可另填 cr_us、pz_us。旧字段 cr、rc、pz 始终是采样点，混用两种单位会报错。协议顶层可提供 sample_rate_hz 或 dt_s。二者均缺省时，研究使用归档时基。CAEN 监督采集计划使用 μs 成形时须先在协议里提供有效时基。验证前冻结文件包含实际使用的秒间隔、速率、μs 设定及等效点数。原有按点研究的冻结文件和清单可继续复核。

## 批处理和实时读数

0.12 起，Analysis Studio 批处理、MCP 的 analyze_waveforms 与 batch_analyze 可传入同一对象 `{"kind":"crrc","shaping_us":0.5,"order":4}`。每个归档分别解析时基，若文件都没有时基且采样率相同，可显式传入 sample_rate_hz。未知或冲突时该文件单列错误。保留成形波形时，输出 analysis/pc_crrc 或 analysis/pc_trapezoid 双精度数据。批量入口输出 comparison.html 和 comparison.json，逐文件提供单独报告。记录的 energy 或 charge 是标量，不能对它再次成形。

实时采集期间可用 get_display_analysis(points=0) 读取 WaveDAQ 选择的通道、波形、成形、谱和基线统计。points 取 1 到 8192 时附最近一条以成形峰为中心的波形片段，start 是从零起算的样点索引。服务协议 11 按文件与序号去重。查看 age_s 判断是否有新数据。谱保留最近至多 10,000 条抽样，换文件或修改成形配置后重新统计。QDC 电荷标量没有基线或波形。二维关联仅适用于带同步标识的双通道原始波形，时间差与符合幅度分别滚动保留。在线抽样可能跳过数据，不能据此估算绝对效率或结束有效事件采集。
