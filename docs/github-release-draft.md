# KuroCapture v0.1.6-beta.1 · Source-only Pre-release

KuroCapture 是从 Kapture 派生的独立 Linux 截图应用。此预发布提供项目源码，GitHub 会根据标签生成下载归档。首发验证目标为 Ubuntu 22.04 LTS amd64、GNOME、X11。

该版支持原始像素区域截图、标注和隐私遮挡、手动长截图、贴图、二维码识别、本地 OCR 和区域 GIF。后台实例可从托盘或 CLI 重启。正式品牌采用粉色新月与樱花花瓣图标。源码采用 MIT，保留原 Kapture 作者版权与许可声明。

公开 DEB 留待后续发布。当前固定 Qt 6.8.3 仍受安全公告影响，OpenCV wheel 内嵌 FFmpeg 5.1.6 的回补状态待核实，内嵌 OpenSSL 1.1.1w 已结束常规支持。公开二进制分发还需完整对应源码核对和干净 Ubuntu 22.04 安装验证。相同依赖版本的源码运行环境也存在上述风险。

Wayland 和其他桌面环境及架构未纳入首发验收。混合 DPR 跨屏选区有限制。长截图与 GIF 使用单屏选区。Tesseract 对复杂混排文字仍有限制，实际 RapidOCR 模型和真实远程接口待完整验证。使用远程 OCR 需先配置并明确确认目标。OCR 精度和快速手动滚动优化留到 V0.1.7。

---

This source-only pre-release targets Ubuntu 22.04 LTS amd64 with GNOME on X11. It includes native-pixel region capture, annotation, privacy covers, manual scrolling capture, pinning, local OCR and region GIF export. The source retains Kapture's original MIT notice and includes the authorized KuroCapture artwork.

The DEB is deferred. Pinned Qt 6.8.3 is covered by security advisories. The FFmpeg 5.1.6 bundled in the OpenCV wheel lacks verified security backports, and its OpenSSL 1.1.1w is outside regular upstream support. Binary distribution also awaits complete corresponding-source verification and installation on a clean Ubuntu 22.04 system. See the repository's README files for compatibility details and the release audit.
