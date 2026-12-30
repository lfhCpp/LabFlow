# CAEN & mesytec | 接入与验收 · Integration and acceptance

## 中文

在 Ubuntu 仓库根目录运行 `./LabFlow`，打开实验目录。旧目录按 Library.json 补齐新型号，保留同名文件。设备服务协议需要 13 或更新版本。如仍在运行旧服务，先结束任务并断开所有仪器，再用 `./LabFlow service stop` 退出旧服务。下次连接自动启动。新电脑先运行 `./LabFlow --install`。

1. 在仪器库按铭牌选择型号，拖入画布。双击查看端口、参数和资料来源。展开多通道节点可逐路接线。参数仅记录实验条件。
2. 有只读驱动时，打开连接管理，先选型号，再按下表录入实物并保存手动配置。设备编号由本地指定，不要把地址、密码写入型号文件。不要用通用 SCPI 识别。
3. 核对地址后连接，绑定画布节点。双击，开启监督模式后点「读取状态」。GUI、CLI、MCP 共用连接和最近一次查询。时间为本次顺序查询结束时刻，非同步采样。断线或状态未知时不要沿用旧读数。
4. 首次验收由现场人员逐通道核对铭牌、固件、面板状态、单位和回包。若不符，断开并保存脱敏回包供修订。尚未做实机验收。没有高压开关、设置、复位、清除告警或启动逻辑采集的命令。

| 型号文件 ID | 配置及读回 |
|---|---|
| n1419、n1470、n1471 | 只接受同名大写四路型号。USB 虚拟串口，8N1、CRLF，波特率按面板。实物顶层 board_address 填现场地址 0–31。核对数字序列号、型号、通道数和可选固件。MON 返回 CH0–3 的 VMON (V)、IMON (µA)、POL、STAT 以及联锁与告警原值。电压和极性分别保留。不要用采集卡 caen_usb 或 ET 型号替代。 |
| n1410、n1471h | 四路 SHV 接线。缺少对应固件协议证据，未启用串口。 |
| mhv4 | 型号 MHV-4。USB 串口 9600 8N1，serial 填操作系统枚举的 USB 序列号，固件留空。优先选稳定的 /dev/serial/by-id/ 路径。结束符先核对，界面预选 CR。连接只校验 USB 标识，不能证明型号。监测时要求字符回显，保留 RU、RI、RP 原始文本。未按设置命令的单位推算读数。未实现 MRC-1/MRCC。 |
| mpr16 | 标准差分版，DB25 输入、34 针双线输出，分别按 1–16 编号。BIAS、GUARD、PULSER、LV、RANGE 独立。量程和功耗档位须人工记录。BIAS 绝对值上限为 400 V，探测器允许值可能更低。警告不会断线或控制高压。 |
| n1081b | 型号 N1081B。TCP Socket 填内网 IPv4:8080，实际协议为 WebSocket。固件留空。铭牌序列号仅作登记，每次人工核对地址。读取版本、A–D 功能与各区配置。未打开自动登录。 |

N1081B 使用明文 ws，仅在可信隔离网络使用。密码只放在运行设备服务的 Linux 用户目录 `~/LabFlow/Credentials/<IP>.password`，把占位符换成实际 IPv4。文件只含一行密码，由当前用户持有，权限 600。不要提交、同步或粘贴到聊天。

## English

Run `./LabFlow` on Ubuntu. Opening an existing experiment root adds missing new definitions once and preserves local files. Use service protocol 13 or later. Stop an older service only after finishing jobs and disconnecting devices. Drag the exact model onto the canvas. Expand to wire individual ports. For monitored models, choose the model in Connections, save a manual profile, connect, bind the node and double-click it. Enable supervision for **Read status**. Never use SCPI discovery for these models.

- **N1419, N1470, N1471** require four channels, an exact uppercase model, numeric serial, optional firmware, top-level board_address (0–31), serial USB VCP, 8N1, CRLF and the panel baud rate. Returns voltage (V), current (µA), polarity, status, interlock and alarms via MON. N1410 and N1471H support wiring only.
- **MHV-4** requires the USB descriptor serial, 9600 8N1 and an operator-verified terminator. CR is a starting assumption. Leave firmware blank. Identity is USB-only. The driver expects echo and preserves raw RU, RI and RP replies per channel. No bus master support.
- **MPR-16** models the differential version with 16 numbered pairs, bias, guard, pulser, supply and range. Record physical settings manually. Check the ±400 V bias limit and any lower detector limit. Wiring warnings provide no protection.
- **N1081B** uses WebSocket over TCP Socket at a private or link-local IPv4 address on port 8080. Verify the IP and label manually. Leave firmware blank. Store the single-line password in the service user's `~/LabFlow/Credentials/<IP>.password` with mode 600. Use an isolated trusted LAN. Traffic is unencrypted. Reads version, functions and configuration for sections A–D.

No live acceptance yet. Compare each response with the front panel before use. The timestamp marks the end of sequential reads. No output control or configuration writes are supported.

## CLI / MCP

Replace DEVICE_ID with a verified local profile ID. Run only with operator authorization.

```bash
./LabFlow device commands DEVICE_ID
./LabFlow device connect DEVICE_ID
./LabFlow device get DEVICE_ID identify
./LabFlow device get DEVICE_ID monitor
./LabFlow device disconnect DEVICE_ID
```

MCP `instrument_capabilities(instrument="n1470")` lists supported reads. `read_instrument(device="DEVICE_ID")` refreshes an existing connection. `driver_contract` validates documents offline. Templates in examples/ require local edits and are never installed automatically.

## 依据 · Sources

- CAEN technical manuals, MON tables and command framing for [N1419](https://www2.ph.ed.ac.uk/~td/DSSD/Information/N1419_rev5.pdf#page=33), [N1470](https://mobydick.mib.infn.it/brofferio/didattica/datasheet/caen_N1470_rev18.pdf#page=33), [N1471](https://www.cns.s.u-tokyo.ac.jp/gitlab/mitimasa/sharaq13/uploads/e94dfbb5ec71d6ba188d92adab0bf96c/N1471_rev25.pdf#page=33). [N1410](https://caen.it/products/n1410/) and [N1471H](https://caen.it/products/n1471h/) product specifications.
- mesytec [MPR-16 V8.0_06 p. 2](https://www.mesytec.com/products/datasheets/MPR-16.pdf#page=2) and [MHV-4 V4.0_02 p. 6](https://www.mesytec.com/products/datasheets/MHV-4.pdf#page=6).
- [CAEN N1081B](https://caen.it/products/n1081b/) and [Nuclear Instruments Python SDK](https://gitlab.nuclearinstruments.eu/public-repo/n1081/n1081b_sdk_python) 1.0.0, commit 2df2350, N1081B_sdk.py.
