# Linux 环境审计

审计在本机 Ubuntu 发行版内完成。WSL2 运行 Linux ELF 及 Linux 共享库。项目不调用 Windows DLL。

| 检查项 | 结果 |
|---|---|
| 系统 | Ubuntu 20.04.6 LTS，x86_64，5.15.167.4-microsoft-standard-WSL2 |
| 编译工具 | GCC / G++ 9.4.0，PATH 未找到 Clang 编译器。项目另装 clang-format。系统 CMake 3.16.3，项目使用 3.31.10。GCC 9 的 C++20 为早期实现，编译使用 CMake CXX_STANDARD 20 |
| Python | /usr/bin/python3 3.11.10 的系统 pip 依赖异常。未修改系统环境。以已有 Miniconda Python 3.12.4 创建隔离 venv |
| SDK | 初查 ldconfig 缓存没有 CAEN 库。找到本机 Linux 发行包，部署至 ~/.local/share/caen-autodaq，未写 /usr 或覆盖系统库 |
| Python 绑定 | 本地环境安装 caen-libs 3.3.0，读取 CAENDigitizer 2.17.3 成功。DAQ 实际使用本项目 pybind11 扩展 |
| USB | lsusb 仅返回 1d6b:0002 和 1d6b:0003 两个 Linux root hub。/dev/bus/usb 有总线 001、002。无可见 CAEN 板卡 |
| 驱动 | lsmod 和本机 /etc/udev/rules.d 未见 CAEN 专用项。libusb-1.0.so.0 可解析。驱动是否可用、USB 转交与普通用户权限未验收 |
| 应用 | 对系统和用户目录定向查找，未见 Linux WaveDump、WaveDump2、CoMPASS 可执行程序或可确认属于本板的固件镜像。发现历史 CoMPASS ROOT 数据及读取源码 |
| GUI | PySide6 Essentials 6.8.3、PyQtGraph。WSLg 的 Wayland 插件在此环境未加载，xcb 后端可用。缺失的 libxcb-cursor0 由本机 APT 索引对应的 Ubuntu 包补齐，校验包摘要后仅在用户目录解包。需要时设置 QT_QPA_PLATFORM=xcb |

检查命令包括 uname -a、cat /etc/os-release、lsusb、lsmod、ldconfig -p、ldd、pip check。连接状态仅描述审计时 Linux 可见范围。宿主侧有无插线无法由此确定。未打开板卡或改变任何设备状态。

本机项目目录位于 /mnt/e。实际持续写入时应优先指定 Linux 本地文件系统作为运行目录，分别实测 HDF5 吞吐和延迟，不能把这个开发环境的文件导入速度作为采集速度。
