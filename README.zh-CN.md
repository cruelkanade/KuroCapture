<div align="center">
  <img src="src/kurocapture/ui/assets/kurocapture-128.png" alt="KuroCapture 图标" width="104">

  # KuroCapture

  面向 Ubuntu GNOME/X11 的截图、标注和手动长截图工具。（都怪PixPin没有Linux版）

  [English](README.md) | 简体中文
</div>

## 功能

- 按原始物理像素捕获区域，支持单屏和满足连续性要求的同 DPR 跨屏选区。
- 使用形状、箭头、文字和画笔标注。在导出、贴图或识别前应用马赛克或不透明遮挡。
- 用户手动滚动，由程序匹配和拼接。支持暂停、恢复和结果预览。
- 支持贴图、二维码识别和区域 GIF。默认通过本机 Tesseract 做 OCR，可显式配置其他 OCR 后端。
- 在后台运行，从托盘触发截图。支持自定义快捷键、主题强调色以及两套独立的界面缩放。

![KuroCapture 简体中文外观设置](docs/images/v0.1.6d-settings-zh.png)

截图为实际界面，使用合成测试内容。

## 安装和使用

需要 Ubuntu 22.04 LTS（amd64）、GNOME 和 **X11** 会话。

当前预发布仅提供源码。源码运行方式见[开发文档](docs/development.md)，请勿运行原 Kapture 的 `install.sh`。

### DEB 安装（安装包发布后）

轻量 DEB 仅包含应用及其资源。APT 安装系统依赖，`setup-runtime` 将锁定的 Python 依赖安装到用户级虚拟环境。

```bash
sha256sum -c 'kurocapture_0.1.6~beta1+runtime1_amd64.deb.sha256' &&
sudo apt install './kurocapture_0.1.6~beta1+runtime1_amd64.deb'
```

以普通用户身份执行（无需 sudo）：

```bash
kurocapture setup-runtime
kurocapture show
```

也可从应用菜单启动。默认通过 PyPI 初始化运行环境，需要联网。

更新时先退出程序，安装新版 DEB，再运行 `kurocapture setup-runtime`。

卸载：

```bash
kurocapture quit
sudo apt remove kurocapture
```

卸载保留用户设置及运行环境。Tesseract 语言包和系统 FFmpeg 分别用于本地 OCR 和 GIF 导出。

[安装详情](docs/installation.md)

## 长截图使用建议

- 如果滚动过程中频繁出现拼接失败，可在「设置 → 长截图」中将采集间隔从默认的 100 ms 降低至 60 ms。
- 尽量避免选区包含固定导航栏及动态内容。
- 较短的采集间隔可以提高连续滚动的成功率，但可能增加 CPU 占用。
- 如果滚动过快导致内容缺失，请向上回滚至最后成功匹配的位置，再继续截图。

## 依赖安全

固定的 Qt 6.8.3 仍受 QtSvg、ICC 色彩配置处理等安全公告影响。固定的 OpenCV wheel 内嵌 FFmpeg 5.1.6，相关安全修复的回补情况尚未核实。其内嵌的 OpenSSL 1.1.1w 已结束常规支持。`setup-runtime` 安装的相同版本仍有这些风险。 [安全审查](docs/v0.1.6d-release-prep.md)

## 支持范围与隐私

验证范围为 Ubuntu GNOME/X11 amd64。混合 DPR 跨屏选区有限制。长截图与 GIF 使用单屏选区。干净 Jammy 虚拟机安装仍待验证。模型 OCR 和真实远程接口的验证范围有限。远程 OCR 须确认目标地址后才发送最终合成图。敏感内容请使用不透明遮挡，而非马赛克。 [隐私与安全](docs/privacy.md) · [功能矩阵](docs/feature-matrix.md)

## 许可证

KuroCapture 是从 ycwei5 的 Kapture 派生的独立 MIT 项目，保留原作者版权及许可声明。KuroCapture 品牌图由作者自行创作并授权公开分发。第三方运行时组件分别适用各自的许可及对应源码义务。 [MIT 正文](LICENSE) · [第三方声明](THIRD_PARTY_NOTICES.md)
