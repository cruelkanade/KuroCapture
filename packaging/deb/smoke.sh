#!/usr/bin/env bash
# Validate real dpkg transactions under a disposable root and X11 session.
set -euo pipefail

if [[ $# -lt 1 || $# -gt 2 || ${KUROCAPTURE_TEST_X11:-0} != 1 || ${XDG_RUNTIME_DIR:-} != /tmp/sc-v014-*/run ]]; then
    echo 'Use tests/nested_x11.sh to run the package smoke test.' >&2
    exit 2
fi

archive=$(realpath -- "$1")
package_version=$(dpkg-deb -f "$archive" Version)
baseline=''
if [[ $# == 2 ]]; then
    test "${KUROCAPTURE_TEST_GNOME:-0}" = 1
    baseline=$(realpath -- "$2")
fi
work=$(mktemp -d)
install_root="$work/root"
bin="$install_root/usr/bin/kurocapture"
application="$install_root/usr/share/applications/kurocapture.desktop"
dpkg=("/usr/bin/dpkg" "--root=$install_root" --force-not-root --force-script-chrootless --force-depends)
trap 'if [[ -x "$bin" ]]; then "$bin" quit >/dev/null 2>&1 || true; fi; rm -rf -- "$work"' EXIT

mkdir -p "$install_root/var/lib/dpkg" "$work/no-programs"
touch "$install_root/var/lib/dpkg/status"
if [[ -z $baseline ]]; then
    baseline="$work/baseline.deb"
    dpkg-deb --raw-extract "$archive" "$work/previous"
    sed -i 's/^Version: .*/Version: 0.1.6~beta0/' "$work/previous/DEBIAN/control"
    dpkg-deb --root-owner-group -Znone --build "$work/previous" "$baseline" >/dev/null
fi

"${dpkg[@]}" --install "$baseline" > "$work/dpkg.log" 2>&1 || { cat "$work/dpkg.log"; exit 1; }
desktop-file-validate "$application"
theme_dir="$install_root/usr/share/icons/hicolor"
icon_check=0
if [[ $# == 2 ]]; then
    icon_check=1
    legacy_icon=$(sed -n 's/^Icon=//p' "$application")
    [[ $legacy_icon =~ ^kurocapture(-[a-z]+)?$ ]]
    cp /usr/share/icons/hicolor/index.theme "$theme_dir/index.theme"
    gtk-update-icon-cache -fq "$theme_dir"
    gtk-update-icon-cache -v "$theme_dir"
fi
export PATH="$(dirname "$bin"):$PATH"

wait_stopped() {
    for _ in {1..50}; do
        if flock -xn "$install_root/usr/lib/kurocapture/launch.lease" true; then
            return 0
        fi
        sleep .05
    done
    return 1
}

env -u PYTHONPATH PATH="$work/no-programs" "$bin" background
"$bin" status
"$bin" quit
wait_stopped

if [[ ${KUROCAPTURE_TEST_GNOME:-0} == 1 ]]; then
    printf '%s\n' '{"schema":1,"enabled":true,"bindings":{"capture":"F10"},"suspended":[]}' \
        > "$XDG_STATE_HOME/kurocapture/shortcuts.json"
fi

custom_bindings() {
    gsettings get org.gnome.settings-daemon.plugins.media-keys custom-keybindings
}

wait_until() {
    local condition=$1
    shift
    for _ in {1..60}; do
        if "$@"; then
            return 0
        fi
        sleep .1
    done
    printf 'Timed out waiting for %s.\n' "$condition" >&2
    return 1
}

settings_visible() {
    grep -q '"KuroCapture".*("kurocapture" "kurocapture")' <<< "$(xwininfo -root -tree)"
}

indicator_registered() {
    local status
    status=$(gdbus call --session --dest org.kde.StatusNotifierWatcher --object-path /StatusNotifierWatcher \
        --method org.freedesktop.DBus.Properties.Get org.kde.StatusNotifierWatcher RegisteredStatusNotifierItems \
        2>/dev/null) && [[ "$status" == *StatusNotifierItem* ]]
}

capture_binding_registered() {
    grep -q '/kurocapture-capture/' <<< "$(custom_bindings)"
}

set_autostart() {
    /usr/bin/python3.10 -I -B -c '
import os
import sys
sys.path.insert(0, sys.argv[1])
from kurocapture.desktop_entry import set_autostart
set_autostart(os.environ, sys.argv[2] == "on")
' "$install_root/usr/lib/kurocapture/python" "$1"
}

gio launch "$application"
wait_until 'the settings window' settings_visible
if [[ ${KUROCAPTURE_TEST_GNOME:-0} == 1 ]]; then
    wait_until 'the GNOME tray icon' indicator_registered
    wait_until 'the GNOME capture shortcut' capture_binding_registered
    set_autostart on
    desktop-file-validate "$XDG_CONFIG_HOME/autostart/kurocapture.desktop"
    grep -Fq "$install_root/usr/lib/kurocapture/bootstrap.py" "$XDG_CONFIG_HOME/autostart/kurocapture.desktop"
    grep -Fxq "TryExec=$bin" "$XDG_CONFIG_HOME/autostart/kurocapture.desktop"
    set_autostart off
    test ! -e "$XDG_CONFIG_HOME/autostart/kurocapture.desktop"
fi
"$bin" restart
"$bin" status
if [[ ${KUROCAPTURE_TEST_GNOME:-0} == 1 ]]; then
    capture_binding_registered
fi
if settings_visible; then
    echo 'Settings window survived the restart.' >&2
    exit 1
fi
if "${dpkg[@]}" --remove kurocapture > "$work/live-remove.log" 2>&1; then
    echo 'dpkg removed a running instance.' >&2
    exit 1
fi
grep -q 'Quit all running packaged KuroCapture instances' "$work/live-remove.log"
"$bin" quit

profile="$XDG_CONFIG_HOME/kurocapture"
printf 'user data\n' > "$profile/package-smoke.txt"
wait_stopped
if [[ ${KUROCAPTURE_TEST_GNOME:-0} == 1 ]]; then
    if capture_binding_registered; then
        echo 'The GNOME capture shortcut survived exit.' >&2
        exit 1
    fi
fi
if (( icon_check )); then
    printf '%s\n' '{"schema":3,"settings":{"language":"en","border_color":"#C2568F","toolbar_scale":125}}' > "$work/settings.json"
    cp "$work/settings.json" "$profile/settings.json"
fi
"${dpkg[@]}" --install "$archive" >> "$work/dpkg.log" 2>&1 || { tail -30 "$work/dpkg.log"; exit 1; }
if (( icon_check )); then
    if [[ $legacy_icon != kurocapture ]]; then
        test ! -e "$theme_dir/scalable/apps/$legacy_icon.svg"
    fi
    gtk-update-icon-cache -fq "$theme_dir"
    gtk-update-icon-cache -v "$theme_dir"
    desktop-file-validate "$application"
    gio launch "$application"
    wait_until 'the settings window after replacement' settings_visible
    wait_until 'the GNOME tray icon after replacement' indicator_registered
    scripts=$(dirname -- "$(realpath -- "$0")")
    brand=$(realpath "$scripts/../../src/kurocapture/ui/assets")
    icons="$install_root/usr/lib/kurocapture/python/kurocapture/ui/assets"
    for original in "$brand"/kurocapture*; do
        cmp "$original" "$icons/${original##*/}"
    done
    /usr/bin/python3.10 -B -I "$scripts/branding_probe.py" "$install_root/usr" "$brand"
    "$bin" quit
    wait_stopped
    cmp "$work/settings.json" "$profile/settings.json"
    echo 'Original desktop, window and tray icons verified after replacement. User settings matched byte for byte.'
fi
"${dpkg[@]}" --install "$archive" >> "$work/dpkg.log" 2>&1 || { tail -30 "$work/dpkg.log"; exit 1; }
"${dpkg[@]}" --status kurocapture | grep -Fxq "Version: $package_version"
"${dpkg[@]}" --remove kurocapture >> "$work/dpkg.log" 2>&1 || { tail -30 "$work/dpkg.log"; exit 1; }
test ! -e "$bin"
test ! -e "$install_root/usr/lib/kurocapture"
test ! -e "$application"
test ! -e "$theme_dir/scalable/apps/kurocapture.svg"
test ! -e "$theme_dir/128x128/apps/kurocapture.png"
grep -qx 'user data' "$profile/package-smoke.txt"
"${dpkg[@]}" --install "$archive" >> "$work/dpkg.log" 2>&1 || { tail -30 "$work/dpkg.log"; exit 1; }
"$bin" --version
echo 'Disposable dpkg root: install, desktop launcher, restart, running-process guard, upgrade, repeat install, remove, reinstall and retained XDG data passed.'
