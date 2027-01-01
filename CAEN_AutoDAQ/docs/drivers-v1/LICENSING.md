# 插件来源与许可 / Plugin provenance and licensing

[依赖检测、安装与离线迁移 / Plugin dependencies](DEPENDENCIES.md) · 新插件须交付同名 `.deps.json`，列明需单独获取的文件及许可。

适用于内置、导入、生成和更新的仪器定义、驱动、分析插件、示意图及其示例。配合[能力报告](DELIVERY.md)交付。沿用 v1 JSON，不给型号、实物配置或面板添加未定义字段。

[项目许可](../../LICENSE) · [版权声明](../../NOTICE) · [第三方组件](../../THIRD_PARTY_NOTICES.md) · [商标](../../TRADEMARKS.md) · [使用限制](../../DISCLAIMER.md)

## 给开发者和 AI 的交付规则

1. 逐项记录手册标题、准确型号、版本、页码、链接与来源限制。型号和面板使用现有 `sources` 字段。只使用获准访问的资料。网页可读或注明出处不等于获准复制。
2. 独立实现必要的接口调用。区分“按文档编写”和“复制或修改示例”。后者列出原文件、版本、许可、保留声明和修改范围。无法确认复制权时不提交相应代码或素材。勿将保密资料、凭证或设备私有地址放进仓库。
3. 分别列出 Python 绑定、原生 SDK、运行库、固件及其他依赖。写明谁提供、是否打包、适用条款和商业使用、再分发依据。许可不明确的厂商组件保持外部安装，未确认的用途标为待核。不要将整个依赖链标成 Apache-2.0。
4. 采用原创简图，普通字体标注型号和功能。去除厂商 Logo、仿标和装饰性品牌字样。保留必要的型号、通道、极性、单位、接口及安全提示。勿复制官网照片或手册图。修改面板后核对热点和回读区域。
5. 合入主仓库前确认贡献者有权按项目许可提交原创部分。对另有条款的第三方材料保留许可和归属，核对兼容性，并在第三方清单列明。外部插件不会因加载而自动获得项目许可。没有授权依据的材料不随包发送。
6. 提交时检查 Git 差异、源码包和 wheel 实际内容。项目根目录的五份声明与 CAEN_AutoDAQ 下同名文件须一致。变更后运行 `python -m pytest tests/test_distribution_notices.py`（在 CAEN_AutoDAQ 目录）。保持已发布的标签不变。

## 必填交付表 / Required report

每份独立交付报告附下表，按组件逐行填写。无相关项写“不适用”并说明原因。未知项列出阻碍及所需书面确认。报告随交付提供，不放入自动加载目录。

| 文件或组件 / Item | 来源与版本 / Source | 自写、改编或引用 / Origin | 许可及声明 / Terms | 随包或外装 / Shipping | 商用与再分发依据 / Rights | 未决项 / Gaps |
|---|---|---|---|---|---|---|
| 驱动、型号、示例 | | | | | | |
| SDK、绑定、固件 | | | | | | |
| 面板、字体、图片 | | | | | | |

## English

Apply this review to bundled and imported drivers, models, analyses, panels and examples. Submit the table with the capability report. Record exact manual references in existing source fields. Keep reports out of loader directories. No schema change is needed.

Distinguish independently written calls from adapted code. Document permission, original notices and modifications for reused material. Review bindings, native SDKs and firmware independently. Mark unresolved rights and omit uncleared materials from distribution. Use original diagrams, plain model labels and no logos. Check wiring hotspots and readback regions. Review the actual artifacts, attribution and license compatibility before publishing. Loading an external plugin does not relicense it.
