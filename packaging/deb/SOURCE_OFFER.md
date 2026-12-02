# Source inventory for the earlier bundled DEB

The lightweight DEB distributes the MIT-licensed application and its lockfile.
Python dependencies are installed separately by the user. This inventory
records the earlier bundled build and the upstream origins of its binaries.

| Component | Binary provenance and source |
|---|---|
| Application | The release source tree includes the MIT source and complete DEB packaging. Compare it with `application-sources.sha256` in the DEB. |
| PySide6 Essentials and Shiboken6 6.8.3 | Exact PyPI wheels in `runtime-amd64.lock`. [Qt for Python release archive and SHA-256](https://download.qt.io/official_releases/QtForPython/pyside6/PySide6-6.8.3-src/pyside-setup-everywhere-src-6.8.3.tar.xz.mirrorlist). |
| Qt libraries, plugins, and translations 6.8.3 | Shipped in the PySide6 Essentials wheel. [Official module archives and hashes](https://download.qt.io/archive/qt/6.8/6.8.3/submodules/) and [complete upstream archive](https://download.qt.io/archive/qt/6.8/6.8.3/single/qt-everywhere-src-6.8.3.tar.xz.mirrorlist). Use the actual ELF inventory to check the scope. |
| NumPy 2.2.6 | [PyPI source distribution](https://pypi.org/project/numpy/2.2.6/#files) and [SciPy OpenBLAS build records](https://github.com/scipy/scipy-openblas). Match the OpenBLAS, LAPACK and GCC runtime sources to the bundled binaries. |
| MSS 10.2.0 | [PyPI source distribution](https://pypi.org/project/mss/10.2.0/#files). |
| OpenCV Python Headless 4.12.0.88 | [PyPI source distribution](https://pypi.org/project/opencv-python-headless/4.12.0.88/#files), [wheel build tag 88](https://github.com/opencv/opencv-python/tree/88) and [OpenCV source tag](https://github.com/opencv/opencv/tree/4.12.0). |
| Embedded FFmpeg, OpenSSL and codec dependencies | The exact [manylinux recipe](https://github.com/opencv/opencv-python/blob/88/docker/manylinux2014/Dockerfile_x86_64) lists FFmpeg 5.1.6, OpenSSL 1.1.1w, libvpx 1.15.1 and other sources and configure flags. [FFmpeg signed releases](https://ffmpeg.org/download.html#releases) and [OpenSSL source archive](https://openssl-library.org/source/old/1.1.1/). |
| Ubuntu system FFmpeg, Tesseract, Secret Service | Installed separately. Source and notices are supplied by Ubuntu. |

`native-components.tsv` enumerates **the distributed ELF files**, their
SONAMEs, link dependencies and runtime paths. It does not resolve statically
linked or compiled-in components by itself. `runtime-files.sha256` identifies
the packaged files. The pinned wheel hashes identify the binary inputs.

The final public release must provide the complete matching source for the
distributed LGPL libraries, including applied patches, configuration and
scripts to build and install them. Check the Qt wheel against its exact build
records, including bundled components and plugins. Match OpenCV, its auditwheel
layout and embedded libraries to the recipes and patches that produced the
actual wheel. Keep the matching archives, build configuration, per-component
notices and a SHA-256 manifest at the same release location as the binary.
The links and initial archive collection support this process. The collection
is incomplete until the exact build and all transitive components are matched.

[Replacement and debugging instructions](LGPL_REPLACEMENT.md) ·
[Qt LGPL guidance](https://doc.qt.io/qt-6/lgpl.html) ·
[FFmpeg distribution checklist](https://ffmpeg.org/legal.html)
