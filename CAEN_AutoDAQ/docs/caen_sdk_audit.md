# CAEN SDK 审计

核对 [CAENDigitizer 官方库](https://caen.it/products/caendigitizer-library/)、[CAENComm](https://caen.it/products/caencomm-library/)、[WaveDump](https://caen.it/products/wavedump/) 及本机 Linux 发行包内官方头文件、ReleaseNotes 和样例。本机包版本不代表最新版本。

| 本机文件 | SHA-256 |
|---|---|
| CAENDigitizer-v2.17.3.tgz | 8337552f390c28f6a9dffed464d668eec07c83d5f2b68cabb77d957ef8592cf6 |
| CAENComm-v1.7.0.tgz | c71c3e5023c67b963b4431387d5ed509e2d76f3220a34e237f8fadc1aa46e47b |
| CAENVMELib-v4.0.2.tgz | 9049579e93fe074d8b8b91c1e58bd5ee6b48e21ffc28c20c60e935c747ab577f |

本地文件摘要用于复现。未获得厂商独立签名校验。实际动态依赖顺序为 CAENDigitizer → CAENComm → CAENVME → libusb。下列目录指本用户的 Linux HOME。使用其他厂商安装路径时通过 CMake 的 CMAKE_PREFIX_PATH、库搜索路径和系统链接器配置指定。

```text
~/.local/share/caen-autodaq/
  venv/
  sdk/CAENDigitizer-v2.17.3/include/
  sdk/CAENComm-v1.7.0/include/
  sdk/CAENVMELib-v4.0.2/include/
  lib/libCAENDigitizer.so -> 对应发行包 lib/x64/libCAENDigitizer.so.v2.17.3
  lib/libCAENComm.so      -> 对应发行包 lib/x64/libCAENComm.so.v1.7.0
  lib/libCAENVME.so       -> 对应发行包 lib/x64/libCAENVME.so.v4.0.2
  build/_caen_hw*.so
```

## 接口依据

当前 0.3.0 对 x740D QDC 只放行 SDK 返回 List 或 Mixed 且 ChargeAndTime 的采集请求，波形研究计划进一步要求 Mixed。其他模式禁止启动。请同时核对 [UM1935 对应条目与限制](SESSION_SAFETY.md)。下面的结构字段说明不代表允许在未知保存模式采集。

- CAENDigitizerType.h 中 DT5740 有统一的板卡枚举。类型表含 XX740、NotDPPFirmware 和 DPPFirmware_QDC。程序用 SDK 枚举校验，未通过图形、枚举数值顺序或固件版本字符串推断类型。
- 标准记录由 GetNumEvents、GetEventInfo、DecodeEvent 串联。每个有数据的通道一行。packet 和 packet_event 组成同步键，同一个硬件触发可对应多行。
- DPP 使用 MallocDPPEvents、GetDPPEvents、MallocDPPWaveforms 和 DecodeDPPWaveforms。CAEN_DGTZ_DPP_QDC_Event_t 包含 Format、TimeTag、Charge、Baseline、Pur、Overrange、SubChannel、Extras、扩展时间标志和波形指针。板端波形对象提供 Ns、单双迹、模拟及数字探针编号、两条模拟和四条数字迹指针。按头文件复制非空数组。通道列表索引与 SubChannel 分开存，需真机核对映射与各探针有效性。
- SDK 结构体中存在字段不保证每种格式都携带对应信息。sdk_charge、sdk_time_tag、sdk_baseline、extras 等是 SDK 结构值，未验证原始 Format 位效力前不可作物理结论。仅当保存参数支持对应量时提供规范化 charge 或 timestamp，未知模式保留原包和结构值。待以真实包核验可选字段、波形长度及基线有效位。
- CAEN_DGTZ_DPP_QDC_Params_t 提供门宽、前门、基线、保持、灵敏度、脉冲方向等定义。本版未发现等效的通用完整配置 getter。不从写入结构推导硬件当前值。未采用寄存器写入、手工通信协议或自定义 ABI。
- 当前重新解码在相同 SDK、板卡和可读配置下进行，不启动采集。SDK 解码依赖有效 handle，纯离线重解原始字节尚未解决。分析 HDF5 和导入 ROOT 完全不依赖设备。
