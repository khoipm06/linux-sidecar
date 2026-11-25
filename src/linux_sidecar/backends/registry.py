"""Display backend auto-detection and factory registry."""

from __future__ import annotations

import os
import shutil
from typing import Any, Mapping

from linux_sidecar.backends.base import DisplayBackend
from linux_sidecar.backends.custom import CustomBackend
from linux_sidecar.backends.hyprland import HyprlandBackend
from linux_sidecar.backends.kde_wayland import KdeWaylandBackend
from linux_sidecar.backends.sway import SwayBackend
from linux_sidecar.backends.x11 import X11Backend
from linux_sidecar.config import str_field

BACKEND_CLASSES: dict[str, type[DisplayBackend]] = {
    "kde-wayland": KdeWaylandBackend,
    "hyprland": HyprlandBackend,
    "sway": SwayBackend,
    "x11": X11Backend,
    "custom": CustomBackend,
}


def detect_backend_name(env: Mapping[str, str] | None = None) -> str | None:
    environ = os.environ if env is None else env
    if environ.get("HYPRLAND_INSTANCE_SIGNATURE") and shutil.which("hyprctl"):
        return "hyprland"
    if environ.get("SWAYSOCK") and shutil.which("swaymsg"):
        return "sway"

    session_type = environ.get("XDG_SESSION_TYPE", "").strip().lower()
    desktop = environ.get("XDG_CURRENT_DESKTOP", "").upper()
    if (session_type == "wayland" or environ.get("WAYLAND_DISPLAY")) and "KDE" in desktop:
        return "kde-wayland"
    if session_type == "x11" or (environ.get("DISPLAY") and not environ.get("WAYLAND_DISPLAY")):
        return "x11"
    if "KDE" in desktop and shutil.which("kscreen-doctor"):
        return "kde-wayland"
    return None


def create_backend(config: dict[str, Any], env: Mapping[str, str] | None = None) -> DisplayBackend | None:
    configured = str_field(config, "display_backend", "auto")
    name = detect_backend_name(env) if configured == "auto" else configured
    if not name or name not in BACKEND_CLASSES:
        return None
    return BACKEND_CLASSES[name](config)
