"""Host desktop theme synchronization for GTK3 windows."""

from __future__ import annotations

import os
import pathlib
from typing import Any, Iterable, Mapping

DEFAULT_THEME_DIRS = (
    pathlib.Path("/usr/share/themes"),
    pathlib.Path("/usr/local/share/themes"),
)


def find_installed_gtk3_themes(search_dirs: Iterable[pathlib.Path] | None = None) -> set[str]:
    if search_dirs is None:
        xdg_data = os.environ.get("XDG_DATA_HOME")
        data_home = pathlib.Path(xdg_data).expanduser() if xdg_data else pathlib.Path.home() / ".local/share"
        dirs = [
            *DEFAULT_THEME_DIRS,
            data_home / "themes",
            pathlib.Path.home() / ".themes",
        ]
    else:
        dirs = list(search_dirs)

    found: set[str] = set()
    for root in dirs:
        if not root.is_dir():
            continue
        try:
            for entry in root.iterdir():
                if entry.is_dir() and (entry / "gtk-3.0").is_dir():
                    found.add(entry.name)
        except OSError:
            continue
    return found


def has_kde_gtk3_colors_css(env: Mapping[str, str] | None = None) -> bool:
    environ = os.environ if env is None else env
    xdg_config = environ.get("XDG_CONFIG_HOME")
    base = pathlib.Path(xdg_config).expanduser() if xdg_config else pathlib.Path.home() / ".config"
    return (base / "gtk-3.0" / "colors.css").is_file()


def parse_color_scheme_prefer_dark(
    appearance_scheme: Any = None,
    gnome_scheme: Any = None,
) -> bool | None:
    if isinstance(appearance_scheme, int) and not isinstance(appearance_scheme, bool):
        if appearance_scheme == 1:
            return True
        if appearance_scheme == 2:
            return False
    if isinstance(gnome_scheme, str):
        lower = gnome_scheme.strip().lower()
        if lower == "prefer-dark":
            return True
        if lower in ("prefer-light", "default"):
            return False
    return None


def choose_fallback_gtk_theme(
    current_theme: str,
    portal_gtk_theme: str,
    prefer_dark: bool | None,
    desktop: str,
    has_kde_colors: bool,
    installed_themes: set[str],
    gtk_theme_env: str = "",
) -> str | None:
    if gtk_theme_env.strip():
        return None
    cur = current_theme.strip()
    is_builtin_default = cur in ("", "Default", "Adwaita")
    if not is_builtin_default:
        return None

    portal_clean = portal_gtk_theme.strip()
    if portal_clean and portal_clean != "Default" and portal_clean in installed_themes:
        return portal_clean if portal_clean != cur else None

    if "KDE" in desktop.upper() or has_kde_colors:
        # KDE's Breeze GTK3 theme reads ~/.config/gtk-3.0/colors.css dynamically
        # to mirror both dark and light Plasma color schemes.
        if has_kde_colors and "Breeze" in installed_themes:
            return "Breeze"
        if prefer_dark is True and "Breeze-Dark" in installed_themes:
            return "Breeze-Dark"
        if "Breeze" in installed_themes:
            return "Breeze"
    return None


def _unwrap_portal_value(val: Any) -> Any:
    while hasattr(val, "unpack"):
        val = val.unpack()
    if isinstance(val, tuple) and len(val) == 1:
        return _unwrap_portal_value(val[0])
    return val


def _apply_theme_values(
    settings: Any,
    prefer_dark: bool | None,
    portal_gtk_theme: str,
    env: Mapping[str, str],
) -> None:
    if prefer_dark is not None:
        settings.set_property("gtk-application-prefer-dark-theme", prefer_dark)

    current_theme = str(settings.get_property("gtk-theme-name") or "")
    fallback = choose_fallback_gtk_theme(
        current_theme=current_theme,
        portal_gtk_theme=portal_gtk_theme,
        prefer_dark=prefer_dark,
        desktop=env.get("XDG_CURRENT_DESKTOP", ""),
        has_kde_colors=has_kde_gtk3_colors_css(env),
        installed_themes=find_installed_gtk3_themes(),
        gtk_theme_env=env.get("GTK_THEME", ""),
    )
    if fallback:
        settings.set_property("gtk-theme-name", fallback)


