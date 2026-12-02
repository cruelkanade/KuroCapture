<div align="center">
  <img src="src/kurocapture/ui/assets/kurocapture-128.png" alt="KuroCapture icon" width="104">

  # KuroCapture

  Native screen capture, annotation, and manual scrolling capture for Ubuntu GNOME/X11.
</div>

## Features

- Capture a region at its original physical pixel resolution. Use a single monitor or a supported contiguous, same-DPR span across monitors.
- Annotate with shapes, arrows, text and a pen. Apply mosaic or opaque privacy covers before exporting, pinning or recognizing text.
- Scroll manually while KuroCapture matches and stitches frames. Pause, resume and review before exporting.
- Pin an image on the desktop, recognize QR codes and record a selected area as GIF. Tesseract OCR runs locally by default. Optional OCR providers require explicit configuration.
- Start in the background, capture from the tray, and configure keyboard shortcuts, accent color and independent UI scales.

![KuroCapture appearance settings in English](docs/images/v0.1.6d-settings-en.png)

The screenshots use the real Qt Widgets interface and synthetic content.

## Install and use

Requirements are Ubuntu 22.04 LTS (amd64), GNOME and an **X11** session. APT installs Python 3.10, virtual environment support and the system libraries. Install the DEB from an administrator terminal.

```bash
sha256sum -c 'kurocapture_0.1.6~beta1+runtime1_amd64.deb.sha256'
apt install './kurocapture_0.1.6~beta1+runtime1_amd64.deb'
```

As your regular desktop user, run `kurocapture setup-runtime` to install the locked Python dependencies into a private virtual environment. Then open KuroCapture from the application menu or run `kurocapture show`. For updates, quit KuroCapture, install the new DEB and run the setup command again. To uninstall, quit and run `apt remove kurocapture` from an administrator terminal. The user environment and settings are retained. Tesseract language data and system FFmpeg provide optional local OCR and GIF export. [Installation details](docs/installation.md) · [Development environment](docs/development.md)

## Dependency security

Pinned Qt 6.8.3 is covered by security advisories, including those for QtSvg and ICC profile handling. The pinned OpenCV wheel contains FFmpeg 5.1.6, whose relevant security backport is unverified, and OpenSSL 1.1.1w, which is outside regular upstream support. The same risks apply to the wheels that `setup-runtime` installs. [Security review](docs/v0.1.6d-release-prep.md)

## Compatibility and privacy

Verification covers Ubuntu GNOME/X11 on amd64. Mixed-DPR cross-screen selections are limited. Scrolling capture and GIF use single-screen regions. A clean Jammy VM installation remains pending. Model-based OCR and live remote providers have limited validation. Remote OCR sends the final composite after the user acknowledges the configured destination. [Privacy](docs/privacy.md) · [Feature matrix](docs/feature-matrix.md)

## License

KuroCapture is an independent MIT project derived from ycwei5's Kapture. It retains the original author's copyright and MIT notice. The KuroCapture artwork was created and authorized for public distribution by its author. Third-party runtimes have their own licenses and corresponding-source requirements. [MIT license](LICENSE) · [Third-party notices](THIRD_PARTY_NOTICES.md)
