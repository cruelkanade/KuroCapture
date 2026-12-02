# KuroCapture 第三方许可声明

KuroCapture 是基于 ycwei5 的 Kapture 开发的独立项目。应用代码和派生代码沿用仓库根目录的 MIT 许可证，保留原版权及完整许可正文。上游 `kapture.py`、`install.sh`、原说明和配图供参考，应用入口及依赖以 `pyproject.toml` 为准。 [MIT 正文](LICENSE) · [Kapture 上游](https://github.com/ycwei5/Kapture)

## Python 运行依赖

| 依赖 | 主要许可和声明 |
|---|---|
| PySide6 Essentials、Shiboken6、Qt 6 | Qt Company、Qt Project 和贡献者。当前使用社区版，所用模块以 LGPLv3 路线审查。PySide6／Shiboken6 wheel 另列 GPLv2、GPLv3 选项。逐项核对随分发的 Qt 库、平台插件、系统翻译和其中的第三方代码。 [Qt 许可](https://doc.qt.io/qt-6/licensing.html) · [Qt for Python 声明](https://doc.qt.io/qtforpython-6/licenses.html) |
| MSS | MIT。保留 wheel 的 `LICENSE.txt`。 [MSS](https://github.com/BoboTiG/python-mss) |
| NumPy | NumPy Developers，BSD-3-Clause。manylinux wheel 另含 OpenBLAS／LAPACK、GCC 运行时及 libquadmath，按该 wheel 的 `LICENSE.txt` 保留各声明。 [NumPy 许可](https://github.com/numpy/numpy/blob/v2.2.6/LICENSE.txt) |
| OpenCV Python Headless | 包装代码为 MIT，OpenCV 本体为 Apache-2.0。实装 wheel 的 `LICENSE.txt` 和 `LICENSE-3RD-PARTY.txt` 涵盖 FFmpeg、图像编解码器、加密库、OpenBLAS 等。 [包装项目及声明](https://github.com/opencv/opencv-python/tree/88) · [OpenCV 许可](https://github.com/opencv/opencv/blob/4.12.0/LICENSE) |

## 系统组件和可选后端

| 依赖 | 使用方式和许可 |
|---|---|
| Ubuntu FFmpeg | GIF 功能调用宿主 `ffmpeg` 进程。本机构建启用 `--enable-gpl`，`ffmpeg -L` 报告 GPL-2.0-or-later。OpenCV wheel 内嵌的 FFmpeg 是另一套组件，wheel 声明使用 LGPL-2.1-or-later，合规记录分别维护。 [FFmpeg 许可和分发指引](https://ffmpeg.org/legal.html) |
| Tesseract、语言包、Leptonica | 调用系统 Tesseract。Tesseract 及实装官方语言包为 Apache-2.0，Leptonica 为 BSD-2-Clause。 [Tesseract 许可](https://github.com/tesseract-ocr/tesseract/blob/main/LICENSE) · [Leptonica 许可](https://github.com/DanBloomberg/leptonica/blob/master/leptonica-license.txt) |
| Secret Service | 通过系统 libsecret 和 GLib（LGPL-2.1-or-later）访问，可由 GNOME Keyring（主程序 GPL-2.0-or-later，部分库 LGPL）实现。会话内存备用路径不增加 Python 密钥环依赖。 [libsecret](https://gnome.pages.gitlab.gnome.org/libsecret/) |
| X11、GNOME、输入法 | X.Org 的 X11／XCB 组件主要为 MIT／X11；GNOME、GLib、D-Bus、字体和输入法沿用各 Ubuntu 组件的许可。应用使用系统会话提供的接口。 |
| RapidOCR、ONNX Runtime | 可选的用户环境。RapidOCR 为 Apache-2.0，ONNX Runtime 为 MIT。模型权重、字典、CUDA／cuDNN 分别受其来源的条款约束。 [RapidOCR LICENSE](https://github.com/RapidAI/RapidOCR/blob/main/LICENSE) · [ONNX Runtime LICENSE](https://github.com/microsoft/onnxruntime/blob/main/LICENSE) |
| 外部 OCR、Ollama、LM Studio 和远程视觉接口 | 仓库内参考适配器随应用 MIT。外接程序、服务、模型和使用条款由其部署者分别核对。协议兼容不改变服务或模型的许可。 [接入协议](docs/ocr-providers.md) |

## 图标、字体和评审图

工具图标来自项目内 SVG 路径。评审图由 Qt 控件和合成测试内容生成；DejaVu Sans、Noto CJK 等字体来自运行或测试系统，仓库未分发字体文件。上游 Kapture 演示图保留其来历。对当前资源目录、SVG 外部引用、PNG 和 Git 来源的检查未发现 PixPin 原始资源或专有代码。

现用粉色新月与樱花花瓣图标由用户自行创作，作者已授权母版和派生资源公开分发。旧上游 Kapture 演示 PNG、社交预览和标志保留于本地历史，发布快照及 DEB 使用 KuroCapture 自身资源。 [品牌来源](assets/branding/README.md)

## 二进制分发

v0.1.6-beta.1 的首次公开预发布仅提供项目源码。以下记录适用于本地验收 DEB 和后续二进制发布。

DEB 将 PySide6 Essentials 6.8.3、Shiboken6 6.8.3、MSS 10.2.0、NumPy 2.2.6 和 OpenCV Headless 4.12.0.88 的固定 Linux amd64 wheel 安装到独立目录。Qt for Python 和 Qt 使用社区版。包从 wheel 中移除了应用未使用的 Qt 开发工具和 GPL-3.0-only 的 Qt Quick Timeline。OpenCV wheel 的内嵌 FFmpeg 5.1.6 采用 LGPL 路线，所链接的 OpenSSL 1.1.1w 沿用 OpenSSL 和 SSLeay 双许可证。Ubuntu 自带 FFmpeg、Tesseract、密钥环和 Python 由系统提供。 [构建来源](packaging/deb/SOURCE_OFFER.md)

包内附 GNU 和 Apache 许可正文、Qt for Python 原文、各 wheel 自带声明、应用源码及运行时文件哈希和实际 ELF 清单。应提供相符的 LGPL 源码、补丁和构建安装材料，并允许替换兼容库与调试修改。已校验基础上游源档，完整轮子构建配置和内嵌第三方组件仍需逐项对应。该项及固定版本安全问题在公开二进制发布前须关闭。 [库替换说明](packaging/deb/LGPL_REPLACEMENT.md) · [Qt 许可指引](https://doc.qt.io/qt-6/lgpl.html) · [FFmpeg 分发指引](https://ffmpeg.org/legal.html)
