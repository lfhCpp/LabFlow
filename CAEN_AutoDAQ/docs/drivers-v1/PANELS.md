# LabFlow 实物示意图协议 v1 / Instrument illustration contract

[插件来源与许可 / Licensing report](LICENSING.md) · 插件交付须列出代码和素材来源、外部依赖、商用及再分发限制。 面板使用原创简图和普通型号文字，禁止厂商 Logo。Use original drawings without vendor logos.

新增或修改插件后，按[插件交付清单 / Required capability report](DELIVERY.md)向用户报告可读、可控制、缺失功能与实测范围。

[自动监测、无回读设备和实验历史 / Background monitoring](MONITORING.md)

[JSON Schema](panel.schema.json) · [MHV-4 完整清单](../../python/labflow/Panels/mhv4/front.json) · [面板图片](../../python/labflow/Panels/mhv4/front.png)

## 给生成插件的 AI

读取 Instruments/<id>.instrument.json 的 ports 和 driver_contract 返回的 panel 结构。先按确切型号、选件和硬件版本查厂商正背面照片、端口图和手册。将资料作为参考，绘制正投影视图，保留外形、接口顺序、旋钮、按键、指示灯和型号。避免透视、眩光和背景。不要在底图画亮灯、有效读数、已接线状态或虚构端口。无法核实的细节留空。原始照片和授权另行管理。

交付独立目录 Panels/<id>/，其中 front.json 与 front.png 是主视图。可选 back.json 与 back.png。只有主视图时可并排绘制正背面，清楚标明方向。面板文件不包含设备地址、命令、脚本或授权，替换图片不会改变控制驱动。把文件拷入实验根目录，重新扫描或缩放画布即可。没有面板时保留普通卡片。已存在的面板不会被初始示例覆盖。

## 清单字段

| 字段 | 规则 |
| --- | --- |
| format | 固定为 labflow.panel.v1 |
| instrument | 必须等于目录名及型号 id。多个实物共用同一套图 |
| side | front 或 back，与 JSON 文件名一致 |
| file | 当前目录内的 PNG、JPEG 或 WebP 文件名，小写扩展名。推荐透明背景 PNG，最终像素方向与显示方向一致。禁止路径、链接及脚本。文件不超过 32 MB、5000 万像素 |
| sources | 厂商资料链接、版本或实物来源说明，至少一项 |
| points | 对象。键精确匹配 ports[].name，值是归一化坐标 [x,y]。左上为 [0,0]，向右、向下增大，右下为 [1,1]。以整幅图含透明留白的宽高计算。不得使用通道序号代替端口名、重名或重叠坐标 |
| displays | 可选的只读显示区数组。每个元素含 field、rect，可带 source、channel、mode、unit、polarity。rect 为 [左,上,宽,高]，同样归一化。宽高必须大于零，整个框必须在图内 |
| waveform | 可选对象，包含归一化 rect，绘制最近一次归档电压波形的局部预览 |
| max_age_s | 1 到 300 秒，默认 30 秒。超过后隐藏数字并显示过期 |

端口优先取插座中心。密集排针可用引线把热点移到放大的独立标注上。图中没有对应端口定义的 USB、拨码开关、旋钮、指示灯等仅作示意。屏幕点击、拖线均不产生设备命令。电气兼容性、引脚定义和现场状态始终按实物核对。

## 读数绑定

显示区只读取设备服务快照。field 是一个原样匹配的字段名，允许 SCPI 冒号，禁止表达式和索引路径。mode 可用 number（默认）、text（短文本）、flag（仅 0/1 或 OFF/ON）和 count（列表或对象长度）。只有 number 能带 unit 或 polarity。

