# 构建 KuroCapture Beta DEB

本页用于复建本地验收包。v0.1.6-beta.1 首次预发布仅提供项目源码。 [二进制发布前置项](v0.1.6d-release-prep.md#公开二进制发布阻塞项)

目标包为 `kurocapture_0.1.6~beta1_amd64.deb`。Ubuntu 提供 Python 3.10 和 X11 系统库。固定 wheel 安装到 `/usr/lib/kurocapture/python`，入口使用 Python 隔离模式。安装包使用 V0.1.5 定稿图标。外部 Tesseract、FFmpeg、密钥环和模型由系统或用户提供。

构建只需开发用的 Python 3.10 环境、Bash、`dpkg-deb`、`readelf`（binutils）和标准校验工具。在项目根目录执行：

```bash
bash packaging/deb/build.sh
KUROCAPTURE_OFFLINE=1 bash packaging/deb/build.sh
(cd dist && sha256sum -c 'kurocapture_0.1.6~beta1_amd64.deb.sha256')
dpkg-deb -I 'dist/kurocapture_0.1.6~beta1_amd64.deb'
```

首次构建从 PyPI 获取 `runtime-amd64.lock` 中固定哈希的 wheel。离线构建复用已校验的 wheel 缓存。可通过 `KUROCAPTURE_BUILD_PYTHON`、`KUROCAPTURE_WHEELHOUSE`、`KUROCAPTURE_DIST` 和 `SOURCE_DATE_EPOCH` 指定构建条件。构建归一化文件时间戳、wheel 记录和已安装大小字段。

包内提供应用源码哈希、固定依赖哈希、运行时文件哈希和实际 ELF 清单。Debian `Installed-Size` 是估算值，实际空间由文件系统决定。公开发布附件需配套可信的对应源码与构建信息，发布流程前置项见验收报告。 [Debian 控制字段规范](https://www.debian.org/doc/debian-policy/ch-controlfields.html#installed-size) · [对应源码](../packaging/deb/SOURCE_OFFER.md) · [库替换与调试](../packaging/deb/LGPL_REPLACEMENT.md)
