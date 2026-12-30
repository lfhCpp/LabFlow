# 研究结果复核

在 Linux 项目根目录执行。将 `AUTODAQ_REAL_STUDY` 设为已完成的研究目录。以下示例对应本机历史 CoMPASS 数据。

```bash
source scripts/env.sh
export AUTODAQ_REAL_STUDY=/path/to/verified-study
python - <<'PY'
import json, os
from labflow.audit import audit
print(json.dumps(audit(os.environ["AUTODAQ_REAL_STUDY"], recompute=True), indent=2))
PY
pytest -q tests/test_study_audit.py
```

`audit` 只读文件，不连接仪器。失败抛出 `ValueError`。返回的 `ok` 仅表示核查通过，研究结论还取决于 `status`。样本不足或质量检查未通过时，研究仍可通过一致性审计。

| 调用方式 | 检查范围 |
|---|---|
| `audit(folder, check_inputs=False)` | 逐文件 SHA-256、协议、日志顺序、分区、跨区波形指纹、互斥剔除原因、截止行、阈值、增益、候选排序和冻结参数。根据存储的成形幅度重拟合，核对直方图、拟合曲线、逐块删除估计和区间。 |
| `audit(folder)` | 另按 `summary.json` 中的路径核对输入 HDF5 的 SHA-256、归档完整性和元数据。 |
| `audit(folder, recompute=True)` | 另按原行序重读训练和验证区间，包括跳过的源行。逐条比对身份、波形指纹、基线、峰高、堆积、成形幅度和噪声。此模式必须启用输入检查。 |

审计独立执行筛选和统计流程，复用读取、数字成形及峰拟合函数。浮点拟合和回放数组允许相对误差 1e−8、绝对误差 1e−10。复现时参照 `summary.json` 的运行环境。需要复核 ROOT 转换时，另用 `caen_autodaq.storage.verify(path, check_source=True)` 对照原始 Data_R。保留原始文件及外部记录的 `manifest_sha256`，目录内的哈希清单无法认证来源或证明实际采集时序。
