<div align="center">
  <img src="src/kurocapture/ui/assets/kurocapture-128.png" alt="KuroCapture 图标" width="104">

  # KuroCapture

  面向 Ubuntu GNOME/X11 的原生截图、标注和手动长截图工具。

  **v0.1.6-beta.1 · 仅源码预发布**

  [English](README.md) · [开发环境](docs/development.md) · [版本记录](CHANGELOG.md)
</div>

![KuroCapture 在合成桌面上的区域截图和标注](docs/images/v0.1.6d-capture.png)

## 功能

- 按原始物理像素捕获区域，支持单屏和满足连续性要求的同 DPR 跨屏选区。
- 使用形状、箭头、文字和画笔标注。在导出、贴图或识别前应用马赛克和不透明隐私遮挡。
- 用户手动滚动，由程序匹配和拼接。支持暂停、恢复和结果预览。
- 支持贴图、二维码识别和区域 GIF。默认通过本机 Tesseract 做 OCR，可显式配置其他 OCR 后端。
- 在后台运行，从托盘触发截图。支持自定义快捷键、主题强调色以及两套独立的界面缩放。

![KuroCapture 简体中文外观设置](docs/images/v0.1.6d-settings-zh.png)

以上界面由实际 Qt Widgets 和合成测试内容生成。

## 源码发布与依赖安全

首个预发布通过 GitHub 提供项目源码。公开 DEB 将在完成内嵌依赖安全审查、完整对应源码核对和干净 Ubuntu 22.04 系统安装验收后另行发布。

固定的 Qt 6.8.3 仍受 QtSvg、ICC 色彩配置处理等安全公告影响。固定的 OpenCV wheel 内嵌 FFmpeg 5.1.6，相关安全修复的回补情况尚未核实。该 wheel 同时内嵌已结束常规支持的 OpenSSL 1.1.1w。使用相同依赖版本从源码运行时也需考虑这些问题。 [安全与验收报告](docs/v0.1.6d-release-prep.md)

开发和验收目标为 Ubuntu 22.04 LTS amd64、GNOME 和 **X11** 会话。开发实例支持 `kurocapture capture`、`kurocapture show`、`kurocapture restart` 和 `kurocapture quit`。本地 OCR 和 GIF 分别使用可选的 Tesseract 语言包和系统 FFmpeg。 [开发环境](docs/development.md) · [OCR 配置](docs/ocr-providers.md)

## 支持范围与隐私

Wayland、KDE、其他发行版和架构未纳入首发验收。混合 DPR 跨屏选区有限制。长截图与 GIF 使用单屏选区。干净 Jammy 虚拟机安装仍待验证。模型 OCR 和真实远程接口的验证范围有限。使用远程 OCR 前须明确确认目标，发送内容为最终合成图。 [隐私与安全](docs/privacy.md) · [功能矩阵](docs/feature-matrix.md)

## 许可证

KuroCapture 是从 ycwei5 的 Kapture 派生的独立 MIT 项目，保留原作者版权及许可声明。KuroCapture 品牌图由作者自行创作并授权公开分发。第三方运行时组件分别适用各自的许可及对应源码义务。 [MIT 正文](LICENSE) · [第三方声明](THIRD_PARTY_NOTICES.md)
