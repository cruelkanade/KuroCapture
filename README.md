<div align="center">
  <img src="src/kurocapture/ui/assets/kurocapture-128.png" alt="KuroCapture icon" width="104">

  # KuroCapture

  Native screen capture, annotation, and manual scrolling capture for Ubuntu GNOME/X11.

  **v0.1.6-beta.1 · Source-only pre-release**

  [简体中文](README.zh-CN.md) · [Development](docs/development.md) · [Changelog](CHANGELOG.md)
</div>

![KuroCapture region capture and annotation on a synthetic test desktop](docs/images/v0.1.6d-capture.png)

## Features

- Capture a region at its original physical pixel resolution. Use a single monitor or a supported contiguous, same-DPR span across monitors.
- Annotate with shapes, arrows, text and a pen. Apply mosaic or opaque privacy covers before exporting, pinning or recognizing text.
- Scroll manually while KuroCapture matches and stitches frames. Pause, resume and review before exporting.
- Pin an image on the desktop, recognize QR codes and record a selected area as GIF. Tesseract OCR runs locally by default. Optional OCR providers require explicit configuration.
- Start in the background, capture from the tray, and configure keyboard shortcuts, accent color and independent UI scales.

![KuroCapture appearance settings in English](docs/images/v0.1.6d-settings-en.png)

The screenshots use the real Qt Widgets interface and synthetic content.

## Source release and dependency security

The first pre-release provides the project source through GitHub. Public DEB distribution is deferred pending review of the bundled native dependencies, verification of their complete corresponding source, and installation on a clean Ubuntu 22.04 system.

Pinned Qt 6.8.3 is covered by security advisories, including those for QtSvg and ICC profile handling. The pinned OpenCV wheel contains FFmpeg 5.1.6, for which the relevant security backport has yet to be verified, and OpenSSL 1.1.1w, which is outside regular upstream support. These issues also apply when evaluating the source with the same dependency versions. [Security and verification report](docs/v0.1.6d-release-prep.md)

Development and evaluation target Ubuntu 22.04 LTS (amd64), GNOME and an **X11** session. A development instance supports `kurocapture capture`, `kurocapture show`, `kurocapture restart` and `kurocapture quit`. Tesseract language data and system FFmpeg are used for their respective optional features. [Development environment](docs/development.md) · [OCR providers](docs/ocr-providers.md)

## Compatibility and privacy

Wayland, KDE, other distributions and architectures are outside the first release's verified scope. Mixed-DPR cross-screen selections are limited. Scrolling capture and GIF use single-screen regions. A clean Jammy VM installation remains pending. Model-based OCR and live remote providers have limited validation. Remote OCR sends the final composite only after the user acknowledges the configured destination. [Privacy](docs/privacy.md) · [Feature matrix](docs/feature-matrix.md)

## License

KuroCapture is an independent MIT project derived from ycwei5's Kapture. It retains the original author's copyright and MIT notice. The KuroCapture artwork was created and authorized for public distribution by its author. Third-party runtimes have their own licenses and corresponding-source requirements. [MIT license](LICENSE) · [Third-party notices](THIRD_PARTY_NOTICES.md)
