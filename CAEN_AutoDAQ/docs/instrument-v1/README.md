# 01 · LabFlow 仪器文件规范 v1

[插件来源与许可 / Licensing report](../drivers-v1/LICENSING.md) · 插件交付须列出代码和素材来源、外部依赖、商用及再分发限制。

[端口组、线束、逻辑通道和实验关系 / Multi-channel wiring](../drivers-v1/WIRING.md)

新增或修改插件后，按[插件交付清单 / Required capability report](../drivers-v1/DELIVERY.md)向用户报告可读、可控制、缺失功能与实测范围。

适用于 LabFlow 1.0 RC1。一个型号或不同端口选件对应一个 UTF-8 文件。相同型号的多台实物共用一个文件，拖到画布后按节点 ID 区分，绑定时再核对序列号。更换接线无需改型号文件。

## 可直接交给生成文件的 AI

阅读本规范、instrument.schema.json 和同目录两个示例。根据我提供的说明书、铭牌和已有驱动清单，只生成一个合法的 <id>.instrument.json，不输出 Markdown 围栏。先核对型号、选件、面板标识、通道编号与方向。每个资料来源写入 sources，未核实内容写入 unknowns。没有可靠端口资料时先询问。不要猜测通道、精度、允许电压、控制命令、固件兼容性或缺失的实验参数。不要写代码、密钥、地址、序列号、现场接线或授权。按下表及机器规则校验，不能仅凭型号相似声明兼容驱动。

## 文件规则

| 字段 | 要求 |
|---|---|
| version、revision | 格式版本固定为 1。定义初版为 1，后续更改递增 revision。 |
| id、name、note | id 建议小写字母、数字、下划线，最长 64 字符，必须等于文件名前缀。name 为面板显示名。note 为选填说明。 |
| search_terms | 可选的中英文检索词，最多 16 条，每条 1–64 字符。见[目录检索规范](../drivers-v1/CATALOG.md)。 |
| sources、unknowns | 至少一个可追溯来源，例如说明书版本和页码。unknowns 用字符串数组列出未核实信息。 |
| idn | 可选，仅用于 scpi。包含 manufacturer 和 model 两个字符串，逐字匹配去掉首尾空白的身份回复前两项。 |
| ports | 0 至 128 项。仅识别身份、接线未知时使用空数组并在 unknowns 注明。每项 name 在本型号内唯一，direction 取相对仪器的 in 或 out。signal 取 analog、charge、trigger、power、clock、other、data。note 记录已核实的阻抗、极性和选件限制。无法表示的双向口列入 unknowns。 |
| parameters | 可选数组。每项有唯一 key、显示 label、type。number 或 integer 可指定 minimum、maximum 和 unit。choice 必须有非空 choices。boolean 和 text 分别对应是非选择和文字。required 为 true 时，未填项列入上下文。禁止用零代替未知值。 |
| adapter、capabilities | 无驱动时填 null 和空数组。已验证兼容的型号可引用下面的驱动并取动作子集。加载器不执行 JSON 中的指令。 |

| adapter | 可声明的动作 |
|---|---|
| software、mcp | 数据端口 signal 取 data。MCP 终端保存在本机，详见 [实时画布](../LIVE.md)。 |
| dt5740 | status、board、configuration、start、stop、configure |
| scope | identify、capture |
| generator | identify、burst |
| scpi | identify 及 queries 中列出的固定查询，详见[驱动规范](../drivers-v1/README.md) |

面板按文件生成参数和接线页。parameters 保存的是实验事实。驱动按能力提供可操作的控件，DT5740 的专业操作另开 WaveDAQ。未知驱动、未安装的快照、驱动不支持的动作均不获得控制权。文件不负责绕过审批或编写新驱动。

## 安装和更新

1. 选择实验根目录，首次初始化会复制内置定义到 Instruments，已有文件不覆盖。Library.json 记录目录已初始化。
2. 放入 [自制前放](custom_csa.instrument.json) 或 [信号源](tek_afg31000.instrument.json)。空闲时约 1.4 秒自动检查一层目录。只读普通文件，每份最多 128000 字节，目录按文件增量索引，不设全库总字节数上限。插件管理可强制重新扫描，查看错误。建议先以临时扩展名写完再改名。
3. 拖入、双击、填写参数并保存。项目记录新加入型号的定义副本。更新仪器文件后，已有节点保留旧定义，不静默改变端口。定义不一致时核对后在新画布重新放置。运行中扫描推迟到结束后。
4. 校验 [JSON Schema](instrument.schema.json) 后仍须核对文件名、重复键、端口重名、参数范围和硬件兼容性。兼容旧版简化 JSON 的手动导入会补本地标识及来源。未选择根目录时，手动添加只随项目保存。