def sync_gtk_theme(Gtk: Any, GLib: Any = None, Gio: Any = None) -> Any:
    """Sync GTK3 theme and dark preference with the host desktop via xdg-desktop-portal.

    Returns the D-Bus proxy when subscribed to live SettingChanged events so the
    caller can keep it referenced for the lifetime of the window.
    """
    get_default = getattr(getattr(Gtk, "Settings", None), "get_default", None)
    if get_default is None:
        return None
    settings = get_default()
    if settings is None:
        return None

    env = os.environ
    prefer_dark: bool | None = None
    portal_gtk_theme = ""
    proxy: Any = None

    if Gio is None or GLib is None:
        try:
            from gi.repository import Gio as _Gio
            from gi.repository import GLib as _GLib

            Gio = Gio or _Gio
            GLib = GLib or _GLib
        except Exception:
            Gio = None

    if Gio is not None and GLib is not None and hasattr(Gio, "bus_get_sync"):
        try:
            bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
            proxy = Gio.DBusProxy.new_sync(
                bus,
                Gio.DBusProxyFlags.NONE,
                None,
                "org.freedesktop.portal.Desktop",
                "/org/freedesktop/portal/desktop",
                "org.freedesktop.portal.Settings",
                None,
            )

            def _read_key(namespace: str, key: str) -> Any:
                try:
                    res = proxy.call_sync(
                        "Read",
                        GLib.Variant("(ss)", (namespace, key)),
                        Gio.DBusCallFlags.NONE,
                        1500,
                        None,
                    )
                    return _unwrap_portal_value(res)
                except Exception:
                    return None

            appearance_scheme = _read_key("org.freedesktop.appearance", "color-scheme")
            gnome_scheme = _read_key("org.gnome.desktop.interface", "color-scheme")
            prefer_dark = parse_color_scheme_prefer_dark(appearance_scheme, gnome_scheme)
            raw_theme = _read_key("org.gnome.desktop.interface", "gtk-theme")
            if isinstance(raw_theme, str):
                portal_gtk_theme = raw_theme

            def _on_signal(_proxy: Any, _sender: str, signal_name: str, params: Any) -> None:
                if signal_name != "SettingChanged":
                    return
                try:
                    ns, key, raw_value = params.unpack()
                except Exception:
                    return
                value = _unwrap_portal_value(raw_value)
                if ns == "org.freedesktop.appearance" and key == "color-scheme":
                    dark = parse_color_scheme_prefer_dark(appearance_scheme=value)
                elif ns == "org.gnome.desktop.interface" and key == "color-scheme":
                    dark = parse_color_scheme_prefer_dark(gnome_scheme=value)
                elif ns == "org.gnome.desktop.interface" and key == "gtk-theme":
                    if (
                        not env.get("GTK_THEME", "").strip()
                        and isinstance(value, str)
                        and value.strip()
                        and value.strip() in find_installed_gtk3_themes()
                    ):
                        settings.set_property("gtk-theme-name", value.strip())
                    return
                else:
                    return

                if dark is None:
                    return
                settings.set_property("gtk-application-prefer-dark-theme", dark)
                if not env.get("GTK_THEME", "").strip() and not has_kde_gtk3_colors_css(env):
                    cur_theme = str(settings.get_property("gtk-theme-name") or "").strip()
                    if cur_theme in ("Breeze", "Breeze-Dark"):
                        installed = find_installed_gtk3_themes()
                        desired = "Breeze-Dark" if dark else "Breeze"
                        if desired in installed and desired != cur_theme:
                            settings.set_property("gtk-theme-name", desired)

            proxy.connect("g-signal", _on_signal)
        except Exception:
            proxy = None

    _apply_theme_values(settings, prefer_dark, portal_gtk_theme, env)
    return proxy
