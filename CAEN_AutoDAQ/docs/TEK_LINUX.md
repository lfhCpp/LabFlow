# Linux 上的 Tektronix 仪器

代码位于 `python/labflow/tek.py`。只使用 PyVISA 的 `@py` 后端。尚未接入实机。离线验证命令如下。

```bash
source scripts/env.sh
python -m pytest -q tests/test_tek_guard.py
python -c 'from labflow.tek import describe; print(describe())'
```

## 接入与审批

0.7 首选在[连接管理](DEVICES.md)保存型号、VISA 地址、序列号和固件。旧版按类型寻址的命令仍使用以下环境变量。监督权限和信号源限值须在设备服务及客户端启动前设置。未填写的设备不会自动发现。只为获准访问的仪器设置白名单。

| 用途 | 示波器 | 函数发生器 |
|---|---|---|
| 完整 VISA 地址 | AUTODAQ_SCOPE_VISA | AUTODAQ_GENERATOR_VISA |
| 铭牌序列号 | AUTODAQ_SCOPE_SERIAL | AUTODAQ_GENERATOR_SERIAL |
| 已审核的固件标识 | AUTODAQ_SCOPE_FIRMWARE | AUTODAQ_GENERATOR_FIRMWARE |

允许 VXI-11 的 `TCPIP0::<host>::inst0::INSTR` 或 USBTMC 的 `USB0::<VID>::<PID>::<USB序列号>::INSTR`。USB 需要 PyUSB、libusb 和设备权限。PyVISA-py 打开 USB 接口时可能分离内核驱动，请先确认接口独占。各仪器须由现场人员独占管理，同用户串号锁不能排除其他控制器和前面板修改。

1. 核对连接、型号和序列号并获准查询后，显式调用 `probe("scope")` 或 `probe("generator")`。应用只发 `*IDN?`。按所用固件核查手册适用性，再把返回的完整第四段填入固件变量。
2. 主动操作还需要 `AUTODAQ_PERMISSION=supervised` 和本机逐次人工确认。调用者提供 `confirm(plan)`，向操作者完整展示仪器身份、原配置、拟执行的命令和限制。确认后再次核对身份及配置。切勿用固定真值代替人工确认。
3. 每次批准后在 `base` 下独立目录保存 `audit.jsonl`。动作结束或异常时尝试停止、回读、记录。若不能确认关断，立即在现场手动关断。保留新配置和停止状态，后续按审计记录人工恢复。取消仅在命令之间生效，通信超时可能延长等待。

## MDO3000 / MDO4000、B、C

先在面板选中所需电压通道，置 STOP、Sample 和 Normal 触发，确认触发电平、量程、时基、记录长度及 HEADER OFF。批准 `capture_scope` 后，每次单序列采集要求完成且计数为 1。超时按单次触发计算。保存从第 1 点开始的指定长度。标定或点数改变会中止采集。

`scope.h5` 中每行对应一次采集。通道从 1 计，`scope_codes` 为 RIBINARY 单字节有符号码，`volts` 为双精度伏值。电压等于 `(code - YOFF) * YMULT + YZERO`。仅接受 PT_OFF 为零的 Y 格式，时间轴为 `x_origin_s + i * dt_s`。首次验收须将实际通道、触发次数、时间轴和电压与前面板及仪器导出文件交叉核对。

参考 [Tektronix 077-0510-09](https://www.tek.com/en/oscilloscope/mso4000-dpo4000-manual/mdo4000c-mdo4000b-mdo4000-mso4000b-dpo4000b-and-mdo3000-0) 的 Acquisition 和 Waveform Transfer 章节。

## AFG31000

仅限现场值守。先确认实际 50 Ω 负载及被测端耐受范围，设置本机 `AUTODAQ_MAX_PEAK_V` 为获准的负载峰值上限，软件最高接受 0.5 V。该值只约束标称设置，不能保证实际端电压。初验使用匹配负载和独立测量仪器，先验证幅度、周期数、取消和关断，再连接实验对象。

- 预设 Basic、Burst Triggered、EXT，物理断开外触发输入，关闭全部通道输出、联动及叠加。设定正常极性、50 Ω、Vpp、CW、零偏置、零延迟和 DC 空闲电平。检查触发输出不会影响其他设备。
- `generator_step` 仅接受 SIN、SQU、RAMP，1 Hz 至 1 MHz，20 mVpp 至 1 Vpp，0.05 至 10 秒，且须对应 1 至 1,000,000 个完整周期。批准包含读取错误队列。配置并回读后才打开目标通道、发送一次 `*TRG`，等待标称时长后关闭并回读。
- 仪器负责限制每次突发的周期数。进程退出或断线仍可能使通道保持打开，额外触发可能再次输出。禁止无人值守。返回值 `emission_verified=false` 表示没有独立确认实际发波，不能据此统计有效事件或推断与其他仪器同步。

参考 [Tektronix 077-148-803](https://www.tek.com/en/signal-generator/afg31000-function-generator-manual/afg31000-series-arbitrary-function-generator-0) 第 95–100、137 和 169–171 页。
