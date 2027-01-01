# 插件依赖 v1 / Plugin dependencies

在「插件管理 → 插件依赖」选型号或分析算法。切换时只检测所选插件。安装前先结束任务、断开设备、核对来源及许可。安装后在设备空闲时重启服务和桌面。就绪表示依赖检查通过，实机验收另行进行。

Select **Plugins → Plugin dependencies**. Checks are scoped to one driver or analyzer. Finish tasks and disconnect devices before making changes. Restart idle services and the desktop after installation. A passed check does not establish hardware compatibility.

## 使用 / Usage

在 Ubuntu 的仓库根目录运行。先用 `./LabFlow --install` 或 `./LabFlow --install-headless` 准备基础环境。以下是分步示例。检测不修改依赖，其他动作需要本机明确确认。退出码 0 表示完成，2 表示仍有缺项，1 表示执行错误。

```bash
./LabFlow deps check dt5740
./LabFlow deps check analysis:crrc
./LabFlow deps check driver:visa_bench
./LabFlow deps install dt5740 --apply
./LabFlow deps import dt5740 --source "$HOME/Downloads/CAEN-SDK" --apply
./LabFlow deps export dt5740 --output /media/usb/LabFlow-dt5740 --apply
./LabFlow deps restore dt5740 --source /media/usb/LabFlow-dt5740 --apply
```

- `check` 核对 Python 发行包版本、命令和库文件。受信任的原生配置还在独立进程加载运行库。不会导入实验目录的插件脚本，也不会枚举或连接 USB。Agent 使用 `get_capabilities(topic="dependencies", instrument="dt5740")`，算法使用 `instrument="analysis:trapezoid"`。没有 MCP 安装权限。
- `install` 从缓存或 PyPI 获取缺失的已锁定 wheel，核对 SHA-256，使用 LabFlow 专用环境离线安装。不会用 sudo、执行插件提供的命令、安装源码包或自动处理厂商许可。系统包、未审核依赖和不匹配的平台需要人工安装。
- `import` 只读本地目录。已核对的 wheel 放在目录顶层。使用专用 SDK 目录，支持解压后的文件及 .tgz / .tar.gz。仅复制已审核哈希对应的头文件和共享库，不执行压缩包脚本，已有不同版本时停止。不要把整个主目录作为输入。DT5740 前置依赖齐全且扩展未加载时自动调用仓库的 scripts/build.sh。操作失败后重新检测，已成功安装的部分会保留。
- `export` 创建新目录，写入 labflow-deps.json 及允许迁移的原始 wheel。默认使用缓存或 PyPI。加 `--source WHEEL目录` 可完全离线导出。只导出当前插件的依赖，保留上游 wheel 内的许可文件。不要将迁移目录提交到 Git。
- `restore` 完全离线，核对目标、声明摘要、平台、Python ABI 和受信任锁，再验证所有 wheel。目标机需事先有同版 LabFlow 基础环境和对应插件。清单中的 separate、sdk、commands、libraries 须另外准备。基础 Python、系统驱动、设备配置、实验数据、授权记录、厂商文件均不在迁移包中。pyserial 和 caen-felib 的 wheel 也不随包输出。必要时在有权使用的前提下另行准备原始文件，通过本地导入安装。

The offline kit supplements an existing LabFlow installation on a matching Linux host. Export with --source for a fully local wheelhouse. Restore has no network fallback. Supply separately listed dependencies and SDKs through authorized channels. A lock digest checks file identity, not the origin or a redistribution right.

## CAEN

- DT5740 的已核对组合为 Linux x86_64 [CAENVMELib](https://caen.it/products/caenvmelib-library/) 4.0.2、[CAENComm](https://caen.it/products/caencomm-library/) 1.7.0、[CAENDigitizer](https://caen.it/products/caendigitizer-library/) 2.17.3。把三套原始发行包放在同一目录。Ubuntu 需 libusb-1.0-0、g++、make 和匹配解释器的 Python 开发头文件。详见 [SDK 审计](../caen_sdk_audit.md)。
- DT/VX 2730、2740、2745 使用 [FELib](https://github.com/caenspa/caen-felib) 和 [Dig2](https://github.com/caenspa/caen-dig2)。install 可安装 caen-felib Python 封装。原生库按上游说明另装，或本地导入与锁摘要一致的两个已构建共享库。不同构建可能摘要不同，即使版本相同。其他版本按上游说明安装后重新检测，不能通过修改实验目录放宽校验。
- 本项目不随 Git、wheel 或迁移包分发上述 SDK、厂商头文件、固件、许可证密钥或已编译的采集扩展。保留原安装包及随附条款，参见 [CAEN 条款入口](https://caen.it/resources/general-conditions/) 和[第三方说明](../../../THIRD_PARTY_NOTICES.md)。公开下载、个人安装和商业再分发应分别核对。

## 接入协议 / Authoring contract

同一驱动的多个型号共用 `Drivers/<driver>.deps.json`。分析算法使用 `AnalysisPlugins/<id>.deps.json`。从实验根目录按需读取，缺省时查找发行版同名声明。旧插件无声明时仍可使用，检测会明确提示。驱动和算法代码的信任流程独立。示例见 [DT5740](../../python/labflow/Drivers/caen_dt5740.deps.json)、[CR-RC](../../python/labflow/AnalysisPlugins/crrc.deps.json) 和 [JSON Schema](dependencies.schema.json)。

```json
{
  "version": 1,
  "python": {"pyserial": "3.5"},
  "libraries": ["libusb-1.0.so.0"],
  "commands": []
}
```

- UTF-8 普通文件，最多 16 KiB。version 必填，其余字段可省略。python 用规范化发行包名和最低数字版本。libraries 写动态库文件名，commands 只写 PATH 上的命令名。不要写路径、URL、shell 命令、安装参数或凭证。
- sdk 仅限发行版已审核的原生提供器及其指定驱动。新插件可直接声明额外依赖供检查。新增自动安装项须单独审查上游版本、平台、wheel 文件及摘要、运行依赖和许可，更新发行版 dependency-lock.json。导出默认为禁止，须显式允许。厂商原生配置需要独立审查探测、编译和导入规则。实验目录无权修改锁。
- 交付时报告已就绪、可自动安装、需本地导入和需人工处理的条目，给出官方来源、许可边界、离线清单及实测范围。AI 只能建议安装并读取结果。

Use a sibling .deps.json per driver or analyzer. Declare canonical package names and minimum versions, library filenames and command names only. No hooks, URLs or shell fragments. New packages are check-only until project review. Native profiles and export permissions belong to the release, never to a workspace. Report installed, missing, automatically installable and separately licensed requirements.
