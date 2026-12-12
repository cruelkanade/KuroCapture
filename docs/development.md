# KuroCapture 开发指南

目标环境为 Ubuntu 22.04.5 LTS、GNOME、X11、x86-64 和 Python 3.10。原版 Kapture 源码保留在仓库，`install.sh` 只适用于原版。 [支持范围与发布前置项](v0.1.6b-review.md)

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[dev]'
.venv/bin/kurocapture --version
.venv/bin/kurocapture background
```

普通启动等待 IPC 回执后返回，同一终端可以继续发命令。`capture` 也能冷启动并在后台显示选区。关闭设置窗或取消截图，后台进程继续运行。

```bash
.venv/bin/kurocapture capture
.venv/bin/kurocapture delay --seconds 5
.venv/bin/kurocapture cancel-delay
.venv/bin/kurocapture long-capture
.venv/bin/kurocapture restore-last
.venv/bin/kurocapture recapture-last
.venv/bin/kurocapture status
.venv/bin/kurocapture pin-clipboard
.venv/bin/kurocapture restore-pin
.venv/bin/kurocapture enable-pin-input
.venv/bin/kurocapture show
.venv/bin/kurocapture restart
.venv/bin/kurocapture quit
```

首次启动诊断时使用前台模式。已有主实例时，前台命令仍走 IPC。

```bash
.venv/bin/kurocapture --foreground background
```

使用应用菜单前显式注册当前用户的 KuroCapture 入口，迁移虚拟环境后重新运行。GNOME 顶栏托盘依赖 AppIndicator 宿主，可在设置的通用页查看状态。

```bash
.venv/bin/kurocapture register-desktop
```

在 KuroCapture 设置的快捷键页检查 GNOME 冲突，点击「启用或更新快捷键」。默认使用 F1 区域截图、F2 恢复上一次截图、F3 延时截图。已保存的旧 Ctrl+J 保留。按键需在前台应用实际测试，设置会显示已收到的触发请求。可在托盘禁用并释放绑定。强制退出可能遗留持久化项目，重启 KuroCapture 后可检查和注销。 [GNOME 快捷键指南](https://help.gnome.org/gnome-help/keyboard-shortcuts-set.html)

马赛克默认使用自由画笔，可在「截图」页改回矩形。

验证手动长截图时，先框选滚动内容，再点击长截图按钮，让控制栏留在目标区域外。自行向下滚动。若提示断档，向上回滚直到恢复连续，再继续或点完成，可在结果窗口使用原有标注、保存、贴图和 OCR。动态栏可留在选区外，固定栏也可设置物理高度。快速保存默认写到用户图片目录的 `KuroCapture/`。

```bash
KUROCAPTURE_TEST_X11=1 .venv/bin/python -m pytest -q -s
QT_SCALE_FACTOR=1 .venv/bin/python tests/selection_probe.py --benchmark
QT_SCALE_FACTOR=1 .venv/bin/python tests/desktop_probe.py --count 10
.venv/bin/python tests/v014_ui_samples.py
bash tests/nested_x11.sh .venv/bin/python -m pytest -q -s
bash tests/nested_x11.sh --gnome .venv/bin/python tests/gnome_probe.py
```

真实测试短暂显示合成窗口，底层指针对照会恢复鼠标位置。宿主图形验证需在未锁定的 X11 屏幕进行。嵌套脚本使用独立显示、HOME、D-Bus、GSettings 和 XDG，GNOME 探针的锁屏接口由测试服务提供。屏幕像素只在内存处理，保存的评审图仅用合成画面。详见 [V0.1.4 验收](v0.1.4-validation.md) 与 [UI 设计](ui-design.md)。

GIF 需在本机 PATH 找到 FFmpeg。框选区域后点工具栏的 GIF，开始、暂停、继续、完成，然后从预览保存。存储页选择截图目录、缓存和备份父目录。常规页明确开启自启动并保存后，下一次登录以后台方式启动。详见 [V0.1.5 验收](v0.1.5-validation.md)。

桌面修复的实际验证、版本检查点与人工测试入口见 [V0.1.5.1 验收](v0.1.5.1-validation.md)。

V0.1.6a 使用 Tesseract 作为默认 OCR。未安装 Tesseract 时仍可使用普通截图。RapidOCR、外部适配器及视觉 API 的配置说明见 [OCR 接入](ocr-providers.md)。发布前工程审查和依赖版本见 [V0.1.6b 审查](v0.1.6b-review.md)。
