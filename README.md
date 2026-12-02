<div align="center">
  <img src="src/kurocapture/ui/assets/kurocapture-128.png" alt="KuroCapture icon" width="104">

  # KuroCapture

  Screen capture, annotation, and manual scrolling capture for Ubuntu GNOME/X11. (PixPin Linux fake Edition)

  English | [简体中文](README.zh-CN.md)
</div>

## Features

- Capture a region at its original physical pixel resolution. Use a single monitor or a supported contiguous, same-DPR span across monitors.
- Annotate with shapes, arrows, text and a pen. Apply mosaic or opaque covers before exporting, pinning or recognizing text.
- Scroll manually while KuroCapture matches and stitches frames. Pause, resume and review before exporting.
- Pin an image on the desktop, recognize QR codes and record a selected area as GIF. Tesseract OCR runs locally by default. Optional OCR providers require explicit configuration.
- Start in the background, capture from the tray, and configure keyboard shortcuts, accent color and independent UI scales.

![KuroCapture appearance settings in English](docs/images/v0.1.6d-settings-en.png)

Screenshot: actual interface with synthetic content.

## Install and use

Requires Ubuntu 22.04 LTS (amd64), GNOME and an **X11** session.

The current pre-release is source-only. See the [development guide](docs/development.md) to run from source. Do not run the legacy Kapture `install.sh`.

### DEB installation (when available)

The lightweight DEB contains the application and its resources. APT installs system dependencies; `setup-runtime` installs pinned Python dependencies into a user-level virtual environment.

```bash
sha256sum -c 'kurocapture_0.1.6~beta1+runtime1_amd64.deb.sha256' &&
sudo apt install './kurocapture_0.1.6~beta1+runtime1_amd64.deb'
```

As a regular user (without sudo):

```bash
kurocapture setup-runtime
kurocapture show
```

KuroCapture can also be opened from the application menu. Runtime setup requires internet access with the default PyPI configuration.

To update, quit KuroCapture, install the new DEB and run `kurocapture setup-runtime` again.

To uninstall:

```bash
kurocapture quit
sudo apt remove kurocapture
```

Uninstalling retains user settings and the runtime environment. Tesseract language data and system FFmpeg support local OCR and GIF export.

[Installation details](docs/installation.md)

## Scrolling Capture Tips

- If stitching frequently fails while scrolling, reduce the capture interval from the default 100 ms to 60 ms in Settings → Scrolling Capture.
- Avoid including fixed navigation bars and dynamic content in the capture area whenever possible.
- A shorter capture interval can improve stitching reliability but may increase CPU usage.
- If scrolling too quickly causes missing content, scroll back to the last successfully matched position before continuing.

## Dependency security

Pinned Qt 6.8.3 is covered by security advisories, including those for QtSvg and ICC profile handling. The pinned OpenCV wheel contains FFmpeg 5.1.6, whose relevant security backport is unverified, and OpenSSL 1.1.1w, which is outside regular upstream support. The same risks apply to the wheels that `setup-runtime` installs. [Security review](docs/v0.1.6d-release-prep.md)

## Compatibility and privacy

Verification covers Ubuntu GNOME/X11 on amd64. Mixed-DPR cross-screen selections are limited. Scrolling capture and GIF use single-screen regions. A clean Jammy VM installation remains pending. Model-based OCR and live remote providers have limited validation. Remote OCR sends the final composite only after the user confirms the configured destination. Use opaque covers rather than mosaic for sensitive content. [Privacy](docs/privacy.md) · [Feature matrix](docs/feature-matrix.md)

## License

KuroCapture is an independent MIT project derived from ycwei5's Kapture. It retains the original author's copyright and MIT notice. The KuroCapture artwork was created and authorized for public distribution by its author. Third-party runtimes have their own licenses and corresponding-source requirements. [MIT license](LICENSE) · [Third-party notices](THIRD_PARTY_NOTICES.md)
