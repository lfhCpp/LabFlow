# CAEN & mesytec | 接入与验收 · Integration and acceptance

[持续输出、条件等待和电流告警 / Maintained outputs and alerts](SUSTAINED.md)

新增或修改插件后，按[插件交付清单 / Required capability report](DELIVERY.md)向用户报告可读、可控制、缺失功能与实测范围。

[自动监测、无回读设备和实验历史 / Background monitoring](MONITORING.md)

[逐型号控制范围、授权和限制 / Controls and limits](CONTROLS.md)

## 中文

在 Ubuntu 仓库根目录运行 `./LabFlow`，打开实验目录。旧目录按 Library.json 补齐新型号，保留同名文件。设备服务协议需要 20 或更新版本。如仍在运行旧服务，先结束任务并断开所有仪器，再用 `./LabFlow service stop` 退出旧服务。下次连接自动启动。新电脑先运行 `./LabFlow --install`。

1. 在仪器库按铭牌选择型号，拖入画布。双击查看端口、参数和资料来源。展开多通道节点可逐路接线。参数仅记录实验条件。
2. 有驱动时，打开连接管理，先选型号，再按下表录入实物并保存手动配置。设备编号由本地指定，不要把地址、密码写入型号文件。不要用通用 SCPI 识别。
3. 核对地址后连接，绑定画布节点。双击，开启监督模式后点「读取状态」。GUI、CLI、MCP 共用连接和最近一次查询。时间为本次顺序查询结束时刻，非同步采样。断线或状态未知时不要沿用旧读数。
4. 首次验收由现场人员逐通道核对铭牌、固件、面板状态、单位和回包。若不符，断开并保存脱敏回包供修订。尚未做实机验收。写入前另行核对限值和独立保护。复位、清告警与启动逻辑采集未实现。

| 型号文件 ID | 配置及读回 |
|---|---|
| n1410、n1419、n1470、n1471、n1471h | 只接受同名大写四路型号。USB 虚拟串口，8N1、CRLF，波特率按面板。实物顶层 board_address 填现场地址 0–31。核对数字序列号、型号、通道数和可选固件。MON 返回 CH0–3 的 VMON (V)、IMON (µA)、POL、STAT 以及联锁与告警原值。电压和极性分别保留。不要用采集卡 caen_usb 或 ET 型号替代。 |
| mhv4 | 型号 MHV-4。USB 串口 9600 8N1，serial 填操作系统枚举的 USB 序列号，固件留空。优先选稳定的 /dev/serial/by-id/ 路径。结束符先核对，界面预选 CR。连接只校验 USB 标识，不能证明型号。监测时要求字符回显，保留 RU、RI、RP 原始文本。未按设置命令的单位推算读数。未实现 MRC-1/MRCC。 |
| mpr16 | 标准差分版，DB25 输入、34 针双线输出，分别按 1–16 编号。BIAS、GUARD、PULSER、LV、RANGE 独立。量程和功耗档位须人工记录。BIAS 绝对值上限为 400 V，探测器允许值可能更低。警告不会断线或控制高压。 |
| n1081b | 型号 N1081B。TCP Socket 填内网 IPv4:8080，实际协议为 WebSocket。读版本时固件留空，写入前固定 identity.firmware 中的版本回复摘要。铭牌序列号仅作登记，每次人工核对地址。读取版本、A–D 功能与各区配置。未打开自动登录。 |

N1081B 使用明文 ws，仅在可信隔离网络使用。密码只放在运行设备服务的 Linux 用户目录 `~/LabFlow/Credentials/<IP>.password`，把占位符换成实际 IPv4。文件只含一行密码，由当前用户持有，权限 600。不要提交、同步或粘贴到聊天。

### CAEN N14xx 验证等级

五款电源复用 `n14xx` 驱动。设备配置的 instrument 仍为小写具体型号，model 仍为大写铭牌型号。各型号 JSON 的 n14xx 字段记录通道数、标称量程和 Vset 步进。设定步进不能代替测量精度或负载限值。

| 等级 | 范围与证据 |
|---|---|
| 手册已验证 · manual_verified | N1419、N1470、N1471。已按型号手册核对只读命令，尚未完成现场验收。 |
| 系列兼容待实测 · family_pending | N1410、N1471H。产品页确认 USB VCP，暂按系列协议解释四路回包。数值、单位、联锁和告警须逐项复核。任何身份或格式不匹配都应停止核对并断开。 |
| 实机已验证 · hardware_verified | 仅限操作者确认过的实物和固件。不会写入型号文件，也不会随其他同型号设备继承。 |

在仪器面板点击「读取状态」，现场对照型号、序列号、固件、四路电压电流及单位、极性、状态、联锁和报警。全部一致后，在五分钟内点击「记录实机验收」并确认。重新读取、换连接或超时后须核对最新读数。该操作只保存本地记录，不向电源发送命令。验收依据保存在实验根目录 `Devices/<id>.n14xx-acceptance.json`，由设备服务对照配置、定义、身份和固件。更换配置、脚本或固件后需重新验收。不要把验收文件当作可移植的厂家证书。

