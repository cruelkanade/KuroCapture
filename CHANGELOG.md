# Changelog

## v0.1.7

- Improve manual scrolling capture on pages with local motion. Try strict matching first, then use relaxed matching when no strict candidate qualifies.
- Reject ambiguous displacements and verify relaxed matches against the original pixels and committed rows. Preserve rollback recovery when continuity cannot be established.
- Provide a lightweight Ubuntu 22.04 GNOME/X11 amd64 DEB. APT installs system dependencies, and `kurocapture setup-runtime` installs the unchanged Python dependency pins in a user-managed virtual environment.

## v0.1.6-beta.1

- Use the stable `kurocapture` CLI and desktop identifiers. Import existing development settings while preserving OCR credential associations.
- Restart from the tray or CLI with single-instance handoff, settings persistence and protection for active work.
- Preserve the V0.1.5 crescent-and-petal application and tray artwork across the application, desktop launcher and all packaged icon sizes.
- Fix secondary-monitor scrolling capture when the compositor briefly returns an old selection overlay.
- Build an amd64 DEB for Ubuntu 22.04 GNOME/X11 with an isolated, pinned runtime, notices, file inventories and replacement instructions.
- Retain the release safety fixes for clipboard decoding, OCR subprocesses, GIF cache leases and Qt test setup.

[Earlier milestones](docs/roadmap.md) · [Release audit](docs/v0.1.6b-review.md)
