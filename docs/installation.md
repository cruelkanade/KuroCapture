# KuroCapture 安装、升级与卸载

v0.1.6-beta.1 首次预发布仅提供源码。以下 DEB 命令适用于已有的本地验收包。公开二进制附件的前置项见验收报告。 [源码预发布](github-release-draft.md) · [验收报告](v0.1.6d-release-prep.md)

KuroCapture v0.1.6-beta.1 的首发目标为 Ubuntu 22.04 LTS amd64、GNOME 和 X11。可用 `echo "$XDG_SESSION_TYPE"` 查看当前会话。安装包包含 KuroCapture 和独立运行时。 [支持范围](feature-matrix.md)

## 安装和使用

在存有本地 DEB 和对应 SHA-256 文件的目录执行校验，再由有安装权限的终端安装。

```bash
sha256sum -c 'kurocapture_0.1.6~beta1_amd64.deb.sha256'
apt install './kurocapture_0.1.6~beta1_amd64.deb'
```

用普通桌面用户从应用菜单启动，或使用 CLI。基础截图依赖 X11，本地 OCR 使用系统 Tesseract 和语言包，GIF 使用 FFmpeg。软件设置可查看托盘、依赖和 OCR 后端状态。

```bash
kurocapture --version
kurocapture background
kurocapture show
kurocapture capture
kurocapture restart
kurocapture quit
```

## 覆盖此前 Beta 预览包

用普通桌面用户先运行 `kurocapture quit`，待托盘图标消失。覆盖安装保留设置及截图目录。

```bash
apt install --reinstall './kurocapture_0.1.6~beta1_amd64.deb'
```

曾安装 `0.1.6~beta1+personal1` 的用户需按 Debian 版本排序显式允许一次降级。功能与用户配置使用相同版本格式。

```bash
apt install --allow-downgrades './kurocapture_0.1.6~beta1_amd64.deb'
```

## 旧开发配置

首次启动从旧 `screencapture` XDG 目录导入已校验的设置、保存位置和 OCR 接口信息，现有目标文件优先。旧数据原地保留，密钥环继续按同一接口身份查找密钥。新用户的快速保存默认进入图片目录中的 `KuroCapture/`。自动导入会沿用已存在的旧默认保存目录。

快捷键和登录启动需要明确授权。先退出旧开发版和新版，确认迁移后启动。已有新版设置保持优先。遇到第三方快捷键占用时，可在设置中选择可用按键。

```bash
kurocapture migrate-integration --confirm
kurocapture background
```

## 卸载

在软件设置中关闭登录自启动和全局快捷键，再从托盘退出。运行中的包实例持有租约，软件包管理器会要求先退出。包生成的用户自启动入口带 `TryExec` 检查，程序移除后 GNOME 会跳过该入口。

```bash
kurocapture quit
apt remove kurocapture
```

重新安装继续使用保留的 XDG 数据。需要彻底清理时，可在软件退出后归档当前用户的 `kurocapture` 配置、状态、缓存及数据子目录。手工注册的用户桌面入口可检查 `X-KuroCapture-Managed=true` 后移除。个人截图目录、模型目录及其他软件的数据由用户自行管理。
