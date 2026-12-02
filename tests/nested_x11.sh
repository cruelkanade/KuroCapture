#!/usr/bin/env bash
# Run graphical tests with a private X server, HOME, and session bus.
set -eu
mode=xephyr
display_number=78
screen_size=2560x1600
prefix=sc-v014-x11
if [[ ${1:-} == --gnome ]]; then
    shift
    mode=gnome
    display_number=79
    screen_size=1400x900
    prefix=sc-v014-gnome
fi
if [[ $# == 0 ]]; then
    echo "Usage: bash tests/nested_x11.sh [--gnome] command [args...]" >&2
    exit 2
fi
display_number=${KUROCAPTURE_NESTED_DISPLAY:-$display_number}
if [[ ! $display_number =~ ^[0-9]{2,3}$ ]]; then
    echo "Expected a two- or three-digit nested display number" >&2
    exit 2
fi
if [[ -e /tmp/.X11-unix/X$display_number || -e /tmp/.X$display_number-lock ]]; then
    echo "Nested display :$display_number is already in use" >&2
    exit 2
fi
probe_dir=$(mktemp -d "/tmp/$prefix.XXXXXX")
probe_display=:$display_number
touch "$probe_dir/auth"
xauth -f "$probe_dir/auth" add "$probe_display" . "$(mcookie)"
Xephyr "$probe_display" -auth "$probe_dir/auth" -nolisten tcp -no-host-grab -noreset \
    -screen "$screen_size" >"$probe_dir/xephyr.log" 2>&1 &
xephyr_pid=$!
trap 'kill "$xephyr_pid" 2>/dev/null || true; wait "$xephyr_pid" 2>/dev/null || true' EXIT
for _ in {1..30}; do
    if DISPLAY="$probe_display" XAUTHORITY="$probe_dir/auth" xdpyinfo >/dev/null 2>&1; then
        break
    fi
    sleep .1
done
mkdir -m 700 "$probe_dir/run" "$probe_dir/home"
mkdir "$probe_dir/home/Desktop"
export DISPLAY="$probe_display" XAUTHORITY="$probe_dir/auth" XDG_RUNTIME_DIR="$probe_dir/run"
export HOME="$probe_dir/home" XDG_CONFIG_HOME="$probe_dir/config" XDG_CACHE_HOME="$probe_dir/cache"
export XDG_STATE_HOME="$probe_dir/state" XDG_DATA_HOME="$probe_dir/data"
export XDG_SESSION_TYPE=x11 KUROCAPTURE_TEST_X11=1 NO_AT_BRIDGE=1 GTK_USE_PORTAL=0 QT_ACCESSIBILITY=0 QT_IM_MODULE=compose
if [[ $mode == xephyr ]]; then
    export XDG_CURRENT_DESKTOP=Xephyr
    dbus-run-session -- "$@"
    exit $?
fi
export XDG_CURRENT_DESKTOP=GNOME GSETTINGS_BACKEND=dconf KUROCAPTURE_TEST_GNOME=1 GNOME_SHELL_SESSION_MODE=gnome
dbus-run-session -- bash -ceu '
    probe_dir=$1
    shift
    export DBUS_SYSTEM_BUS_ADDRESS="$DBUS_SESSION_BUS_ADDRESS"
    gsettings set org.gnome.shell disable-user-extensions false
    gsettings set org.gnome.shell enabled-extensions "[\"ubuntu-appindicators@ubuntu.com\"]"
    gjs tests/gnome_screen_lock.js >"$probe_dir/lock.log" 2>&1 &
    lock_pid=$!
    gnome-shell --x11 --replace >"$probe_dir/shell.log" 2>&1 &
    shell_pid=$!
    gsd_pid=""
    trap "kill $shell_pid $gsd_pid $lock_pid 2>/dev/null || true" EXIT
    for _ in {1..30}; do
        if gdbus call --session --dest org.gnome.Shell --object-path /org/gnome/Shell \
            --method org.freedesktop.DBus.Peer.Ping >/dev/null 2>&1; then
            break
        fi
        sleep .2
    done
    /usr/libexec/gsd-media-keys >"$probe_dir/gsd.log" 2>&1 &
    gsd_pid=$!
    for _ in {1..25}; do
        if gdbus call --session --dest org.gnome.SettingsDaemon.MediaKeys \
            --object-path /org/gnome/SettingsDaemon/MediaKeys \
            --method org.freedesktop.DBus.Peer.Ping >/dev/null 2>&1; then
            break
        fi
        sleep .2
    done
    "$@" || { tail -n 12 "$probe_dir/shell.log" "$probe_dir/gsd.log"; exit 1; }
' _ "$probe_dir" "$@"
