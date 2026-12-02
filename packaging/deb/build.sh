#!/usr/bin/env bash
# Assemble KuroCapture and its runtime lock, without the third-party wheels.
set -euo pipefail

if [[ $# != 0 ]]; then
    echo 'Usage: bash packaging/deb/build.sh' >&2
    exit 2
fi

repo=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)
files="$repo/packaging/deb"
package_version='0.1.6~beta1+runtime1'
python="${KUROCAPTURE_BUILD_PYTHON:-$repo/.venv/bin/python}"
wheels="${KUROCAPTURE_WHEELHOUSE:-$repo/build/deb-wheels}"
out="${KUROCAPTURE_DIST:-$repo/dist}"
cd "$repo"
test "$(dpkg --print-architecture)" = amd64
"$python" -c 'import sys; assert sys.version_info[:2] == (3, 10)'
mkdir -p "$out" "$wheels"
wheels=$(cd "$wheels" && pwd)
out=$(cd "$out" && pwd)
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
export SOURCE_DATE_EPOCH="${SOURCE_DATE_EPOCH:-$(git log -1 --format=%ct)}"
export LC_ALL=C PIP_CONFIG_FILE=/dev/null PIP_DISABLE_PIP_VERSION_CHECK=1

backend="$wheels/setuptools-80.9.0-py3-none-any.whl"
if [[ ! -f $backend && ${KUROCAPTURE_OFFLINE:-0} != 1 ]]; then
    "$python" -m pip download --only-binary=:all: --no-deps --no-cache-dir \
        --index-url https://pypi.org/simple --dest "$wheels" 'setuptools==80.9.0'
fi
printf '%s  %s\n' 062d34222ad13e0cc312a4c02d73f059e86a4acbfbdea8f8f76b28c99f306922 \
    "$backend" | sha256sum --check --status
export PIP_NO_INDEX=1 PIP_FIND_LINKS="$wheels"

source="$work/source"
mkdir -p "$source/docs" "$source/src"
cp pyproject.toml LICENSE THIRD_PARTY_NOTICES.md "$source/"
cp docs/development.md "$source/docs/"
cp -r src/kurocapture "$source/src/"
find "$source/src" -type d -name __pycache__ -prune -exec rm -r -- {} +
"$python" -m pip wheel --no-deps --no-cache-dir --wheel-dir "$work" "$source"

root="$work/root"
private="$root/usr/lib/kurocapture"
notices="$root/usr/share/doc/kurocapture"
mkdir -p "$root/DEBIAN" "$private/python" "$notices"
"$python" -m pip install --no-deps --no-compile --no-cache-dir --target "$private/python" "$work/"kurocapture-*.whl
rm -rf -- "$private/python/bin"
find "$private/python" -type f -name direct_url.json -delete

install -Dm755 "$files/launch" "$root/usr/bin/kurocapture"
for name in bootstrap.py runtime_setup.py runtime-amd64.lock; do
    install -Dm644 "$files/$name" "$private/$name"
done
install -Dm644 /dev/null "$private/launch.lease"
install -Dm755 "$files/prerm" "$root/DEBIAN/prerm"
install -Dm755 "$files/postinst" "$root/DEBIAN/postinst"

"$python" -I -B - "$private" <<'PY'
import csv
from importlib.metadata import requires
from pathlib import Path
import re
import sys

private = Path(sys.argv[1])
root = private / "python"
sys.path[:0] = [str(root), str(private)]
from runtime_setup import LOCK_NAME, locked_versions

def canonical(name):
    return re.sub(r"[-_.]+", "-", name).lower()

locked = {canonical(name): pin for name, pin in locked_versions(private / LOCK_NAME).items()}
for entry in requires("kurocapture"):
    requirement, separator, marker = entry.partition(";")
    if separator and marker.strip() == 'extra == "dev"':
        continue
    name, exact, pin = requirement.strip().partition("==")
    if not exact or locked.get(canonical(name)) != pin:
        raise SystemExit(f"Update the amd64 runtime lock for pyproject.toml requirement: {entry}")

record, = root.glob("kurocapture-*.dist-info/RECORD")
with record.open(newline="", encoding="utf-8") as file:
    rows = list(csv.reader(file))
with record.open("w", newline="", encoding="utf-8") as file:
    writer = csv.writer(file, lineterminator="\n")
    for row in sorted(rows):
        entry = (root / row[0]).resolve()
        if entry.is_relative_to(root) and entry.is_file():
            writer.writerow(row)
PY

install -Dm644 "$files/kurocapture.desktop" "$root/usr/share/applications/kurocapture.desktop"
theme_dir="$root/usr/share/icons/hicolor"
icon_assets="$private/python/kurocapture/ui/assets"
for size in 16 24 32 48 64 128 256 512; do
    install -Dm644 "$icon_assets/kurocapture-$size.png" "$theme_dir/${size}x$size/apps/kurocapture.png"
done
install -Dm644 "$icon_assets/kurocapture.svg" "$theme_dir/scalable/apps/kurocapture.svg"
install -Dm644 LICENSE "$notices/copyright"
install -Dm644 THIRD_PARTY_NOTICES.md "$notices/THIRD_PARTY_NOTICES.md"
(
    cd "$root"
    find usr/lib/kurocapture -type f -print0 | sort -z | xargs -0 sha256sum > usr/share/doc/kurocapture/application-files.sha256
)
installed=$("$python" -I -B - "$root/usr" <<'PY'
import sys
from pathlib import Path

root = Path(sys.argv[1])
print(1 + sum(1 if path.is_dir() else (path.stat().st_size + 1023) // 1024
              for path in root.rglob("*")))
PY
)
cat > "$root/DEBIAN/control" <<CONTROL
Package: kurocapture
Version: $package_version
Section: graphics
Priority: optional
Architecture: amd64
Maintainer: KuroCapture contributors <kurocapture@example.invalid>
Installed-Size: $installed
Depends: python3.10, python3.10-venv, util-linux, libnotify-bin, libasound2, libdbus-1-3, libegl1, libfontconfig1, libfreetype6, libgcc-s1, libgl1, libglib2.0-0, libgssapi-krb5-2, libnss3, libopengl0, libstdc++6, libx11-6, libx11-xcb1, libxcb1, libxcb-cursor0, libxcb-icccm4, libxcb-image0, libxcb-keysyms1, libxcb-randr0, libxcb-render0, libxcb-render-util0, libxcb-shape0, libxcb-shm0, libxcb-sync1, libxcb-util1, libxcb-xfixes0, libxcb-xkb1, libxext6, libxi6, libxkbcommon0, libxkbcommon-x11-0, libxrender1, libxrandr2, ca-certificates, hicolor-icon-theme
Suggests: ffmpeg, tesseract-ocr, tesseract-ocr-eng, libsecret-1-0, gnome-keyring, gnome-shell-extension-appindicator
Description: KuroCapture desktop screen capture for GNOME X11
 Supports region capture, annotation, manual scrolling capture and optional OCR.
 Run kurocapture setup-runtime as a desktop user to install locked Python dependencies.
CONTROL
find "$root" -exec touch -h -d "@$SOURCE_DATE_EPOCH" {} +
archive="kurocapture_${package_version}_amd64.deb"
dpkg-deb --root-owner-group -Zxz -z6 --build "$root" "$out/$archive"
(
    cd "$out"
    sha256sum "$archive" > "$archive.sha256"
)
