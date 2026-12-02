# 构建轻量 DEB

包名为 `kurocapture_0.1.6~beta1+runtime1_amd64.deb`。构建仅从项目源码生成应用 wheel，DEB 包含应用、桌面入口、图标、启动程序、锁文件和许可说明。构建会检查应用 wheel 元数据中的必需依赖与 `runtime-amd64.lock` 中的固定版本一致。

在含项目开发虚拟环境的 Git 工作树运行：

```bash
bash packaging/deb/build.sh
(cd dist && sha256sum -c 'kurocapture_0.1.6~beta1+runtime1_amd64.deb.sha256')
dpkg-deb -I 'dist/kurocapture_0.1.6~beta1+runtime1_amd64.deb'
```

构建使用 Python 3.10、Bash、`dpkg-deb`、标准校验工具及哈希固定的 setuptools 构建 wheel。缓存中已有构建 wheel 时可用 `KUROCAPTURE_OFFLINE=1`。支持 `KUROCAPTURE_BUILD_PYTHON`、`KUROCAPTURE_WHEELHOUSE`、`KUROCAPTURE_DIST` 和 `SOURCE_DATE_EPOCH`。Python 运行依赖由用户安装后初始化。 [运行环境与卸载](installation.md) · [第三方声明](../THIRD_PARTY_NOTICES.md)
