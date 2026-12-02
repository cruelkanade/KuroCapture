# 许可证与已验证依赖

KuroCapture 项目源码采用 MIT。根目录的 [LICENSE](../LICENSE) 保留 Kapture 的原始版权和许可文本。本阶段的新包独立实现启动、窗口和 IPC，原始应用作为参考保留。

## 运行时 Python 依赖

| 包 | 实装版本 | 许可证与用途 |
|---|---:|---|
| KuroCapture（screencapture） | 0.1.5.1 | MIT |
| PySide6-Essentials | 6.8.3 | 社区版 wheel 元数据列出 LGPL-3.0-only、GPL-2.0-only 或 GPL-3.0-only。本项目按 LGPL 路线使用 Qt Core、Gui、Widgets、Network |
| Shiboken6 | 6.8.3 | 与 PySide6-Essentials 一同安装，元数据列出相同选项 |
| MSS | 10.2.0 | MIT，后续 X11 抓屏 |
| NumPy | 2.2.6 | BSD-3-Clause，后续图像数据与处理 |
| OpenCV Python Headless | 4.12.0.88 | OpenCV 核心为 Apache-2.0，Python 打包脚本为 MIT。wheel 包含独立许可组件，含 LGPL FFmpeg 动态库 |

PySide6-Essentials 与 Shiboken6 的 x86-64 wheel 为 `cp39-abi3-manylinux_2_28_x86_64`。在 Python 3.10.12、glibc 2.35 上实测可用，Qt 运行时报告 6.8.3。Essentials 已含本阶段使用的模块。ARM64 wheel 与其他发行版未在本阶段验证。 [PySide6 wheel](https://pypi.org/project/PySide6-Essentials/6.8.3/#files) · [Qt for Python 许可](https://doc.qt.io/qtforpython-6/commercial/index.html) · [Qt LGPL 条款](https://doc.qt.io/qt-6/lgpl.html) · [OpenCV wheel 许可](https://github.com/opencv/opencv-python#licensing)

## 开发与构建环境

测试使用 pytest 8.4.2。已安装的传递依赖为 exceptiongroup 1.3.2、iniconfig 2.3.1、packaging 26.4、pluggy 1.7.0、Pygments 2.21.0、tomli 2.5.0 和 typing_extensions 4.16.0。pytest、iniconfig、pluggy 和 tomli 使用 MIT。exceptiongroup 的 wheel 许可文件含 MIT 和 PSF 条款。packaging 为 Apache-2.0 或 BSD-2-Clause，Pygments 为 BSD-2-Clause，typing_extensions 为 PSF-2.0。

项目的 PEP 517 隔离构建使用 setuptools 80.9.0。Python 创建的 `.venv` 中自带 pip 22.0.2 与 setuptools 59.6.0，它们是环境工具。当前 pyproject 固定直接依赖，测试的传递依赖版本仅记录此处。

## 交付范围

本阶段交付源码和依赖声明。Qt/OpenCV 等 wheel 与系统 XCB 库由开发环境提供。将来如发布包含第三方二进制的安装包，需针对实际发行物复核 Qt 模块、插件、Shiboken、OpenCV、NumPy 的内嵌依赖及通知，满足库源码提供和用户可替换库等适用条款。[Qt LGPL 说明](https://doc.qt.io/qt-6/lgpl.html) · [FFmpeg 许可](https://www.ffmpeg.org/legal.html)

## 本地 OCR 系统依赖

V0.1.2 通过子进程调用系统已安装的 Tesseract 4.1.1，Ubuntu 包版本为 `4.1.1-2.1ubuntu0.1~esm1`，Leptonica 为 1.82.0。实装 `eng`、`chi_sim`、`chi_tra` 语言包版本均为 `1:4.00~git30-7274cfa-1.1`。三种语言包与 Tesseract 的 Ubuntu 版权文件标注 Apache-2.0。`osd` 也存在，目前未作为识别语言使用。`jpn`、`ita` 未安装，接口已预留。

测试用宿主的 DejaVu Sans 和 Noto Sans CJK SC／TC 渲染合成文本，字体未纳入仓库或程序包。Tesseract 及语言数据由用户环境提供。V0.1.2 未增加或更改 Python 依赖版本。 [Tesseract 许可](https://github.com/tesseract-ocr/tesseract/blob/main/LICENSE) · [语言数据项目](https://github.com/tesseract-ocr/tessdata)

## V0.1.3 界面与 X11

沿用同一组 Python 包及系统 Tesseract。图标由项目编写，通过 PySide6 Essentials 已包含的 QtSvg 栅格化，没有引入外部图标或图片素材。窗口识别使用系统 XCB 库，固定版 MSS 仍负责像素采集。评审图为项目合成画面。

V0.1.3.1 使用已安装的 Qt Widgets 与 QtDBus，另外调用宿主的 `gsettings` 查询系统快捷键。没有新增 Python 依赖、捆绑 GNOME 扩展或加入外部图标。托盘图标为项目原创 SVG。

V0.1.4 继续使用现有 OpenCV 的模板匹配和 QRCodeDetector。GNOME/X11 使用宿主 `gsettings` 注册确认过的快捷键，用 `gdbus` 查询锁屏。Xephyr、GNOME Shell、GJS 与 XTest 只用于隔离验收。评审图由项目原创素材和 Qt 组件生成。

## V0.1.5 GIF 与品牌资源

GIF 通过系统的 `ffmpeg` 独立进程完成，验收版本为 Ubuntu `7:4.4.2-0ubuntu0.22.04.1+esm17`。该包的版权文档包含 LGPL-2.1-or-later、GPL-2.0-or-later 等条款，其构建启用了 GPL 组件。仓库及 Python 包仅包含 KuroCapture 的调用代码，FFmpeg 可执行文件和共享库由用户系统提供。V0.1.6 打包评审时需核查任何实际随包分发的依赖及许可证义务。品牌母版由用户提供，SVG 和透明 PNG 由母版派生，详见 [来源记录](../assets/branding/README.md)。V0.1.5 未改变既有 Python 直接依赖。 [FFmpeg 许可说明](https://www.ffmpeg.org/legal.html)

V0.1.5.1 的输入法兼容使用 PySide6 Essentials 已包含的 QtDBus 与 Qt IBus 插件，调用宿主正在运行的 Fcitx5。项目包中未加入额外输入法组件。

## V0.1.6a 可选 OCR 组件

- RapidOCR 为 Apache-2.0，ONNX Runtime 为 MIT。二者在用户自行准备的可选推理环境中使用。具体权重、字典和 CUDA 运行时的许可随各自发行物核查。 [RapidOCR LICENSE](https://github.com/RapidAI/RapidOCR/blob/main/LICENSE) · [ONNX Runtime LICENSE](https://github.com/Microsoft/onnxruntime/blob/main/LICENSE)
- 本机密钥环通过系统 libsecret 调用 Secret Service。libsecret 为 LGPL-2.1-or-later。基础 Python 包继续使用原有依赖，缺少密钥环时使用进程内密钥。 [libsecret](https://gnome.pages.gitlab.gnome.org/libsecret/)

V0.1.6b 的现场依赖版本、内嵌组件、公告和分发范围见 [发布前审查](v0.1.6b-review.md) 及 [第三方许可声明](../THIRD_PARTY_NOTICES.md)。
