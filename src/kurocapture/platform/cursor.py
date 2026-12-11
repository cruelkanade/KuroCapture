"""Use the GNOME cursor preferences as startup defaults for Qt XCB."""

import ast
import subprocess


def gnome_cursor_defaults(platform, env):
    """Return only missing environment values, without modifying GNOME settings."""
    desktops = env.get("XDG_CURRENT_DESKTOP", "").casefold().split(":")
    if platform != "xcb" or not {"gnome", "gnome-classic"}.intersection(desktops):
        return {}

    defaults = {}
    for variable, setting in (("XCURSOR_THEME", "cursor-theme"), ("XCURSOR_SIZE", "cursor-size")):
        if variable in env:
            continue
        try:
            result = subprocess.run(["gsettings", "get", "org.gnome.desktop.interface", setting],
                                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                    text=True, timeout=.5, check=True, env=env)
            value = ast.literal_eval(result.stdout.strip())
        except (OSError, subprocess.SubprocessError, ValueError, SyntaxError):
            continue
        if type(value) is int and setting == "cursor-size" and value > 0:
            defaults[variable] = str(value)
        elif isinstance(value, str) and setting == "cursor-theme" and value.strip() and value.isprintable():
            defaults[variable] = value
    return defaults
