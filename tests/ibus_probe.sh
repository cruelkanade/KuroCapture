#!/usr/bin/env bash
# Exercise native IBus with an isolated X11 input session.
set -eu
[[ ${KUROCAPTURE_TEST_X11:-} == 1 && $HOME == /tmp/sc-v014-*/home ]]
unset IBUS_ADDRESS IBUS_USE_PORTAL IBUS_ADDRESS_FILE QT_IM_MODULE QT_IM_MODULES
export GTK_IM_MODULE=ibus XMODIFIERS=@im=ibus GSETTINGS_BACKEND=dconf
ibus-daemon --xim --panel disable >"$XDG_RUNTIME_DIR/ibus.log" 2>&1 &
worker=$!
trap 'kill "$worker" 2>/dev/null || true' EXIT
for _ in {1..30}; do
    if ibus engine xkb:us::eng >/dev/null 2>&1; then
        break
    fi
    sleep .1
done
# Prime the engine before testing the switch in a focused editor.
for _ in {1..8}; do
    if ibus engine libpinyin && [[ $(ibus engine) == libpinyin ]]; then
        break
    fi
    sleep .2
done
[[ $(ibus engine) == libpinyin ]]
ibus engine xkb:us::eng
.venv/bin/python tests/v016_ime_probe.py --ibus
