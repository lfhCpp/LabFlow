# Third-party notices / 第三方许可说明

This inventory covers direct dependencies of the source project and optional integrations. These packages are installed separately. The LabFlow wheel does not bundle their distributions. Each component retains its own copyright and terms. The inventory uses the development environment as a reference. Resolve actual versions and inspect their license files before redistribution.

本清单覆盖项目直接依赖与可选集成，按开发环境记录。依赖单独安装，LabFlow wheel 不内置这些发行包。各组件保留原版权和许可。打包前须按实际解析的版本核对原始许可和附带声明。

| Component / 组件 | Upstream terms / 上游条款与核对入口 |
|---|---|
| NumPy | [BSD-3-Clause and additional notices](https://github.com/numpy/numpy/blob/main/LICENSE.txt) including bundled components |
| SciPy, h5py, uproot, scikit-optimize, websockets | BSD-3-Clause. Check bundled native libraries separately |
| Matplotlib | [Matplotlib license](https://matplotlib.org/stable/project/license.html) and separate data/font notices |
| pyqtgraph, jsonschema, mcp, pydantic, PyVISA, PyVISA-py, ifaddr | MIT |
| PyUSB, pyserial | BSD family. Retain the exact package notices |
| PySide6-Essentials, Shiboken6 and Qt | [Qt for Python](https://doc.qt.io/qtforpython-6/licenses.html). Review the LGPLv3, GPL or commercial path per module and bundled component |
| zeroconf | [LGPL-2.1-or-later](https://github.com/python-zeroconf/python-zeroconf) |
| caen-felib (optional), caen-libs (development) | LGPL-3.0-or-later for the [FELib binding](https://github.com/caenspa/py-caen-felib) and [library bindings](https://github.com/caenspa/py-caen-libs). Check native libraries separately |
| packaging | Apache-2.0 or BSD-2-Clause |
| pytest, Ruff, setuptools | MIT. Development or build tools |
| pybind11, CMake, clang-format | pybind11 BSD-3-Clause, CMake BSD and packaging notices, LLVM Apache-2.0 with LLVM exceptions. Check wrapper and bundled tool versions |
| Node.js, gdk-pixbuf-thumbnailer, DejaVu Sans | Artwork build tools and fonts installed separately. Keep upstream notices if distributing them |

## Hardware and external services / 硬件与外部服务

- [CAEN terms](https://caen.it/resources/general-conditions/) and the agreement shipped with each installed SDK apply separately. CAENDigitizer, CAENComm, CAENVMELib, FELib, Dig2, firmware and vendor tools are not supplied by LabFlow. The local CAENDigitizer 2.17.3, CAENComm 1.7.0 and CAENVMELib 4.0.2 agreements contain broad introductory permissions and narrower restrictions in sections 1.A and 1.B. Obtain written clarification before relying on commercial use or redistribution rights. Check restrictions on critical applications.
- VISA runtimes, USB drivers, instrument firmware, optional services and third-party plugins have their own terms. References to vendor manuals identify sources. They grant no permission to copy manuals, images or examples.
- CAEN 各版本 SDK 随附协议和厂商条款独立适用。上述三个本机版本的开头授权与后续限制存在差异，商业部署或再分发前应向厂商取得书面澄清，并核对特定用途限制。Python 绑定许可不覆盖底层厂商库。VISA、USB 驱动、固件、外部服务和第三方插件另行核对。引用手册不授予复制权。

## Offline kits / 离线迁移

LabFlow exports selected original wheels with their embedded notices. Keep these intact. The export list excludes CAEN SDKs, headers, linked extensions, caen-felib and pyserial. Obtain separately required files from authorized sources. The dependency lock records hashes and grants no rights.

迁移包仅用于准备本地插件环境。保留上游许可，转交第三方前另行审查。校验通过不代表获得任何使用或分发授权。

## Redistribution / 再分发

For any standalone installer, container or bundled environment, inventory the actual binaries, transitive dependencies, native libraries, fonts and assets. Ship required attribution, license texts and source or source offers as applicable. For an LGPL distribution check replacement/relinking rights and applicable permissions for debugging modified libraries. Review [Qt's guidance](https://www.qt.io/development/open-source-lgpl-obligations). This summary cannot substitute for upstream notices.

制作安装包、容器或整套环境时，逐一核对实际包含的二进制、间接依赖、原生库、字体和素材。按适用许可提供版权声明、许可全文、对应源码或有效的源码提供方式。采用 LGPL 时核对替换、重新链接及调试修改版库的权利。本摘要不能替代上游声明。
