# 归档来源和恢复

[跨客户端数据访问](PLANNING.md) 支持通过 waveform_window 分页读取已关闭归档，返回 [waveform.schema.json](waveform.schema.json) 所列字段。

## 导入 CoMPASS Data_R

```python
from caen_autodaq.storage import import_root, verify

path = import_root("/path/to/Data.root", "data", limit=257, start=31)
info = verify(path, check_source=True)
print(info["metadata"]["source_sha256"], info["source_verified"])
```

start 为原始树中从 0 开始的入口号，包含起点，终点不包含在内。limit 为最多导入的行数。每个输出文件的 event_id 从 0 重新编号。原始入口号等于 source_entry_start + event_id。source_entry_stop 记录裁剪到实际树末尾的终点。重复出现的标量值和时间戳按树内顺序保留，不能仅凭数值相同判断为重复物理事件。

metadata 保存来源路径、大小、修改时间、完整文件 SHA-256、ROOT UUID、树路径及周期、列清单、总行数和上述范围。比较两个区间是否共用数据时要核对文件摘要、树和原始区间。仅有 HDF5 路径不同不能证明独立采样。每次导入需顺序读取整份原文件以计算摘要，再按每批最多 128 行读取指定区间。读取前后核对原文件状态，全程只读。Samples 保留源整数精度，不推断探针类型。缺少的字段不生成默认值。

## 结构与验证

每条有观测值的通道记录一行。标量连续时按行号存储，有缺失时使用同名加 _id 的索引。波形按各自的 event_id、offset、length 和 values 保存。重复行索引、错位或截断均拒绝。查询稀疏字段使用二分定位。采集列按块使用 LZF、shuffle、Fletcher32。原包先提交再解码。归档成功关闭时写入列摘要清单，覆盖事件、波形、包字节及索引、日志和元数据。摘要用于识别意外变化，不能证明来源真实性。

verify(path) 检查提交范围、索引、长度、包摘要、可用的列摘要及逐行字段。返回 integrity 为 datasets-sha256-1 表示完成列清单验证，legacy 表示旧格式无清单，prefix 表示异常后只有可读提交前缀。check_source=True 还会重新读取原始 ROOT 或普通 HDF5 矩阵，校验文件身份并对照所选区间内的全部样本。缺少来源摘要的旧文件无法执行该项检查。

verify(path, recover_to="new.h5") 复制已提交的包和行，保留原归档状态及日志。先在目标目录创建临时副本，重新校验后使用硬链接发布，拒绝覆盖同名文件，目标文件系统需支持硬链接。恢复后 closed 只表示复制完成，仍需查看 metadata.source_state。不能恢复无法打开的 HDF5 文件、已损坏的已提交块或尚未落盘的数据。

## 验证范围

在 WSL Ubuntu 上使用 ~/Work/Caen/Data.root 的小区间执行 tests/test_storage_integrity.py 及既有 test_import_recover，10 项通过。包含来源核对、分批列投影、稀疏索引、失败副本、截断与重复索引拒绝，以及覆盖保护。另验证历史 4096 行归档按 legacy 读取。所有破坏性检查仅作用于临时副本，未修改原文件。未测试断电、真实板卡传输或满速写入。
