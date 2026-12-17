"""Bundled flat icon path resolution and desktop identity setup."""

from __future__ import annotations

import pathlib
from typing import Any

APP_ID = "linux-sidecar"
APP_NAME = "Linux Sidecar"
ICON_NAME_ACTIVE = "linux-sidecar"
ICON_NAME_INACTIVE = "linux-sidecar-inactive"


def assets_dir() -> pathlib.Path:
    return pathlib.Path(__file__).resolve().parent / "assets"


def icon_file_path(active: bool = True) -> pathlib.Path:
    filename = f"{ICON_NAME_ACTIVE}.svg" if active else f"{ICON_NAME_INACTIVE}.svg"
    return assets_dir() / filename


def tray_icon_spec(active: bool = True) -> str:
    """Return an absolute SVG path for StatusNotifierItem hosts, falling back to theme name."""
    path = icon_file_path(active=active)
    if path.is_file():
        return str(path)
    return ICON_NAME_ACTIVE if active else ICON_NAME_INACTIVE


def notification_icon(active: bool = True) -> str:
    return tray_icon_spec(active=active)


def configure_app_identity(glib_mod: Any, gtk_mod: Any | None = None) -> None:
    """Set Wayland app_id (prgname), application name, and default GTK window icon."""
    set_prgname = getattr(glib_mod, "set_prgname", None)
    if callable(set_prgname):
        try:
            set_prgname(APP_ID)
        except Exception:
            pass
    set_app_name = getattr(glib_mod, "set_application_name", None)
    if callable(set_app_name):
        try:
            get_app_name = getattr(glib_mod, "get_application_name", None)
            if not (callable(get_app_name) and get_app_name() == APP_NAME):
                set_app_name(APP_NAME)
        except Exception:
            pass

    if gtk_mod is None:
        return
    win_cls = getattr(gtk_mod, "Window", None)
    if win_cls is None:
        return

    svg_path = icon_file_path(active=True)
    set_default_file = getattr(win_cls, "set_default_icon_from_file", None)
    if svg_path.is_file() and callable(set_default_file):
        try:
            set_default_file(str(svg_path))
            return
        except Exception:
            pass
    set_default_name = getattr(win_cls, "set_default_icon_name", None)
    if callable(set_default_name):
        try:
            set_default_name(ICON_NAME_ACTIVE)
        except Exception:
            pass
