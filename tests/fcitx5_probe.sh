#!/usr/bin/env bash
# Use the system Fcitx5 daemon and Qt6 IBus frontend in the nested session.
set -eu
[[ ${KUROCAPTURE_TEST_GNOME:-} == 1 && ${XDG_CONFIG_HOME:-} == /tmp/sc-v014-gnome.*/config ]]
unset IBUS_ADDRESS IBUS_USE_PORTAL IBUS_ADDRESS_FILE QT_IM_MODULES WAYLAND_DISPLAY
mkdir -p "$XDG_CONFIG_HOME/fcitx5"
cat > "$XDG_CONFIG_HOME/fcitx5/profile" <<'PROFILE'
[Groups/0]
Name=Default
Default Layout=us
DefaultIM=pinyin

[Groups/0/Items/0]
Name=keyboard-us
Layout=

[Groups/0/Items/1]
Name=pinyin
Layout=

[Groups/0/Items/2]
Name=mozc
Layout=

[GroupOrder]
0=Default
PROFILE
fcitx5 --enable ibusfrontend --disable cloudpinyin >"$XDG_RUNTIME_DIR/fcitx5.log" 2>&1 &
worker=$!
trap 'kill "$worker" 2>/dev/null || true' EXIT
for _ in {1..30}; do
    f="$XDG_CONFIG_HOME/ibus/bus/$(cat /etc/machine-id)-unix-${DISPLAY#:}"
    if [[ -s $f ]] && rg -q '^IBUS_ADDRESS=.+' "$f"; then
        break
    fi
    sleep .1
done
# Fcitx 5.0.14 rechecks IBus ownership 1.5 seconds after reporting its address.
sleep 2
export QT_IM_MODULE=fcitx
export QT_SCALE_FACTOR=1
failed=0
.venv/bin/python tests/v015_native_probe.py --language pinyin || failed=1
export QT_SCALE_FACTOR=1.25
.venv/bin/python tests/v015_native_probe.py --language mozc || failed=1
exit "$failed"
