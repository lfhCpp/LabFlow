# 从通用 HDF5 波形矩阵导入

0.3.1 也能从文件或数据集读取 `sample_rate_hz` 属性，或给 import_series 传入同名参数。命令行使用 `--sample-rate-hz`。采样率与间隔如同时存在须一致。归档统一保存秒间隔，μs 成形方案在打开归档时解析。

在项目根目录执行 `source scripts/env.sh` 后，使用以下 Python 接口。变量由真实文件和实验记录提供。

```python
from labflow.series import import_series
from caen_autodaq.storage import verify

archive = import_series(path, base, dataset=dataset, channel=channel, unit=unit)
info = verify(archive, check_source=True)
print(info["rows"], info["metadata"]["source_sha256"])
```

- 每次选择一个自包含二维数据集。每行是一条同通道记录，每列对应一个采样点。指定数据集路径、真实通道号与幅度单位。无物理标定时可用 `stored samples`。外部链接、虚拟矩阵、非有限浮点值及标记为模拟的数据会被拒绝。
- 支持整数、float32、float64。写入本机字节序，保留数值和位宽，原始 dtype 见 `source_dtype`。不重采样。时间间隔 `dt_s` 以秒计，仅使用明确提供的参数或同名数值属性，未知时保留空值。文件或数据集声明的 channel、unit、dt_s 须与参数一致。
- 可指定从零开始的 `start` 和最大行数 `limit`。输出为新建的 `series_*/experiment.h5`，从本地行号 0 开始。元数据记录原文件路径、整文件 SHA-256、数据集路径和源行半开区间 [source_entry_start, source_entry_stop)。写入后核验封存完整性。
- 研究协议选择 `trace="waveform"`，使用相同通道和单位，board、probe 留空，flags_zero 关闭。矩阵无法提供原设备标志或探针身份。训练和验证使用相同数据集路径，确保记录来源和设置可比。

运行 `pytest -q tests/test_series.py` 前将 `AUTODAQ_REAL_H5` 指向本机已导入的真实 CoMPASS 归档。测试将实测记录无损转排为临时矩阵，与归档回读值逐点比较。浮点测试来自相同记录的无损类型转换，未验证其他仪器的原生文件。