| source | 数据及匹配方法 | 示例 |
| --- | --- | --- |
| channel（默认） | last.settings.channels 中按整数 channel 查找。只有该来源需要且允许 channel | [N1419](../../python/labflow/Panels/n1419/front.json) 的 VMON_V、IMON_uA |
| settings | last.settings 的键 | [AFG](../../python/labflow/Panels/generator/front.json) 的 SOUR1:FREQ、SOUR1:VOLT、OUTP1:STAT |
| acquisition | 服务 acquisitions 按型号和绑定序列号索引的 last.acquisition | DT5740 的 stage、events 和全程平均 mean_rate，事件口径取决于固件 |
| capture | 最近完成操作的 panel_capture.capture | Dig2 的 events |

设备服务协议 18 将实时 observation、人工读取 last、采集状态 acquisitions 和波形 panel_capture 分开。状态读取不会覆盖已采集的波形。优先使用 observation，超过 monitor.ttl_s 或 max_age_s 即隐藏，不回退到旧数据。采集会话时间表示服务状态快照时间。示波器的 waveform 取已关闭的实测 V 波形，单通道取末次，多通道取第一条，最多前 8192 点压缩为最多 160 组最小最大值。自适应纵轴，仅供预览。面板下方标注通道、原始总点数与时间。读取失败不改变采集结果。

N14xx 的 BDILK 和 ALARM 显示驱动原始返回。MHV-4 仅显示单位明确的读数。信号发生器 LEVEL 保留设备设置的原文，不假设 Vpp。N1081B 显示读到的逻辑分区数。MPR-16 和五个通用模块只展示接口与参数记录状态。多针接口的 CHANNEL MAP 是逻辑通道展开图，请另查实物针脚图。

型号、身份、连接和带时区的 last.at 必须匹配当前有效会话。不得用设定值冒充实测值。普通数值字段的单位必须由驱动预先核实，界面不做倍率换算。以 _raw 结尾的字段必须在返回文本中包含相同单位，例如数字后直接带 V 或空格加 V。极性字段只接受 + 或 -，或使用读数显式符号。符号冲突、单位不明、数据缺失或过期时显示横线。不得把横线解释成零电压或安全状态。不会因此轮询设备。

MHV-4 示例使用 [官网](https://www.mesytec.com/products/nuclear-physics/MHV-4.html) 和 [V4.0_02 数据表](https://www.mesytec.com/products/datasheets/MHV-4.pdf) 的正背面照片及第六页读命令。右侧的 NTC0 至 NTC3 是 T-Sense 排针引出标记。左侧屏幕绑定 RU 的 voltage_raw 与 RP 的 polarity_raw，不使用 RUP。USB 回复的具体格式仍待实机核对。底图不是针脚接线图，指示灯和开关不反映硬件状态。

## 重建发行版示意图

在 CAEN_AutoDAQ 下运行 `node artwork/build.mjs`，使用 Node、gdk-pixbuf-thumbnailer 和 DejaVu Sans。该工具仅供维护者离线重建发行版 PNG 和清单，MHV-4 保留手工清单和独立 SVG。软件运行不需要这些绘图工具。用户插件只需提交图片和 JSON，禁止在面板目录内执行代码。

## 验收

1. 用 Schema 和 labflow.panels.read_panel 检查清单，传入型号端口名列表，确认名称与图片位置。
2. 缩放到 125% 以上，检查拖线、端口提示和普通卡片切换，确认连接不变。单独选择普通卡片可关闭该节点的自动显示。
3. 在未绑定、断线、过期和未知单位状态下确认没有误导性读数。实际值仅在授权读回后与实物面板逐通道比对。

## English summary

Deliver inert artwork and a matching JSON manifest under Panels/<instrument id>/. Use normalized top-left coordinates for named port centers and [left, top, width, height] for read-only display regions. Use the shared service cache only. Bind a literal field in channel (indexed by channel), settings, acquisition or capture. Use number, text, flag or count. Optional waveform.rect shows the min/max envelope of the first 8192 voltage samples at most, scaled to fit. Automatic observations expire independently of captured waveforms. Multi-pin channel maps show logical connections only. Never embed commands, simulated values or status in the artwork. Missing and expired data must remain visibly unknown. Check the example and schema above. The canvas switches between the standard card and the illustrated panel at 125% zoom.
