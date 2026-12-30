# 板卡与固件审计

**结论**　设备对 Linux 不可见。具体型号、序列号、ROC/AMC、FPGA 型号和版本、当前固件、授权有效性均未确认。看到过梯形图形不足以判定 DPP-PHA。

[DT5740 资料](https://caen.it/products/dt5740/) 描述 12 bit、62.5 MS/s 波形记录及全局触发。[DT5740D 资料](https://caen.it/products/dt5740d/) 另列 DPP-QDC 及 CoMPASS。两种产品均有 16/32 输入选项。[DPP-QDC 资料](https://caen.it/products/dpp-qdc/) 将支持范围限定在装有 EP3C40 AMC FPGA 的 x740D。其处理核心为时间门内电荷积分，提供自触发、定时与波形能力。产品兼容性不能代替固件读回。

| 问题 | 读取或检查方法 | 当前判断 |
|---|---|---|
| 型号和版本 | GetInfo 返回 ModelName、Model、FamilyCode、Channels、ADC_NBits、SerialNumber、ROC_FirmwareRel、AMC_FirmwareRel、PCB_Revision | 必须同时核对铭牌和硬件选件，SDK 的 DT5740 枚举本身无法证明 D 后缀 |
| 固件 | GetDPPFirmwareType 的返回码及枚举 | 非 DPP 与 QDC 有候选解码路径。其他固件、查询失败禁止采集。非 DPP 还需核对为标准波形记录 |
| 参数 | 读取组掩码、记录长度、触发模式、组偏置，标准模式读组阈值、极性、触发参与位、后触发和 ZS。QDC 尝试组预触发、通道阈值及极性、DPP 模式和探针 | 逐项保留不可用错误码。通道/组粒度待核对。不会为缺失参数填默认值 |
| 梯形、增益、基线恢复、保持时间与符合逻辑 | 按实物对应固件手册和 API 逐项核查 | 未确认可读写。未通过通用 SetDPPParameters 写入推测值。PC 成形与时间门完全独立 |
| 原始 ADC 与梯形 | 标准 DecodeEvent 的 UINT16 通道数据按 raw_adc 存。QDC 记录 SDK Trace1/2、数字探针和编号 | QDC 探针来源尚待核实。未标为 ADC 或硬件梯形。不能承诺两者同时存在 |
| 时间和能量 | 标准事件有触发标签、计数器和 pattern。QDC 读 TimeTag、Charge 等，并结合保存模式确认字段 | 不把积分解释为校准能量，不从 Extras 猜测精细时间。尚无真实包核对位字段 |
| 许可证 | 只记授权字段是否非空，现场比对官方工具和订购项 | 不能据此断定许可状态或运行时限 |

## 数据模式和资源

0.3.0 的 QDC 放行条件见 [会话保护](SESSION_SAFETY.md)。SDK 声明的通用模式不能替代 x740D 固件的专用限制。

- 标准记录模式适合保留逐通道波形。未开启零抑制时，解码样本净载荷估计为每个全局事件 2 × 实际启用通道数 × 点数，单位字节。16 ns 是标称采样周期，不能推定触发标签刻度或历史文件采样率。
- DPP 头文件定义 Oscilloscope、List、Mixed 和保存选项。List 适合只需积分和时间的场景。能否在当前固件使用 Mixed、是否同时输出完整未处理波形，必须比对读回及真实包。未实现模式切换。没有确认可独立使用的板载 Histogram 模式。
- 采集工作线程同步读块、原包提交、解码、追加并刷新。总内存包括 SDK 缓冲、原包副本、解码事件及 GUI 预览。存储含原包与解码列，不能仅按 12 bit 计算。按模式实测包字节、每秒行数、峰值 RSS、磁盘增长、计数跳变与长时间稳定性。暂无任何实测吞吐或无损保证。

验收步骤见 [接入指南](HARDWARE_INTEGRATION_GUIDE.md)。
