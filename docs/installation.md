# 安装、更新与卸载

需要 Ubuntu 22.04 LTS amd64、GNOME 和 X11。可用 `echo "$XDG_SESSION_TYPE"` 查看当前会话。APT 安装 Python 3.10、venv 和 X11 所需系统库。

## 安装

在下载目录校验 DEB，再由有安装权限的终端安装。

```bash
sha256sum -c 'kurocapture_0.1.6~beta1+runtime1_amd64.deb.sha256'
apt install './kurocapture_0.1.6~beta1+runtime1_amd64.deb'
```

用普通桌面用户初始化 Python 运行环境并启动。依赖由独立虚拟环境使用，默认从 PyPI 下载。已有锁定 wheel 的用户可用 `kurocapture setup-runtime --wheelhouse /path/to/wheels` 离线安装。

```bash
kurocapture setup-runtime
kurocapture show
```

也可以从应用菜单打开 KuroCapture。运行环境未初始化时，应用菜单会提示在终端运行初始化命令。命令行支持 `capture`、`background`、`restart`、`status` 和 `quit`。

本地 OCR 使用系统 Tesseract 和所需语言包，区域 GIF 使用系统 FFmpeg。它们由 APT 提供。托盘需要 GNOME AppIndicator 支持。 [支持范围](feature-matrix.md) · [OCR 配置](ocr-providers.md)

## 更新

用普通用户运行 `kurocapture quit` 退出，等托盘图标消失后安装新版 DEB，再用普通用户运行 `kurocapture setup-runtime`。依赖锁未变化时复用当前环境，锁变化时准备新的环境。设置和截图目录沿用原路径。旧开发版 `screencapture` 的有效设置仍在首次启动时导入；要迁移旧版快捷键或登录启动，先退出新旧实例，再运行 `kurocapture migrate-integration --confirm`。

## 卸载

在设置中关闭登录自启动和全局快捷键，再运行 `kurocapture quit`。由有安装权限的终端执行：

```bash
apt remove kurocapture
```

卸载保留截图、用户配置和 Python 环境。以后重装可复用运行环境。无需保留 Python 环境时，退出应用后可单独删除 `${XDG_DATA_HOME:-$HOME/.local/share}/kurocapture/runtime`。这个目录只存放 KuroCapture 管理的 Python 环境。

## 依赖安全

用户级安装沿用锁定的 Qt 6.8.3 及包含 FFmpeg 5.1.6、OpenSSL 1.1.1w 的 OpenCV wheel。Qt 安全公告、FFmpeg 回补核实及 OpenSSL 支持状态仍是公开分发前的审查事项。 [安全审查](v0.1.6d-release-prep.md#公开二进制发布阻塞项)
