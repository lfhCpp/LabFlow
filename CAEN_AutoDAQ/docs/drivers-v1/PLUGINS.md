# Python 驱动与波形接口 / Python drivers and waveforms

## 给开发者和 AI

在连接管理选择“用 Codex 适配驱动”，填厂商、准确型号和要做的事。未指定时只读。先用 MCP 的 instrument_capabilities 检查已有能力。标准四段身份、无参数单条 SCPI 查询用 [JSON 示例](examples/meter.instrument.json)，无需代码。带参数动作或自定义协议参照 [DS1054Z 定义](examples/ds1054z_read.instrument.json) 和 [Python 协议](examples/rigol_read.py)。示例用于展示接入方式，尚未实机验收。

1. 阅读官方编程手册，记录链接、页码、固件、单位、端口、超时和风险。不要猜命令或实物信息。对照 driver_contract 返回的 schema 校验文件。工具只校验文档，不执行脚本。
2. list_devices 返回选定根目录。在其 Instruments/ 下放入 <id>.instrument.json，或用 propose_import 请求用户导入。选择 adapter 为 plugin，driver 填脚本基名，如 rigol_read。将独立 UTF-8 脚本写入 Drivers/rigol_read.py，限制 256000 字节，不用链接、路径或命令行字符串。定义和代码可分别审查，一个脚本可供多个型号使用。不要静默覆盖。
3. operations 的键是动作名，值包含 label 和 parameters。每个参数声明 key、label、type，可加 unit、required、minimum、maximum 或 choices。支持 integer、number、choice、boolean 和 text。不能占用 identify、start 等系统动作名。仪器顶层 parameters 只记录实验条件。无需改主程序、面板、MCP 或重新编译。
4. 每台实物单独保存 Devices/<id>.device.json。instrument 指向型号 id，model、serial 填实物准确值。可先留空 firmware 做只读识别，执行操作前须核实并保存准确版本。断开再改配置。禁止在脚本内写死地址、凭据或改设备固件。
5. 运行 ./LabFlow devices drivers 可离线检查语法与授权指纹。扫描仪器库、显示表单和查询能力均不执行脚本。首次手动连接时可展开详情审查，也可在本地终端用 ./LabFlow devices trust 型号ID --sha256 显示的指纹。仅现场人员可确认，AI 不得代签。代码、型号定义或根路径变化需要重新审查。换电脑只迁移 Instruments、Drivers、Devices 和必要的实验文件，目标机另装依赖并复核授权。
6. 将已连接实物绑定到画布，双击出现控制表单。AI 用 instrument_capabilities("ds1054z_read") 查看 read_transfer 参数，调用 device_call(实物ID, "read_transfer", {"field":"mode"})。第三方声明的所有操作均走监督模式，需桌面确认。CLI 等价调用如下，按实物替换 DEVICE_ID。

~~~bash
./LabFlow device commands DEVICE_ID
AUTODAQ_PERMISSION=supervised ./LabFlow device call DEVICE_ID read_transfer --params '{"field":"mode"}'
~~~

脚本在设备服务内以本机用户权限运行，**没有沙箱**。信任只锁定主脚本字节、路径与型号定义，不覆盖依赖、解释器或实物配置。避免导入工作目录下其他脚本。按安装本地程序的标准审查代码与依赖。连接、身份和状态钩子必须无写入副作用。监督弹窗不能限制恶意脚本。撤销时先断开并移走脚本，再移除本机 ~/LabFlow/DeviceSafety/Trusted-对应指纹.json，保留 Pending 文件。

## Driver API

Place a model declaration in Instruments/, the reviewed Python module in Drivers/ and each physical profile in Devices/ under the selected root. See the linked example above. Use local trust only for code you have reviewed. Scripts run unsandboxed as the service user. The service owns a single connection and executes only declared operations through device_call. Enabling supervision does not grant script trust.

