# KuroCapture v0.1.6-beta.1+runtime1

面向 Ubuntu 22.04 LTS amd64、GNOME/X11。DEB 提供 KuroCapture 应用，系统依赖由 APT 安装，Python 依赖由用户初始化到独立虚拟环境。

校验 `kurocapture_0.1.6~beta1+runtime1_amd64.deb.sha256` 后用 APT 安装同名 DEB，随后用普通用户运行 `kurocapture setup-runtime`。从应用菜单或 `kurocapture show` 启动。更新前退出应用，安装新版后重新运行初始化。卸载使用 `apt remove kurocapture`，用户设置和运行环境保留。

固定 Qt 6.8.3 仍受安全公告影响，OpenCV wheel 内嵌 FFmpeg 5.1.6 的回补情况待确认，OpenSSL 1.1.1w 已结束常规支持。改用用户级安装后，这些依赖风险仍然存在。干净 Ubuntu 22.04 系统安装待验证。

Requires Ubuntu 22.04 LTS amd64 with GNOME on X11. Install the DEB with APT, then run `kurocapture setup-runtime` as your regular user. Open KuroCapture from the application menu or run `kurocapture show`. Quit before updating or uninstalling. APT removal retains the user environment and settings. The pinned Qt and OpenCV wheel components retain the dependency risks documented in the README.
