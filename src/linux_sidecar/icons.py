"""Bundled flat icon path resolution for GUI, tray, and desktop notifications."""

from __future__ import annotations

import pathlib

ICON_NAME_ACTIVE = "linux-sidecar"
ICON_NAME_INACTIVE = "linux-sidecar-inactive"


def assets_dir() -> pathlib.Path:
    return pathlib.Path(__file__).resolve().parent / "assets"


def icon_file_path(active: bool = True) -> pathlib.Path:
    filename = f"{ICON_NAME_ACTIVE}.svg" if active else f"{ICON_NAME_INACTIVE}.svg"
    return assets_dir() / filename


def notification_icon(active: bool = True) -> str:
    path = icon_file_path(active=active)
    if path.is_file():
        return str(path)
    return ICON_NAME_ACTIVE if active else ICON_NAME_INACTIVE