重新打开实验根目录时仅自动升级内容与旧版内置定义完全相同的文件。已编辑或删除的文件保持原样。旧实验快照保留原定义，若出现「驱动或定义待核对」，请在新画布使用新版节点，核对接线后重新绑定。

## English

Run `./LabFlow` on Ubuntu. Opening an existing experiment root adds missing new definitions once and preserves local files. Use service protocol 21 or later. Stop an older service only after finishing jobs and disconnecting devices. Drag the exact model onto the canvas. Expand to wire individual ports. For monitored models, choose the model in Connections, save a manual profile, connect, bind the node and double-click it. Enable supervision for **Read status**. Never use SCPI discovery for these models.

- **N1410, N1419, N1470, N1471, N1471H** require four channels, an exact uppercase model, numeric serial, optional firmware, top-level board_address (0–31), serial USB VCP, 8N1, CRLF and the panel baud rate. Returns voltage (V), current (µA), polarity, status, interlock and alarms via MON. All five use the n14xx driver. Keep the exact model ID in the device profile.
- **MHV-4** requires the USB descriptor serial, 9600 8N1 and an operator-verified terminator. CR is a starting assumption. Leave firmware blank. Identity is USB-only. The driver expects echo and preserves raw RU, RI and RP replies per channel. No bus master support.
- **MPR-16** models the differential version with 16 numbered pairs, bias, guard, pulser, supply and range. Record physical settings manually. Check the ±400 V bias limit and any lower detector limit. Wiring warnings provide no protection.
- **N1081B** uses WebSocket over TCP Socket at a private or link-local IPv4 address on port 8080. Verify the IP and label manually. Pin the version reply digest for control. Store the single-line password in the service user's `~/LabFlow/Credentials/<IP>.password` with mode 600. Use an isolated trusted LAN. Traffic is unencrypted. Reads version, functions and configuration for sections A–D.

No live acceptance yet. Compare each response with the front panel before use. The timestamp marks the end of sequential reads. See the controls matrix for supervised writes.

### N14xx verification

- `manual_verified` means the read commands were checked against model-specific manuals for N1419, N1470 and N1471.
- `family_pending` means N1410 and N1471H use the family protocol provisionally. Check every field and unit before relying on a reading.
- `hardware_verified` applies only to an accepted physical device. After **Read status**, compare the model, serial, firmware, four channels, units, polarity, status, interlock and alarms with the hardware. Use **Record hardware verification** within five minutes of that same read. The service stores the operator decision and readback under `Devices/<id>.n14xx-acceptance.json`. Changes to the profile, definition, driver fingerprint or firmware require another check. A connection alone never promotes a device.

Only pristine revision 1 definitions are upgraded. Previously saved diagrams retain their definitions. Rebind a new node after reviewing the wiring if an archived definition differs.

## CLI / MCP

Replace DEVICE_ID with a verified local profile ID. Run only with operator authorization.

```bash
./LabFlow devices models
./LabFlow device describe DEVICE_ID
./LabFlow device commands DEVICE_ID
./LabFlow device connect DEVICE_ID
./LabFlow device get DEVICE_ID identify
./LabFlow device get DEVICE_ID monitor
./LabFlow device disconnect DEVICE_ID
```

`devices models` lists model-level evidence offline. `device describe` and MCP `device_state` expose the effective level for a connected device. MCP `instrument_capabilities(instrument="n1470")` lists supported reads. `read_instrument(device="DEVICE_ID")` refreshes an existing connection. `driver_contract` validates documents offline. Templates in examples/ require local edits and are never installed automatically.

## 依据 · Sources

- CAEN technical manuals, MON tables and command framing for [N1419](https://www2.ph.ed.ac.uk/~td/DSSD/Information/N1419_rev5.pdf#page=33), [N1470](https://mobydick.mib.infn.it/brofferio/didattica/datasheet/caen_N1470_rev18.pdf#page=33), [N1471](https://www.cns.s.u-tokyo.ac.jp/gitlab/mitimasa/sharaq13/uploads/e94dfbb5ec71d6ba188d92adab0bf96c/N1471_rev25.pdf#page=33). [N1410](https://caen.it/products/n1410/) and [N1471H](https://caen.it/products/n1471h/) product specifications.
- mesytec [MPR-16 V8.0_06 p. 2](https://www.mesytec.com/products/datasheets/MPR-16.pdf#page=2) and [MHV-4 V4.0_02 p. 6](https://www.mesytec.com/products/datasheets/MHV-4.pdf#page=6).
- [CAEN N1081B](https://caen.it/products/n1081b/) and [Nuclear Instruments Python SDK](https://gitlab.nuclearinstruments.eu/public-repo/n1081/n1081b_sdk_python) 1.0.0, commit 2df2350, N1081B_sdk.py.