| Hook | Contract |
| --- | --- |
| connect(stack, p) | Optional. Return the device, register release with ExitStack. Use the profile p.connection, bounded timeouts and read-only initialization. Defaults to PyVISA for visa_tcpip/visa_usb and a bounded ASCII query interface for tcp_socket/serial. Implement this hook for binary protocols or a vendor SDK over these transports. |
| identity(dev, p) | Return a JSON object with model, serial and firmware read from the device. Verify manufacturer, supported model and firmware. Never substitute expected profile values for measurements. |
| settings(dev, p, info) | Return stable nonempty JSON settings covering all affected state. Exclude changing counters. The service compares snapshots before and after approval, then records final state. |
| execute(dev, p, action, params, folder, cancel) | Dispatch explicit operation names only. Check channel limits and conditions again. Poll cancel.is_set(), enforce deadlines, validate readback and raise on failure. Save bulk data in folder. Return a JSON object up to 32768 serialized characters. |
| cleanup(dev, p, action) | Optional. Called even on failure inside the approved block. Implement bounded safe shutdown, verify it, raise on uncertainty. Never replay failed writes. |

Test identity first, compare readings to the panel, then confirm one bounded action and verify final state, cancellation and recovery. Keep hardware verification separate from schema checks. Review audit.jsonl and experiment.json. A timeout does not establish that a device stopped.

## 波形和可选后端 / Waveform support

- capture_frame 支持 Tek MDO3000/4000、RIGOL DS1000Z 和 Keysight InfiniiVision 3000T 的匹配型号。先停机并打开目标通道。参数示例 {"channels":[1,2],"fresh":false} 读取已停止的一帧。fresh=true 请求一次新触发。RIGOL 读取显示波形，若触发过快无法确认新一帧则拒绝标为新数据。传输设置保留，结束核对 STOP。
- upload_waveform 支持 Tek AFG31000 编辑内存和 RIGOL DG1000Z 易失存储。须先关闭全部输出。仅上传，不开启输出或设幅度、重放频率。RIGOL 可能切换至任意波形并插值，核对采样模式。Tek 全量回读，RIGOL 核对长度及五处码值。用 preview_waveform_upload 或以下命令离线核对源文件、区间、归一化与摘要。路径须在实验根目录内，CSV 默认列 seconds 和 volts，HDF5 选 trace 和从零开始的 row。缺少时间轴时须明确给出 sample_rate_hz。默认 normalized 要求 ±1，peak 按最大绝对值缩放，span 将最小最大值映射至 ±1。
- capture_events 支持 DT/VX 2730、2740、2745 的 Scope 固件，连接类型 dig2，地址仅填主机名或 IP。先核对 CUP、空闲状态、通道、记录长度、触发源和软件启动方式。参数示例 {"events":100,"timeout_s":30,"software_trigger":false}。使用已有板卡配置，软件触发需预先启用 SWTRG。按触发数停止，逐通道存行，解臂并排空到 STOP，尾部多余数据不入档。未实现 DPP 解码。禁止与官方软件并行占用。
- HDF5 容器沿用 caen-autodaq-1。统一读取接口 labflow.waveform.v1 含通道、时间间隔 dt_s、起点 x_origin_s、采样率、单位及设备信息，缺失信息保留空值。示波器区分 volts 和 scope_codes，Dig2 用 raw_adc、frame、trigger_id 和设备时钟 ticks。不得凭文件名推断时基或将探针当成 ADC。用 waveform_window 分段读取，每次最多 8192 点。

~~~bash
./LabFlow devices preview-upload generator --params '{"path":"/absolute/path/within/root/trace.csv","trace":"volts","scaling":"peak"}'
~~~

Dig2 is optional. Install the matching [FELib](https://github.com/caenspa/caen-felib) and [Dig2](https://github.com/caenspa/caen-dig2) shared libraries using the vendor instructions. Use the system loader path or the lib directory under AUTODAQ_HOME. In the LabFlow virtual environment install the [Python binding](https://github.com/caenspa/py-caen-felib) with the dig2 extra from the repository root.

~~~bash
source CAEN_AutoDAQ/scripts/env.sh
python -m pip install './CAEN_AutoDAQ[dig2]'
python -c 'import ctypes; from caen_felib import lib; print(lib.version, ctypes.CDLL("libCAEN_Dig2.so"))'
~~~

Bundled drivers are maintained in python/labflow/Drivers. The existing DT5740 acquisition SDK remains independent. LabFlow does not ship vendor binaries. Physical tests are pending for all new acquisition and upload paths.
