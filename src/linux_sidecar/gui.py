"""Native GTK3 Dashboard & Settings GUI for linux-sidecar."""

from __future__ import annotations

import math
import pathlib
import shlex
import shutil
import signal
import sys
import threading
from dataclasses import dataclass, field
from typing import Any, Callable

from linux_sidecar import __version__
from linux_sidecar.backends import create_backend
from linux_sidecar.config import (
    load_config,
    parse_resolution,
    save_config,
    str_field,
    validate_config,
)
from linux_sidecar.controller import SidecarController
from linux_sidecar.discover import (
    DiscoveredClient,
    configure_sunshine_conf,
    discover_lan_clients,
    find_sunshine_config_dir,
    preferred_client_address,
)
from linux_sidecar.icons import ICON_NAME_ACTIVE, configure_app_identity, icon_file_path
from linux_sidecar.layout import infer_position_from_offset, snap_virtual_position
from linux_sidecar.theme import sync_gtk_theme

BACKEND_OPTIONS: tuple[tuple[str, str], ...] = (
    ("auto", "Auto (Recommended)"),
    ("kde-wayland", "KDE Plasma Wayland"),
    ("hyprland", "Hyprland"),
    ("sway", "Sway"),
    ("x11", "X11 (xrandr)"),
    ("custom", "Custom Command"),
)

POSITION_OPTIONS: tuple[tuple[str, str], ...] = (
    ("left", "Left"),
    ("right", "Right"),
    ("above", "Above"),
    ("below", "Below"),
)

CLIENT_MODE_OPTIONS: tuple[tuple[str, str], ...] = (
    ("manual", "Manual"),
    ("ssh-systemd", "SSH Kiosk"),
    ("command", "Command"),
)

RESOLUTION_PRESETS: tuple[tuple[str, str], ...] = (
    ("1920x1080", "1920x1080 (16:9)"),
    ("2560x1440", "2560x1440 (16:9)"),
    ("2560x1600", "2560x1600 (16:10)"),
    ("1920x1200", "1920x1200 (16:10)"),
    ("1280x800", "1280x800 (16:10)"),
    ("1280x720", "1280x720 (16:9)"),
)

_FALLBACK_CSS = b"""
@define-color success_color #27ae60;
@define-color warning_color #e67e22;
@define-color error_color #da4453;
@define-color borders rgba(127, 127, 127, 0.35);
"""

_APP_CSS = b"""
.sidecar-header {
    background-color: mix(@theme_bg_color, @theme_base_color, 0.28);
    border-bottom: 1px solid alpha(@borders, 0.65);
    padding: 8px 14px;
}
.sidecar-footer {
    background-color: mix(@theme_bg_color, @theme_base_color, 0.28);
    border-top: 1px solid alpha(@borders, 0.65);
    padding: 8px 14px;
}
.sidecar-title {
    font-weight: 700;
    font-size: 1.04em;
}
.sidecar-group-label {
    font-weight: 700;
    font-size: 0.90em;
    color: alpha(@theme_fg_color, 0.80);
}
list.sidecar-list {
    background-color: @theme_base_color;
    border: 1px solid alpha(@borders, 0.85);
    border-radius: 8px;
}
list.sidecar-list > row {
    background-color: transparent;
    padding: 0;
    border-bottom: 1px solid alpha(@borders, 0.40);
}
list.sidecar-list > row:first-child {
    border-top-left-radius: 7px;
    border-top-right-radius: 7px;
}
list.sidecar-list > row:last-child {
    border-bottom-style: none;
    border-bottom-left-radius: 7px;
    border-bottom-right-radius: 7px;
}
list.sidecar-list > row.activatable:hover {
    background-color: alpha(@theme_fg_color, 0.05);
}
list.sidecar-list > row.activatable:selected,
list.sidecar-list > row.activatable:active {
    background-color: alpha(@theme_selected_bg_color, 0.16);
    color: @theme_fg_color;
}
.sidecar-row-title {
    font-weight: 600;
}
.sidecar-row-subtitle {
    font-size: 0.88em;
    color: alpha(@theme_fg_color, 0.68);
}
.sidecar-canvas-frame {
    background-color: @theme_base_color;
    border: 1px solid alpha(@borders, 0.85);
    border-radius: 8px;
}
.sidecar-canvas-bar {
    border-top: 1px solid alpha(@borders, 0.45);
    padding: 6px 10px;
}
.sidecar-pill {
    border-radius: 999px;
    padding: 1px 2px;
    border: 1px solid transparent;
    background-color: transparent;
}
.sidecar-pill label {
    color: alpha(@theme_fg_color, 0.68);
    font-size: 0.84em;
    font-weight: 500;
}
.sidecar-dot {
    min-width: 7px;
    min-height: 7px;
    border-radius: 999px;
    background-color: alpha(@theme_fg_color, 0.45);
}
.sidecar-pill.state-ok {
    background-color: transparent;
    border-color: transparent;
}
.sidecar-pill.state-ok label {
    color: alpha(@theme_fg_color, 0.68);
}
.sidecar-pill.state-active {
    padding: 2px 8px;
    background-color: alpha(@theme_fg_color, 0.06);
    border-color: alpha(@borders, 0.72);
}
.sidecar-pill.state-active label {
    color: @theme_fg_color;
    font-weight: 600;
}
.sidecar-pill.state-active .sidecar-dot {
    background-color: @theme_selected_bg_color;
}
.sidecar-pill.state-warn {
    padding: 2px 8px;
    background-color: alpha(@warning_color, 0.11);
    border-color: alpha(@warning_color, 0.38);
}
.sidecar-pill.state-warn label {
    color: @theme_fg_color;
    font-weight: 600;
}
.sidecar-pill.state-warn .sidecar-dot {
    background-color: @warning_color;
}
.sidecar-pill.state-error {
    padding: 2px 8px;
    background-color: alpha(@error_color, 0.11);
    border-color: alpha(@error_color, 0.38);
}
.sidecar-pill.state-error label {
    color: @theme_fg_color;
    font-weight: 600;
}
.sidecar-pill.state-error .sidecar-dot {
    background-color: @error_color;
}
infobar.sidecar-infobar {
    border-radius: 8px;
}
infobar.sidecar-infobar.warning > revealer > box {
    background-color: alpha(@warning_color, 0.10);
    border: 1px solid alpha(@warning_color, 0.38);
    border-radius: 8px;
    color: @theme_fg_color;
}
infobar.sidecar-infobar.error > revealer > box {
    background-color: alpha(@error_color, 0.10);
    border: 1px solid alpha(@error_color, 0.38);
    border-radius: 8px;
    color: @theme_fg_color;
}
infobar.sidecar-infobar button {
    background-color: @theme_bg_color;
    color: @theme_fg_color;
    border-color: @borders;
}
.diag-icon-ok {
    color: alpha(@theme_fg_color, 0.48);
}
.diag-icon-warn {
    color: @warning_color;
}
.diag-icon-error {
    color: @error_color;
}
.diag-icon-info {
    color: alpha(@theme_fg_color, 0.55);
}
.sidecar-mono {
    font-family: monospace;
    font-size: 0.90em;
}
.sidecar-feedback-error {
    color: @error_color;
}
.sidecar-segmented,
.sidecar-nav {
    background-color: alpha(@theme_fg_color, 0.04);
    border: 1px solid alpha(@borders, 0.72);
    border-radius: 6px;
    padding: 2px;
}
.sidecar-segmented > button,
.sidecar-segmented > button:backdrop,
.sidecar-nav > button,
.sidecar-nav > button:backdrop {
    background-image: none;
    background-color: transparent;
    border: none;
    box-shadow: none;
    border-radius: 4px;
    padding: 4px 12px;
    min-height: 22px;
    margin: 0;
    color: alpha(@theme_fg_color, 0.78);
    font-weight: 500;
}
.sidecar-segmented > button:hover,
.sidecar-nav > button:hover {
    background-color: alpha(@theme_fg_color, 0.07);
    color: @theme_fg_color;
}
.sidecar-segmented > button:checked,
.sidecar-segmented > button:checked:backdrop,
.sidecar-nav > button:checked,
.sidecar-nav > button:checked:backdrop {
    background-image: none;
    background-color: alpha(@theme_fg_color, 0.16);
    border: none;
    box-shadow: none;
    color: @theme_fg_color;
    font-weight: 600;
}
.sidecar-nav > button.needs-attention {
    padding-right: 16px;
}
switch.sidecar-switch:checked,
switch.sidecar-switch:checked:backdrop {
    background-color: @theme_selected_bg_color;
    border-color: @theme_selected_bg_color;
}
switch.sidecar-switch:checked:disabled,
switch.sidecar-switch:checked:disabled:backdrop {
    background-color: alpha(@theme_selected_bg_color, 0.45);
    border-color: alpha(@theme_selected_bg_color, 0.45);
}
popover.sidecar-popover {
    padding: 4px;
}
"""

_PILL_STATE_CLASSES = ("state-ok", "state-active", "state-warn", "state-error")
_DIAG_ICON_CLASSES = ("diag-icon-ok", "diag-icon-warn", "diag-icon-error", "diag-icon-info")


def _load_gtk():
    import gi

    gi.require_version("Gtk", "3.0")
    try:
        gi.require_version("Pango", "1.0")
        gi.require_version("PangoCairo", "1.0")
    except ValueError:
        pass
    from gi.repository import GLib, Gtk

    return Gtk, GLib


def _pango_ellipsize_end() -> Any:
    try:
        from gi.repository import Pango

        return Pango.EllipsizeMode.END
    except Exception:
        return None


def _add_class(widget: Any, *classes: str) -> None:
    ctx = widget.get_style_context() if hasattr(widget, "get_style_context") else None
    if ctx is None:
        return
    for cls in classes:
        ctx.add_class(cls)


def _remove_class(widget: Any, *classes: str) -> None:
    ctx = widget.get_style_context() if hasattr(widget, "get_style_context") else None
    if ctx is None or not hasattr(ctx, "remove_class"):
        return
    for cls in classes:
        ctx.remove_class(cls)


def _set_tooltip(widget: Any, text: str) -> None:
    if hasattr(widget, "set_tooltip_text"):
        widget.set_tooltip_text(text or None)


def _set_accessible_name(widget: Any, name: str) -> None:
    get_acc = getattr(widget, "get_accessible", None)
    if callable(get_acc):
        try:
            acc = get_acc()
            if acc is not None and hasattr(acc, "set_name"):
                acc.set_name(name)
        except Exception:
            pass


def _set_align(widget: Any, *, halign: Any = None, valign: Any = None, xalign: float | None = None) -> None:
    if halign is not None and hasattr(widget, "set_halign"):
        widget.set_halign(halign)
    if valign is not None and hasattr(widget, "set_valign"):
        widget.set_valign(valign)
    if xalign is not None and hasattr(widget, "set_xalign"):
        widget.set_xalign(xalign)


def _set_margins(widget: Any, top: int = 0, bottom: int = 0, start: int = 0, end: int = 0) -> None:
    if hasattr(widget, "set_margin_top"):
        widget.set_margin_top(top)
    if hasattr(widget, "set_margin_bottom"):
        widget.set_margin_bottom(bottom)
    if hasattr(widget, "set_margin_start"):
        widget.set_margin_start(start)
    if hasattr(widget, "set_margin_end"):
        widget.set_margin_end(end)


def _resolve_symbolic_icon_name(Gtk: Any, icon_name: str, fallback: str = "") -> str:
    icon_theme_cls = getattr(Gtk, "IconTheme", None)
    get_default = getattr(icon_theme_cls, "get_default", None) if icon_theme_cls is not None else None
    if callable(get_default) and fallback:
        try:
            theme = get_default()
            if theme is not None and hasattr(theme, "has_icon") and not theme.has_icon(icon_name):
                return fallback
        except Exception:
            pass
    return icon_name


def _build_symbolic_icon(Gtk: Any, icon_name: str, fallback: str = "", size_name: str = "MENU") -> Any:
    image_cls = getattr(Gtk, "Image", None)
    new_from_name = getattr(image_cls, "new_from_icon_name", None) if image_cls is not None else None
    icon_size = getattr(getattr(Gtk, "IconSize", None), size_name, None)
    if callable(new_from_name) and icon_size is not None:
        resolved = _resolve_symbolic_icon_name(Gtk, icon_name, fallback=fallback)
        try:
            return new_from_name(resolved, icon_size)
        except Exception:
            return None
    return None


@dataclass
class ScreenRect:
    name: str
    subtitle: str
    x: float
    y: float
    width: float
    height: float
    is_virtual: bool = False
    is_primary: bool = False
    enabled: bool = True
    state: str = "physical"


@dataclass
class TopologyLayout:
    physical: list[ScreenRect]
    virtual: ScreenRect
    link: tuple[float, float, float, float] | None
    position: str
    state: str
    phys_world: list[tuple[int, int, int, int]] = field(default_factory=list)
    virtual_world: tuple[int, int, int, int] = (0, 0, 1920, 1080)
    origin_x: float = 0.0
    origin_y: float = 0.0
    world_min_x: float = 0.0
    world_min_y: float = 0.0
    scale: float = 1.0


def _compute_topology_rects(
    status: dict[str, Any],
    width: float,
    height: float,
    *,
    custom_offset: tuple[int, int] | None = None,
    frozen_frame: tuple[float, float, float, float, float] | None = None,
) -> TopologyLayout:
    """Compute flat-2D display rectangles normalized to canvas coordinates."""
    position = str(status.get("position", "right"))
    if position not in ("left", "right", "above", "below"):
        position = "right"

    parsed_res = parse_resolution(str(status.get("resolution", "1920x1080")))
    vw, vh = parsed_res if parsed_res is not None else (1920, 1080)
    virtual_active = bool(status.get("virtual_active", False))
    streaming = bool(status.get("moonlight_streaming", False))
    capture_mismatch = bool(status.get("capture_mismatch", False))
    captured_output = str(status.get("captured_output") or "")
    client_failed = bool(status.get("client_service_failed", False))
    raw_svc = str(status.get("raw_service_state", ""))

    if virtual_active and capture_mismatch:
        v_state = "warn"
    elif virtual_active and (client_failed or raw_svc == "failed"):
        v_state = "error"
    elif virtual_active and streaming:
        v_state = "streaming"
    elif virtual_active:
        v_state = "active"
    else:
        v_state = "inactive"

    raw_phys = list(status.get("physical_displays") or [])
    raw_phys.sort(key=lambda d: (int(d.get("priority", 99)), str(d.get("name", ""))))
    has_real_coords = bool(raw_phys) and all(
        int(d.get("width", 0)) > 0 and int(d.get("height", 0)) > 0 for d in raw_phys
    )

    world_phys: list[dict[str, Any]] = []
    if not raw_phys:
        world_phys.append({
            "name": str(status.get("host_name") or "Host Display"),
            "subtitle": "Physical",
            "x": 0.0,
            "y": 0.0,
            "w": 1920.0,
            "h": 1080.0,
            "primary": True,
            "enabled": True,
            "state": "physical",
        })
    else:
        cursor_x = 0.0
        for idx, disp in enumerate(raw_phys):
            dw = float(disp.get("width", 1920)) if has_real_coords else 1920.0
            dh = float(disp.get("height", 1080)) if has_real_coords else 1080.0
            dx = float(disp.get("x", cursor_x)) if has_real_coords else cursor_x
            dy = float(disp.get("y", 0.0)) if has_real_coords else 0.0
            cursor_x += dw
            enabled = bool(disp.get("enabled", True))
            d_name = str(disp.get("name", f"Display {idx + 1}"))
            d_state = "warn" if (capture_mismatch and captured_output == d_name) else (
                "physical" if enabled else "disabled"
            )
            if has_real_coords:
                sub = f"{int(dw)}x{int(dh)}" if enabled else "Off"
            else:
                sub = "Active" if enabled else "Off"
            world_phys.append({
                "name": d_name,
                "subtitle": sub,
                "x": dx,
                "y": dy,
                "w": dw,
                "h": dh,
                "primary": int(disp.get("priority", idx + 1)) == 1 or idx == 0,
                "enabled": enabled,
                "state": d_state,
            })

    raw_phys_min_x = min(p["x"] for p in world_phys)
    raw_phys_min_y = min(p["y"] for p in world_phys)
    for p in world_phys:
        p["x"] -= raw_phys_min_x
        p["y"] -= raw_phys_min_y

    enabled_phys = [p for p in world_phys if p["enabled"]] or world_phys
    phys_world_rects = [
        (int(round(p["x"])), int(round(p["y"])), int(round(p["w"])), int(round(p["h"])))
        for p in enabled_phys
    ]
    phys_min_x = min(p["x"] for p in world_phys)
    phys_min_y = min(p["y"] for p in world_phys)
    phys_max_x = max(p["x"] + p["w"] for p in world_phys)
    phys_max_y = max(p["y"] + p["h"] for p in world_phys)

    actual_pos = status.get("actual_pos")
    cfg_vx = status.get("virtual_x")
    cfg_vy = status.get("virtual_y")
    has_cfg_offset = (
        cfg_vx is not None
        and cfg_vy is not None
        and not isinstance(cfg_vx, (bool, float))
        and not isinstance(cfg_vy, (bool, float))
    )

    if custom_offset is not None:
        sx, sy = snap_virtual_position(
            custom_offset[0], custom_offset[1], vw, vh, phys_world_rects
        )
        vx, vy = float(sx), float(sy)
        position = infer_position_from_offset(sx, sy, vw, vh, phys_world_rects)
    elif (
        virtual_active
        and has_real_coords
        and isinstance(actual_pos, (list, tuple))
        and len(actual_pos) == 2
    ):
        vx = float(actual_pos[0]) - raw_phys_min_x
        vy = float(actual_pos[1]) - raw_phys_min_y
        position = infer_position_from_offset(
            int(round(vx)), int(round(vy)), vw, vh, phys_world_rects
        )
    elif has_cfg_offset:
        sx, sy = snap_virtual_position(int(cfg_vx), int(cfg_vy), vw, vh, phys_world_rects)
        vx, vy = float(sx), float(sy)
        position = infer_position_from_offset(sx, sy, vw, vh, phys_world_rects)
    elif len(enabled_phys) > 1 and position in ("above", "below"):
        primary = next((p for p in enabled_phys if p["primary"]), enabled_phys[0])
        cx = int(round(primary["x"] + (primary["w"] - vw) * 0.5))
        cy = int(round(primary["y"] - vh if position == "above" else primary["y"] + primary["h"]))
        sx, sy = snap_virtual_position(cx, cy, vw, vh, phys_world_rects)
        vx, vy = float(sx), float(sy)
    elif position == "left":
        vx, vy = phys_min_x - float(vw), phys_min_y
    elif position == "above":
        vx, vy = phys_min_x, phys_min_y - float(vh)
    elif position == "below":
        vx, vy = phys_min_x, phys_max_y
    else:
        vx, vy = phys_max_x, phys_min_y

    if frozen_frame is not None:
        ox, oy, all_min_x, all_min_y, scale = frozen_frame
    else:
        all_min_x = min(phys_min_x, vx)
        all_min_y = min(phys_min_y, vy)
        all_max_x = max(phys_max_x, vx + float(vw))
        all_max_y = max(phys_max_y, vy + float(vh))
        world_w = max(1.0, all_max_x - all_min_x)
        world_h = max(1.0, all_max_y - all_min_y)

        pad_x, pad_y = 24.0, 16.0
        avail_w = max(80.0, width - 2.0 * pad_x)
        avail_h = max(60.0, height - 2.0 * pad_y)
        scale = min(avail_w / world_w, avail_h / world_h)
        ox = (width - world_w * scale) * 0.5
        oy = (height - world_h * scale) * 0.5

    inset = 1.5
    phys_rects: list[ScreenRect] = []
    for p in world_phys:
        rx = ox + (p["x"] - all_min_x) * scale + inset
        ry = oy + (p["y"] - all_min_y) * scale + inset
        rw = max(36.0, p["w"] * scale - 2.0 * inset)
        rh = max(28.0, p["h"] * scale - 2.0 * inset)
        phys_rects.append(
            ScreenRect(
                name=p["name"],
                subtitle=p["subtitle"],
                x=rx,
                y=ry,
                width=rw,
                height=rh,
                is_virtual=False,
                is_primary=p["primary"],
                enabled=p["enabled"],
                state=p["state"],
            )
        )

    v_name = str(status.get("virtual_output") or "Virtual-1")
    client_label = str(status.get("client_name") or "").strip()
    if status.get("client_mode") == "ssh-systemd" and client_label:
        v_title = f"{v_name} · {client_label}"
    else:
        v_title = v_name
    hz = int(status.get("refresh_rate", 60))
    if v_state == "inactive":
        v_sub = f"{vw}x{vh} · Standby"
    elif v_state == "streaming":
        v_sub = f"{vw}x{vh} @ {hz} Hz · Live"
    elif v_state == "warn":
        v_sub = "Capture mismatch"
    elif v_state == "error":
        v_sub = "Client error"
    else:
        v_sub = f"{vw}x{vh} @ {hz} Hz"

    vrx = ox + (vx - all_min_x) * scale + inset
    vry = oy + (vy - all_min_y) * scale + inset
    vrw = max(44.0, float(vw) * scale - 2.0 * inset)
    vrh = max(32.0, float(vh) * scale - 2.0 * inset)
    virt_rect = ScreenRect(
        name=v_title,
        subtitle=v_sub,
        x=vrx,
        y=vry,
        width=vrw,
        height=vrh,
        is_virtual=True,
        enabled=virtual_active,
        state=v_state,
    )

    return TopologyLayout(
        physical=phys_rects,
        virtual=virt_rect,
        link=None,
        position=position,
        state=v_state,
        phys_world=phys_world_rects,
        virtual_world=(int(round(vx)), int(round(vy)), int(vw), int(vh)),
        origin_x=ox,
        origin_y=oy,
        world_min_x=all_min_x,
        world_min_y=all_min_y,
        scale=scale,
    )


def _rounded_rect(cr: Any, x: float, y: float, w: float, h: float, r: float) -> None:
    r = min(r, w * 0.5, h * 0.5)
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2.0, 0.0)
    cr.arc(x + w - r, y + h - r, r, 0.0, math.pi / 2.0)
    cr.arc(x + r, y + h - r, r, math.pi / 2.0, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 1.5 * math.pi)
    cr.close_path()


class _TopologyCanvas:
    """Interactive flat-2D Cairo display layout editor."""

    def __init__(
        self,
        Gtk: Any,
        on_offset_changed: Callable[[int, int, str], None] | None = None,
    ) -> None:
        self.Gtk = Gtk
        self._on_offset_changed = on_offset_changed
        self.widget = Gtk.DrawingArea()
        if hasattr(self.widget, "set_size_request"):
            self.widget.set_size_request(-1, 184)
        self.widget.set_hexpand(True)
        if hasattr(self.widget, "set_vexpand"):
            self.widget.set_vexpand(False)
        self._status: dict[str, Any] = {}
        self._pending_offset: tuple[int, int] | None = None
        self._last_layout: TopologyLayout | None = None
        self._dragging = False
        self._hover_virtual = False
        self._grab_dx = 0.0
        self._grab_dy = 0.0
        self._drag_frame: tuple[float, float, float, float, float] | None = None

        self.widget.connect("draw", self._on_draw)
        if hasattr(self.widget, "add_events"):
            try:
                from gi.repository import Gdk

                mask = (
                    Gdk.EventMask.BUTTON_PRESS_MASK
                    | Gdk.EventMask.BUTTON_RELEASE_MASK
                    | Gdk.EventMask.POINTER_MOTION_MASK
                    | Gdk.EventMask.LEAVE_NOTIFY_MASK
                )
                self.widget.add_events(mask)
                self.widget.connect("button-press-event", self._on_button_press)
                self.widget.connect("motion-notify-event", self._on_motion)
                self.widget.connect("button-release-event", self._on_button_release)
                self.widget.connect("leave-notify-event", self._on_leave)
            except Exception:
                pass

    def update(self, status: dict[str, Any]) -> None:
        self._status = dict(status)
        if hasattr(self.widget, "queue_draw"):
            self.widget.queue_draw()

    def set_pending_offset(self, offset: tuple[int, int] | None) -> None:
        self._pending_offset = offset
        if hasattr(self.widget, "queue_draw"):
            self.widget.queue_draw()

    def get_pending_offset(self) -> tuple[int, int] | None:
        return self._pending_offset

    def _set_cursor(self, name: str | None) -> None:
        get_win = getattr(self.widget, "get_window", None)
        if not callable(get_win):
            return
        gdk_win = get_win()
        if gdk_win is None:
            return
        try:
            from gi.repository import Gdk

            if name is None:
                gdk_win.set_cursor(None)
            else:
                cur = Gdk.Cursor.new_from_name(gdk_win.get_display(), name)
                gdk_win.set_cursor(cur)
        except Exception:
            pass

    @staticmethod
    def _hit_rect(rect: ScreenRect, px: float, py: float) -> bool:
        return rect.x <= px <= rect.x + rect.width and rect.y <= py <= rect.y + rect.height

    def _on_button_press(self, _widget: Any, event: Any) -> bool:
        if getattr(event, "button", 1) != 1 or self._last_layout is None:
            return False
        layout = self._last_layout
        if not self._hit_rect(layout.virtual, float(event.x), float(event.y)):
            return False
        self._dragging = True
        self._drag_frame = (
            layout.origin_x,
            layout.origin_y,
            layout.world_min_x,
            layout.world_min_y,
            layout.scale,
        )
        world_x = (float(event.x) - layout.origin_x) / layout.scale + layout.world_min_x
        world_y = (float(event.y) - layout.origin_y) / layout.scale + layout.world_min_y
        self._grab_dx = world_x - float(layout.virtual_world[0])
        self._grab_dy = world_y - float(layout.virtual_world[1])
        self._set_cursor("grabbing")
        if hasattr(self.widget, "queue_draw"):
            self.widget.queue_draw()
        return True

    def _on_motion(self, _widget: Any, event: Any) -> bool:
        layout = self._last_layout
        if layout is None:
            return False
        if not self._dragging:
            over = self._hit_rect(layout.virtual, float(event.x), float(event.y))
            if over != self._hover_virtual:
                self._hover_virtual = over
                self._set_cursor("grab" if over else None)
            return False

        frame = self._drag_frame
        if frame is None or frame[4] <= 0:
            return False
        ox, oy, wmin_x, wmin_y, scale = frame
        raw_vx = int(round((float(event.x) - ox) / scale + wmin_x - self._grab_dx))
        raw_vy = int(round((float(event.y) - oy) / scale + wmin_y - self._grab_dy))
        vw, vh = layout.virtual_world[2], layout.virtual_world[3]
        sx, sy = snap_virtual_position(raw_vx, raw_vy, vw, vh, layout.phys_world)
        if self._pending_offset != (sx, sy):
            self._pending_offset = (sx, sy)
            pos = infer_position_from_offset(sx, sy, vw, vh, layout.phys_world)
            if self._on_offset_changed is not None:
                self._on_offset_changed(sx, sy, pos)
            if hasattr(self.widget, "queue_draw"):
                self.widget.queue_draw()
        return True

    def _on_button_release(self, _widget: Any, event: Any) -> bool:
        if not self._dragging or getattr(event, "button", 1) != 1:
            return False
        self._dragging = False
        self._drag_frame = None
        over = (
            self._last_layout is not None
            and self._hit_rect(self._last_layout.virtual, float(event.x), float(event.y))
        )
        self._hover_virtual = over
        self._set_cursor("grab" if over else None)
        if hasattr(self.widget, "queue_draw"):
            self.widget.queue_draw()
        return True

    def _on_leave(self, _widget: Any, _event: Any) -> bool:
        if not self._dragging and self._hover_virtual:
            self._hover_virtual = False
            self._set_cursor(None)
        return False

    @staticmethod
    def _lookup_rgba(
        ctx: Any,
        name: str,
        fallback: tuple[float, float, float, float],
    ) -> tuple[float, float, float, float]:
        lookup = getattr(ctx, "lookup_color", None)
        if callable(lookup):
            try:
                found, rgba = lookup(name)
                if found:
                    return (rgba.red, rgba.green, rgba.blue, rgba.alpha)
            except Exception:
                pass
        return fallback

    def _on_draw(self, widget: Any, cr: Any) -> bool:
        try:
            from gi.repository import Pango, PangoCairo
        except Exception:
            return False

        width = float(widget.get_allocated_width())
        height = float(widget.get_allocated_height())
        if width < 20 or height < 20:
            return False

        ctx = widget.get_style_context()
        fg = self._lookup_rgba(ctx, "theme_fg_color", (0.85, 0.87, 0.90, 1.0))
        bg = self._lookup_rgba(ctx, "theme_bg_color", (0.16, 0.18, 0.20, 1.0))
        base = self._lookup_rgba(ctx, "theme_base_color", (0.12, 0.14, 0.16, 1.0))
        border = self._lookup_rgba(ctx, "borders", (0.45, 0.48, 0.52, 0.5))
        accent = self._lookup_rgba(ctx, "theme_selected_bg_color", (0.24, 0.60, 0.91, 1.0))
        warn_col = self._lookup_rgba(ctx, "warning_color", (0.90, 0.49, 0.13, 1.0))
        err_col = self._lookup_rgba(ctx, "error_color", (0.85, 0.27, 0.33, 1.0))

        # Calm matte background.
        cr.set_source_rgba(base[0], base[1], base[2], 1.0)
        _rounded_rect(cr, 0.0, 0.0, width, height, 7.0)
        cr.fill()

        layout = _compute_topology_rects(
            self._status,
            width,
            height,
            custom_offset=self._pending_offset,
            frozen_frame=self._drag_frame if self._dragging else None,
        )
        self._last_layout = layout

        def draw_label_pair(rect: ScreenRect, dot_color: tuple[float, float, float, float] | None) -> None:
            pad = 8.0
            inner_w = max(12.0, rect.width - 2.0 * pad)
            title_layout = PangoCairo.create_layout(cr)
            title_layout.set_font_description(Pango.FontDescription.from_string("Sans SemiBold 9"))
            title_layout.set_alignment(Pango.Alignment.CENTER)
            title_layout.set_ellipsize(Pango.EllipsizeMode.END)
            title_layout.set_width(int(inner_w * Pango.SCALE))
            title_layout.set_text(rect.name, -1)
            _, t_h = title_layout.get_pixel_size()

            sub_layout = PangoCairo.create_layout(cr)
            sub_layout.set_font_description(Pango.FontDescription.from_string("Sans 8"))
            sub_layout.set_alignment(Pango.Alignment.CENTER)
            sub_layout.set_ellipsize(Pango.EllipsizeMode.END)
            sub_layout.set_width(int(inner_w * Pango.SCALE))
            sub_layout.set_text(rect.subtitle, -1)
            _, s_h = sub_layout.get_pixel_size()

            show_sub = rect.height >= (t_h + s_h + 16.0)
            block_h = (t_h + 3.0 + s_h) if show_sub else t_h
            start_y = rect.y + (rect.height - block_h) * 0.5

            if dot_color is not None and rect.width >= 60.0 and rect.height >= 42.0:
                cr.set_source_rgba(dot_color[0], dot_color[1], dot_color[2], 0.90)
                cr.arc(rect.x + rect.width - 10.0, rect.y + 10.0, 3.2, 0.0, 2.0 * math.pi)
                cr.fill()

            text_alpha = 0.90 if (rect.enabled or rect.is_virtual) else 0.45
            if rect.is_virtual and rect.state == "inactive" and not self._dragging:
                text_alpha = 0.72
            cr.set_source_rgba(fg[0], fg[1], fg[2], text_alpha)
            cr.move_to(rect.x + pad, start_y)
            PangoCairo.show_layout(cr, title_layout)

            if show_sub:
                cr.set_source_rgba(fg[0], fg[1], fg[2], text_alpha * 0.68)
                cr.move_to(rect.x + pad, start_y + t_h + 3.0)
                PangoCairo.show_layout(cr, sub_layout)

        # Draw physical monitors with calm KDE-like bottom bar on primary display.
        mix_fill = (
            bg[0] * 0.58 + base[0] * 0.42,
            bg[1] * 0.58 + base[1] * 0.42,
            bg[2] * 0.58 + base[2] * 0.42,
        )
        for rect in layout.physical:
            _rounded_rect(cr, rect.x, rect.y, rect.width, rect.height, 5.0)
            if rect.state == "warn":
                cr.set_source_rgba(warn_col[0], warn_col[1], warn_col[2], 0.12)
            elif rect.enabled:
                cr.set_source_rgba(mix_fill[0], mix_fill[1], mix_fill[2], 0.95)
            else:
                cr.set_source_rgba(fg[0], fg[1], fg[2], 0.04)
            cr.fill_preserve()

            cr.set_line_width(1.25)
            cr.set_dash([])
            if rect.state == "warn":
                cr.set_source_rgba(warn_col[0], warn_col[1], warn_col[2], 0.80)
            else:
                cr.set_source_rgba(border[0], border[1], border[2], 0.85)
            cr.stroke()

            if rect.is_primary and rect.enabled and rect.height >= 24.0:
                cr.set_source_rgba(fg[0], fg[1], fg[2], 0.28)
                cr.rectangle(rect.x + 1.0, rect.y + rect.height - 4.0, rect.width - 2.0, 3.0)
                cr.fill()
            draw_label_pair(rect, warn_col if rect.state == "warn" else None)

        # Draw draggable virtual monitor (calm accent when active/dragging, restrained otherwise).
        vr = layout.virtual
        _rounded_rect(cr, vr.x, vr.y, vr.width, vr.height, 5.0)
        if vr.state == "warn":
            v_col = warn_col
        elif vr.state == "error":
            v_col = err_col
        elif vr.state in ("streaming", "active") or self._dragging:
            v_col = accent
        else:
            v_col = None

        if v_col is not None:
            fill_a = 0.16 if self._dragging else 0.10
            cr.set_source_rgba(v_col[0], v_col[1], v_col[2], fill_a)
            cr.fill_preserve()
            cr.set_source_rgba(v_col[0], v_col[1], v_col[2], 0.82 if self._dragging else 0.68)
            cr.set_line_width(2.0 if self._dragging else 1.5)
            cr.set_dash([])
            cr.stroke()
            if vr.height >= 24.0:
                cr.set_source_rgba(v_col[0], v_col[1], v_col[2], 0.72)
                cr.rectangle(vr.x + 1.0, vr.y + vr.height - 4.0, vr.width - 2.0, 3.0)
                cr.fill()
        else:
            cr.set_source_rgba(fg[0], fg[1], fg[2], 0.04)
            cr.fill_preserve()
            cr.set_source_rgba(fg[0], fg[1], fg[2], 0.40)
            cr.set_line_width(1.25)
            cr.set_dash([5.0, 4.0])
            cr.stroke()
            cr.set_dash([])

        dot = warn_col if vr.state == "warn" else (err_col if vr.state == "error" else None)
        draw_label_pair(vr, dot)
        return False


class _SegmentedPicker:
    """Native GTK3 linked segmented toggle replacing Gtk.ComboBoxText for small option sets."""

    def __init__(self, Gtk: Any, options: tuple[tuple[str, str], ...]) -> None:
        self.Gtk = Gtk
        self.options = options
        self._active_id = options[0][0]
        self._syncing = False
        self._callbacks: list[Callable[[Any], None]] = []
        self.buttons: dict[str, Any] = {}

        self.widget = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        _add_class(self.widget, "sidecar-segmented")
        first_btn: Any = None
        for idx, (opt_id, label) in enumerate(options):
            if idx == 0:
                btn = Gtk.RadioButton(label=label)
                first_btn = btn
            else:
                new_from_widget = getattr(Gtk.RadioButton, "new_with_label_from_widget", None)
                if callable(new_from_widget):
                    btn = new_from_widget(first_btn, label)
                else:
                    btn = Gtk.RadioButton(group=first_btn, label=label)
            if hasattr(btn, "set_mode"):
                btn.set_mode(False)
            btn.connect("toggled", self._on_toggled, opt_id)
            self.buttons[opt_id] = btn
            self.widget.pack_start(btn, False, False, 0)

    def _on_toggled(self, btn: Any, opt_id: str) -> None:
        if self._syncing:
            return
        if not btn.get_active():
            return
        if opt_id == self._active_id:
            return
        self._active_id = opt_id
        for cb in list(self._callbacks):
            cb(self)

    def get_active_id(self) -> str:
        return self._active_id

    def set_active_id(self, value: str) -> None:
        target = value if value in self.buttons else self.options[0][0]
        self._syncing = True
        try:
            self._active_id = target
            self.buttons[target].set_active(True)
        finally:
            self._syncing = False

    def connect(self, signal_name: str, cb: Callable[[Any], None]) -> None:
        if signal_name == "changed":
            self._callbacks.append(cb)

    def set_sensitive(self, val: bool) -> None:
        self.widget.set_sensitive(val)


class _PopoverPicker:
    """Native GTK3 MenuButton + Popover picker that avoids KDE Wayland GtkMenu clipping."""

    def __init__(self, Gtk: Any, options: tuple[tuple[str, str], ...]) -> None:
        self.Gtk = Gtk
        self.options = options
        self._labels = dict(options)
        self._active_id = options[0][0]
        self._callbacks: list[Callable[[Any], None]] = []
        self.items: dict[str, Any] = {}

        self.widget = Gtk.MenuButton()
        btn_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.lbl_value = Gtk.Label(label=options[0][1])
        self.lbl_value.set_selectable(False)
        _set_align(self.lbl_value, halign=Gtk.Align.START, xalign=0.0)
        btn_box.pack_start(self.lbl_value, True, True, 0)
        arrow = _build_symbolic_icon(Gtk, "pan-down-symbolic")
        if arrow is not None:
            btn_box.pack_end(arrow, False, False, 0)
        self.widget.add(btn_box)

        self.popover = Gtk.Popover()
        _add_class(self.popover, "sidecar-popover")
        pop_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        _set_margins(pop_box, top=4, bottom=4, start=4, end=4)

        radio_role = getattr(getattr(Gtk, "ButtonRole", None), "RADIO", None)
        for opt_id, label in options:
            item = Gtk.ModelButton()
            if hasattr(item, "set_property"):
                item.set_property("text", label)
                if radio_role is not None:
                    item.set_property("role", radio_role)
                item.set_property("active", opt_id == self._active_id)
            else:
                item.set_label(label)
            item.connect("clicked", self._on_item_clicked, opt_id)
            self.items[opt_id] = item
            pop_box.pack_start(item, False, False, 0)

        pop_box.show_all()
        self.popover.add(pop_box)
        self.widget.set_popover(self.popover)

    def _on_item_clicked(self, _btn: Any, opt_id: str) -> None:
        changed = opt_id != self._active_id
        self.set_active_id(opt_id)
        if hasattr(self.popover, "popdown"):
            self.popover.popdown()
        if changed:
            for cb in list(self._callbacks):
                cb(self)

    def get_active_id(self) -> str:
        return self._active_id

    def set_active_id(self, value: str) -> None:
        target = value if value in self._labels else self.options[0][0]
        self._active_id = target
        self.lbl_value.set_text(self._labels[target])
        for opt_id, item in self.items.items():
            if hasattr(item, "set_property"):
                item.set_property("active", opt_id == target)

    def connect(self, signal_name: str, cb: Callable[[Any], None]) -> None:
        if signal_name == "changed":
            self._callbacks.append(cb)

    def set_sensitive(self, val: bool) -> None:
        self.widget.set_sensitive(val)


class _ResolutionPicker:
    """Linked Entry + Popover preset picker for WIDTHxHEIGHT display resolutions."""

    def __init__(self, Gtk: Any, presets: tuple[tuple[str, str], ...]) -> None:
        self.Gtk = Gtk
        self.presets = presets
        self.preset_buttons: dict[str, Any] = {}

        self.widget = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        _add_class(self.widget, "linked")

        self.entry = Gtk.Entry()
        if hasattr(self.entry, "set_width_chars"):
            self.entry.set_width_chars(12)
        self.entry.set_placeholder_text("1920x1080")
        self.widget.pack_start(self.entry, True, True, 0)

        self.menu_button = Gtk.MenuButton()
        _set_tooltip(self.menu_button, "Choose preset resolution")
        _set_accessible_name(self.menu_button, "Choose preset resolution")
        arrow = _build_symbolic_icon(Gtk, "pan-down-symbolic")
        if arrow is not None:
            self.menu_button.add(arrow)
        else:
            self.menu_button.set_label("Presets")
        self.widget.pack_start(self.menu_button, False, False, 0)

        self.popover = Gtk.Popover()
        _add_class(self.popover, "sidecar-popover")
        pop_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        _set_margins(pop_box, top=4, bottom=4, start=4, end=4)

        radio_role = getattr(getattr(Gtk, "ButtonRole", None), "RADIO", None)
        for res_val, label in presets:
            item = Gtk.ModelButton()
            if hasattr(item, "set_property"):
                item.set_property("text", label)
                if radio_role is not None:
                    item.set_property("role", radio_role)
            else:
                item.set_label(label)
            item.connect("clicked", self._on_preset_clicked, res_val)
            self.preset_buttons[res_val] = item
            pop_box.pack_start(item, False, False, 0)

        pop_box.show_all()
        self.popover.add(pop_box)
        self.popover.connect("show", lambda _w: self._sync_preset_checks())
        self.menu_button.set_popover(self.popover)

    def _sync_preset_checks(self) -> None:
        cur = self.get_text()
        for res_val, item in self.preset_buttons.items():
            if hasattr(item, "set_property"):
                item.set_property("active", res_val == cur)

    def _on_preset_clicked(self, _btn: Any, res_val: str) -> None:
        self.set_text(res_val)
        if hasattr(self.popover, "popdown"):
            self.popover.popdown()

    def get_text(self) -> str:
        return self.entry.get_text().strip()

    def set_text(self, value: str) -> None:
        self.entry.set_text(value)
        self._sync_preset_checks()


@dataclass
class _DiagRow:
    row: Any
    icon: Any
    lbl_title: Any
    lbl_detail: Any
    pill: Any
    lbl_badge: Any
    action_btn: Any | None = None


class SidecarWindow:
    def __init__(
        self,
        controller: SidecarController,
        on_config_saved: Callable[[], None] | None = None,
        standalone: bool = True,
        gtk_modules: tuple[Any, Any] | None = None,
    ):
        self.controller = controller
        self.on_config_saved = on_config_saved
        self.standalone = standalone
        self._lock = getattr(controller, "_lock", threading.RLock())
        self._busy = False
        self._panel_busy = False
        self._layout_busy = False
        self._saving = False
        self._refreshing = False
        self._doctor_running = False
        self._syncing_switches = False
        self._shown_once = False
        self._doctor_text = ""
        self._last_status: dict[str, Any] = {}
        self._last_doctor: dict[str, Any] | None = None
        self._pending_layout: tuple[int, int, str] | None = None
        self._alert_action_kind: str = ""
        self._discovered: list[DiscoveredClient] = []
        self._ellipsize_end = _pango_ellipsize_end() if gtk_modules is None else None

        if gtk_modules is not None:
            Gtk, GLib = gtk_modules
        else:
            Gtk, GLib = _load_gtk()
        self.Gtk = Gtk
        self.GLib = GLib
        configure_app_identity(GLib, Gtk)
        self._theme_proxy = sync_gtk_theme(Gtk, GLib)

        self.window = Gtk.Window(title="Linux Sidecar")
        self.window.set_default_size(700, 635)
        self.window.set_border_width(0)
        self._apply_window_icon()
        self._install_css()
        self.window.connect("delete-event", self._on_delete_event)

        self._build_ui()
        self._load_form_from_config()
        self.refresh_status()
        self.run_doctor_async()

    def _install_css(self) -> None:
        css_cls = getattr(self.Gtk, "CssProvider", None)
        style_ctx_cls = getattr(self.Gtk, "StyleContext", None)
        get_screen = getattr(self.window, "get_screen", None)
        if css_cls is None or style_ctx_cls is None or not callable(get_screen):
            return
        add_for_screen = getattr(style_ctx_cls, "add_provider_for_screen", None)
        if not callable(add_for_screen):
            return
        screen = get_screen()
        if screen is None:
            return
        try:
            fallback_priority = getattr(self.Gtk, "STYLE_PROVIDER_PRIORITY_FALLBACK", 1)
            app_priority = getattr(self.Gtk, "STYLE_PROVIDER_PRIORITY_APPLICATION", 600)
            p_fallback = css_cls()
            p_fallback.load_from_data(_FALLBACK_CSS)
            add_for_screen(screen, p_fallback, fallback_priority)

            p_app = css_cls()
            p_app.load_from_data(_APP_CSS)
            add_for_screen(screen, p_app, app_priority)
        except Exception:
            pass

    def _apply_window_icon(self) -> None:
        svg_path = icon_file_path(active=True)
        set_from_file = getattr(self.window, "set_icon_from_file", None)
        if svg_path.is_file() and set_from_file is not None:
            try:
                set_from_file(str(svg_path))
                return
            except Exception:
                pass
        self.window.set_icon_name(ICON_NAME_ACTIVE)

    def _build_header_icon(self) -> Any:
        image_cls = getattr(self.Gtk, "Image", None)
        if image_cls is None:
            return None
        svg_path = icon_file_path(active=True)
        if svg_path.is_file():
            try:
                import gi

                gi.require_version("GdkPixbuf", "2.0")
                from gi.repository import GdkPixbuf

                pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(svg_path), 22, 22, True)
                return image_cls.new_from_pixbuf(pixbuf)
            except Exception:
                pass
        return _build_symbolic_icon(self.Gtk, ICON_NAME_ACTIVE, size_name="LARGE_TOOLBAR")

    def _make_label(
        self,
        text: str = "",
        *,
        css_classes: tuple[str, ...] = (),
        ellipsize: bool = False,
        wrap: bool = False,
        halign: Any = None,
        xalign: float | None = 0.0,
    ) -> Any:
        lbl = self.Gtk.Label(label=text)
        lbl.set_selectable(False)
        _set_align(lbl, halign=halign if halign is not None else self.Gtk.Align.START, xalign=xalign)
        if ellipsize and self._ellipsize_end is not None and hasattr(lbl, "set_ellipsize"):
            lbl.set_ellipsize(self._ellipsize_end)
        if wrap:
            lbl.set_line_wrap(True)
        if css_classes:
            _add_class(lbl, *css_classes)
        return lbl

    def _make_pill(self, text: str, state: str = "muted") -> tuple[Any, Any, Any]:
        Gtk = self.Gtk
        center = getattr(Gtk.Align, "CENTER", Gtk.Align.START)
        pill = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=5)
        _set_align(pill, valign=center)
        _add_class(pill, "sidecar-pill")

        dot = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        _set_align(dot, halign=center, valign=center)
        _add_class(dot, "sidecar-dot")
        if hasattr(dot, "set_no_show_all"):
            dot.set_no_show_all(True)
        pill.pack_start(dot, False, False, 0)
        pill._sidecar_dot = dot

        lbl = self._make_label(text, halign=center, xalign=None)
        _set_align(lbl, valign=center)
        pill.pack_start(lbl, False, False, 0)

        self._set_pill_state(pill, lbl, text, state)
        return pill, dot, lbl

    @staticmethod
    def _set_pill_state(
        pill: Any,
        label: Any,
        text: str,
        state: str,
        tooltip: str | None = None,
    ) -> None:
        _remove_class(pill, *_PILL_STATE_CLASSES)
        if state in ("ok", "active", "warn", "error"):
            _add_class(pill, f"state-{state}")
        dot = getattr(pill, "_sidecar_dot", None)
        if dot is not None and hasattr(dot, "set_visible"):
            dot.set_visible(state in ("active", "warn", "error"))
        label.set_text(text)
        if tooltip is not None:
            _set_tooltip(pill, tooltip)

    def _make_listbox(self, *, single_click: bool = False) -> Any:
        Gtk = self.Gtk
        lb = Gtk.ListBox()
        sel_none = getattr(Gtk.SelectionMode, "NONE", Gtk.SelectionMode.SINGLE)
        lb.set_selection_mode(sel_none)
        if hasattr(lb, "set_activate_on_single_click"):
            lb.set_activate_on_single_click(single_click)
        _add_class(lb, "sidecar-list")
        return lb

    def _make_list_row(
        self,
        title: str,
        subtitle: str | None = None,
        *,
        icon_name: str | None = None,
        icon_fallback: str = "",
        control: Any = None,
        activatable: bool = False,
        pill: Any = None,
        compact: bool = False,
    ) -> tuple[Any, Any, Any | None, Any | None]:
        Gtk = self.Gtk
        center = getattr(Gtk.Align, "CENTER", Gtk.Align.START)
        row = Gtk.ListBoxRow()
        if hasattr(row, "set_activatable"):
            row.set_activatable(activatable)
        if hasattr(row, "set_selectable"):
            row.set_selectable(False)

        hbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        v_pad = 6 if compact else 10
        _set_margins(hbox, top=v_pad, bottom=v_pad, start=14, end=14)

        icon_w = None
        if icon_name:
            icon_w = _build_symbolic_icon(Gtk, icon_name, fallback=icon_fallback, size_name="LARGE_TOOLBAR")
            if icon_w is not None:
                _set_align(icon_w, valign=center)
                hbox.pack_start(icon_w, False, False, 0)

        text_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        _set_align(text_col, valign=center)
        text_col.set_hexpand(True)

        title_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        lbl_title = self._make_label(title, css_classes=("sidecar-row-title",))
        title_row.pack_start(lbl_title, False, False, 0)
        if pill is not None:
            title_row.pack_start(pill, False, False, 0)
        text_col.pack_start(title_row, False, False, 0)

        lbl_sub = None
        if subtitle is not None:
            lbl_sub = self._make_label(
                subtitle,
                css_classes=("sidecar-row-subtitle",),
                ellipsize=True,
            )
            lbl_sub.set_hexpand(True)
            text_col.pack_start(lbl_sub, False, False, 0)

        hbox.pack_start(text_col, True, True, 0)

        if control is not None:
            _set_align(control, valign=center)
            hbox.pack_end(control, False, False, 0)

        row.add(hbox)
        return row, lbl_title, lbl_sub, icon_w

    def _wrap_scroll_page(self, child: Any) -> Any:
        Gtk = self.Gtk
        scrolled = Gtk.ScrolledWindow()
        never = getattr(Gtk.PolicyType, "NEVER", Gtk.PolicyType.AUTOMATIC)
        scrolled.set_policy(never, Gtk.PolicyType.AUTOMATIC)
        shadow_type = getattr(Gtk, "ShadowType", None)
        if shadow_type is not None and hasattr(scrolled, "set_shadow_type"):
            scrolled.set_shadow_type(shadow_type.NONE)
        if hasattr(scrolled, "set_vexpand"):
            scrolled.set_vexpand(True)
        scrolled.set_hexpand(True)
        scrolled.add(child)
        return scrolled

    def _build_ui(self) -> None:
        Gtk = self.Gtk
        center = getattr(Gtk.Align, "CENTER", Gtk.Align.START)
        vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.window.add(vbox)

        # Header strip
        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        _add_class(header, "sidecar-header")
        vbox.pack_start(header, False, False, 0)

        brand_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        _set_align(brand_box, valign=center)
        header_icon = self._build_header_icon()
        if header_icon is not None:
            brand_box.pack_start(header_icon, False, False, 0)

        self.lbl_title = self._make_label("Linux Sidecar", css_classes=("sidecar-title",))
        _set_align(self.lbl_title, valign=center)
        _set_tooltip(self.lbl_title, f"Linux Sidecar v{__version__}")
        brand_box.pack_start(self.lbl_title, False, False, 0)
        header.pack_start(brand_box, False, False, 0)

        self.stack = Gtk.Stack()
        transition = getattr(getattr(Gtk, "StackTransitionType", None), "CROSSFADE", None)
        if transition is not None and hasattr(self.stack, "set_transition_type"):
            self.stack.set_transition_type(transition)
        if hasattr(self.stack, "set_transition_duration"):
            self.stack.set_transition_duration(150)
        if hasattr(self.stack, "set_vhomogeneous"):
            self.stack.set_vhomogeneous(False)
        if hasattr(self.stack, "set_vexpand"):
            self.stack.set_vexpand(True)
        self.stack.set_hexpand(True)

        self.stack_switcher = Gtk.StackSwitcher()
        _add_class(self.stack_switcher, "sidecar-nav")
        if hasattr(self.stack_switcher, "set_stack"):
            self.stack_switcher.set_stack(self.stack)
        _set_align(self.stack_switcher, valign=center)
        if hasattr(header, "set_center_widget"):
            header.set_center_widget(self.stack_switcher)
        else:
            header.pack_start(self.stack_switcher, True, False, 0)

        self.btn_refresh = Gtk.Button()
        refresh_icon = _build_symbolic_icon(Gtk, "view-refresh-symbolic")
        if refresh_icon is not None and hasattr(self.btn_refresh, "set_image"):
            self.btn_refresh.set_image(refresh_icon)
        else:
            self.btn_refresh.set_label("Refresh")
        _set_tooltip(self.btn_refresh, "Refresh status")
        _set_accessible_name(self.btn_refresh, "Refresh status")
        self.btn_refresh.connect("clicked", lambda _w: self.refresh_status())
        header.pack_end(self.btn_refresh, False, False, 0)

        self._page_overview = self._build_overview_tab()
        self._page_display = self._build_display_tab()
        self._page_client = self._build_client_tab()
        self._page_diagnostics = self._build_diagnostics_tab()

        self.stack.add_titled(self._page_overview, "overview", "Overview")
        self.stack.add_titled(self._page_display, "display", "Display")
        self.stack.add_titled(self._page_client, "client", "Client")
        self.stack.add_titled(self._page_diagnostics, "diagnostics", "Diagnostics")
        self.stack.connect("notify::visible-child-name", self._on_stack_page_changed)
        vbox.pack_start(self.stack, True, True, 0)

        # Compact Footer
        footer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        _add_class(footer, "sidecar-footer")
        vbox.pack_start(footer, False, False, 0)

        self.lbl_feedback = self._make_label("", css_classes=("dim-label",), ellipsize=True)
        self.lbl_feedback.set_hexpand(True)
        footer.pack_start(self.lbl_feedback, True, True, 0)

        self.btn_save = Gtk.Button(label="Save & Apply")
        _add_class(self.btn_save, "suggested-action")
        if hasattr(self.btn_save, "set_no_show_all"):
            self.btn_save.set_no_show_all(True)
        if hasattr(self.btn_save, "set_visible"):
            self.btn_save.set_visible(False)
        self.btn_save.connect("clicked", self._on_save_clicked)
        footer.pack_end(self.btn_save, False, False, 0)

    def _build_overview_tab(self) -> Any:
        Gtk = self.Gtk
        center = getattr(Gtk.Align, "CENTER", Gtk.Align.START)
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        _set_margins(page, top=14, bottom=14, start=16, end=16)

        # Conditional alert bar
        self.info_alert = Gtk.InfoBar()
        _add_class(self.info_alert, "sidecar-infobar")
        if hasattr(self.info_alert, "set_no_show_all"):
            self.info_alert.set_no_show_all(True)
        if hasattr(self.info_alert, "set_visible"):
            self.info_alert.set_visible(False)
        if hasattr(self.info_alert, "set_revealed"):
            self.info_alert.set_revealed(False)
        self.lbl_alert_msg = self._make_label("", wrap=True)
        self.lbl_alert_msg.set_hexpand(True)
        content_area = self.info_alert.get_content_area()
        content_area.pack_start(self.lbl_alert_msg, True, True, 0)
        self.btn_alert_action = Gtk.Button(label="Diagnostics")
        self.btn_alert_action.connect("clicked", self._on_alert_action_clicked)
        action_area = self.info_alert.get_action_area()
        action_area.pack_start(self.btn_alert_action, False, False, 0)
        page.pack_start(self.info_alert, False, False, 0)

        # Live Display Topology Canvas (interactive drag-to-arrange)
        canvas_frame = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        _add_class(canvas_frame, "sidecar-canvas-frame")
        self.topology_canvas = _TopologyCanvas(Gtk, on_offset_changed=self._on_topology_dragged)
        canvas_frame.pack_start(self.topology_canvas.widget, True, True, 0)

        canvas_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        _add_class(canvas_bar, "sidecar-canvas-bar")
        self.lbl_layout_hint = self._make_label(
            "Drag Virtual-1 to arrange display layout",
            css_classes=("sidecar-row-subtitle",),
            ellipsize=True,
        )
        _set_align(self.lbl_layout_hint, valign=center)
        self.lbl_layout_hint.set_hexpand(True)
        canvas_bar.pack_start(self.lbl_layout_hint, True, True, 0)

        self.spn_layout_busy = Gtk.Spinner()
        if hasattr(self.spn_layout_busy, "set_no_show_all"):
            self.spn_layout_busy.set_no_show_all(True)
        if hasattr(self.spn_layout_busy, "set_visible"):
            self.spn_layout_busy.set_visible(False)
        canvas_bar.pack_start(self.spn_layout_busy, False, False, 0)

        self.btn_layout_reset = Gtk.Button(label="Reset")
        self.btn_layout_reset.set_sensitive(False)
        self.btn_layout_reset.connect("clicked", self._on_reset_layout_clicked)
        canvas_bar.pack_start(self.btn_layout_reset, False, False, 0)

        self.btn_layout_apply = Gtk.Button(label="Apply Layout")
        self.btn_layout_apply.set_sensitive(False)
        self.btn_layout_apply.connect("clicked", self._on_apply_layout_clicked)
        canvas_bar.pack_start(self.btn_layout_apply, False, False, 0)

        canvas_frame.pack_start(canvas_bar, False, False, 0)
        page.pack_start(canvas_frame, False, False, 0)

        # Controls ListBox
        lbl_ctrl = self._make_label("Controls", css_classes=("sidecar-group-label",))
        page.pack_start(lbl_ctrl, False, False, 0)

        lst_controls = self._make_listbox()

        # Row 1: Extended Display
        self.stream_pill, _sd, self.lbl_stream_badge = self._make_pill("Inactive", "muted")
        stream_ctrl_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.spn_stream_busy = Gtk.Spinner()
        if hasattr(self.spn_stream_busy, "set_no_show_all"):
            self.spn_stream_busy.set_no_show_all(True)
        if hasattr(self.spn_stream_busy, "set_visible"):
            self.spn_stream_busy.set_visible(False)
        self.sw_stream = Gtk.Switch()
        _add_class(self.sw_stream, "sidecar-switch")
        _set_align(self.sw_stream, valign=center)
        _set_accessible_name(self.sw_stream, "Toggle extended display")
        self.sw_stream.connect("state-set", self._on_stream_switch_state_set)
        stream_ctrl_box.pack_start(self.spn_stream_busy, False, False, 0)
        stream_ctrl_box.pack_start(self.sw_stream, False, False, 0)

        row_stream, _, self.lbl_banner, _ = self._make_list_row(
            "Extended Display",
            "Checking status…",
            icon_name="video-display-symbolic",
            pill=self.stream_pill,
            control=stream_ctrl_box,
        )
        lst_controls.add(row_stream)

        # Row 2: Client Display Power (DRM)
        self.panel_pill, _pd, self.lbl_panel_badge = self._make_pill("Not Remote", "muted")
        panel_ctrl_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.spn_panel_busy = Gtk.Spinner()
        if hasattr(self.spn_panel_busy, "set_no_show_all"):
            self.spn_panel_busy.set_no_show_all(True)
        if hasattr(self.spn_panel_busy, "set_visible"):
            self.spn_panel_busy.set_visible(False)
        self.btn_panel_wake = Gtk.Button()
        wake_icon = _build_symbolic_icon(Gtk, "display-brightness-symbolic")
        if wake_icon is not None and hasattr(self.btn_panel_wake, "set_image"):
            self.btn_panel_wake.set_image(wake_icon)
        else:
            self.btn_panel_wake.set_label("Wake")
        _set_tooltip(self.btn_panel_wake, "Force wake client panel")
        _set_accessible_name(self.btn_panel_wake, "Force wake client display panel")
        self.btn_panel_wake.connect("clicked", lambda _w: self._on_panel_action_clicked("on"))

        self.sw_panel = Gtk.Switch()
        _add_class(self.sw_panel, "sidecar-switch")
        _set_align(self.sw_panel, valign=center)
        _set_accessible_name(self.sw_panel, "Toggle client display power")
        self.sw_panel.connect("state-set", self._on_panel_switch_state_set)

        panel_ctrl_box.pack_start(self.spn_panel_busy, False, False, 0)
        panel_ctrl_box.pack_start(self.btn_panel_wake, False, False, 0)
        panel_ctrl_box.pack_start(self.sw_panel, False, False, 0)

        row_panel, _, self.lbl_panel_subtitle, _ = self._make_list_row(
            "Client Display Power",
            "Checking client panel…",
            icon_name="preferences-desktop-display-symbolic",
            pill=self.panel_pill,
            control=panel_ctrl_box,
        )
        lst_controls.add(row_panel)
        page.pack_start(lst_controls, False, False, 0)

        # System Health link row -> Diagnostics tab
        lst_health = self._make_listbox(single_click=True)
        self.diag_summary_pill, _hd, self.lbl_diag_summary_badge = self._make_pill("Checking…", "muted")
        chevron = _build_symbolic_icon(Gtk, "go-next-symbolic")
        row_health, _, self.lbl_diag_summary, self.img_diag_summary = self._make_list_row(
            "System Health",
            "Running diagnostics…",
            icon_name="emblem-ok-symbolic",
            icon_fallback="object-select-symbolic",
            pill=self.diag_summary_pill,
            control=chevron,
            activatable=True,
        )
        self.row_health_summary = row_health
        lst_health.add(row_health)
        lst_health.connect("row-activated", lambda _lb, _r: self._open_tab("diagnostics"))
        page.pack_start(lst_health, False, False, 0)

        self.sw_panel.set_sensitive(False)
        self.btn_panel_wake.set_sensitive(False)
        return page

    def _build_display_tab(self) -> Any:
        Gtk = self.Gtk
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        _set_margins(outer, top=10, bottom=12, start=16, end=16)

        lbl_virt = self._make_label("Virtual Display", css_classes=("sidecar-group-label",))
        outer.pack_start(lbl_virt, False, False, 0)
        lst_disp = self._make_listbox()

        self.backend_picker = _PopoverPicker(Gtk, BACKEND_OPTIONS)
        row_be, _, _, _ = self._make_list_row(
            "Display Backend",
            "Compositor virtual output driver",
            control=self.backend_picker.widget,
            compact=True,
        )
        lst_disp.add(row_be)

        self.position_picker = _SegmentedPicker(Gtk, POSITION_OPTIONS)
        self.position_picker.connect("changed", lambda _p: self._preview_topology_from_form())
        row_pos, _, _, _ = self._make_list_row(
            "Position",
            "Placement relative to physical displays",
            control=self.position_picker.widget,
            compact=True,
        )
        lst_disp.add(row_pos)

        self.resolution_picker = _ResolutionPicker(Gtk, RESOLUTION_PRESETS)
        row_res, _, _, _ = self._make_list_row(
            "Resolution",
            "Logical output size (WIDTHxHEIGHT)",
            control=self.resolution_picker.widget,
            compact=True,
        )
        lst_disp.add(row_res)

        self.spn_refresh = Gtk.SpinButton.new_with_range(1, 480, 1)
        row_hz, _, _, _ = self._make_list_row(
            "Refresh Rate",
            "Target refresh rate in Hz",
            control=self.spn_refresh,
            compact=True,
        )
        lst_disp.add(row_hz)

        self.spn_scale = Gtk.SpinButton.new_with_range(0.5, 4.0, 0.25)
        self.spn_scale.set_digits(2)
        row_scale, _, _, _ = self._make_list_row(
            "Display Scale",
            "HiDPI fractional scale factor",
            control=self.spn_scale,
            compact=True,
        )
        lst_disp.add(row_scale)
        outer.pack_start(lst_disp, False, False, 0)

        lbl_sun = self._make_label("Sunshine", css_classes=("sidecar-group-label",))
        outer.pack_start(lbl_sun, False, False, 0)
        lst_sun = self._make_listbox()

        self.ent_sunshine = Gtk.Entry()
        if hasattr(self.ent_sunshine, "set_width_chars"):
            self.ent_sunshine.set_width_chars(24)
        self.ent_sunshine.set_placeholder_text("auto, none, or systemd unit")
        row_unit, _, _, _ = self._make_list_row(
            "Service Unit",
            "Host Sunshine user service",
            control=self.ent_sunshine,
            compact=True,
        )
        lst_sun.add(row_unit)

        self.btn_configure_sunshine = Gtk.Button(label="Configure")
        self.btn_configure_sunshine.connect("clicked", self._on_configure_sunshine)
        row_cfg, _, _, _ = self._make_list_row(
            "Sunshine Integration",
            "Write capture, virtual monitor hooks, and input policy",
            control=self.btn_configure_sunshine,
            compact=True,
        )
        lst_sun.add(row_cfg)
        outer.pack_start(lst_sun, False, False, 0)

        return self._wrap_scroll_page(outer)

    def _build_client_tab(self) -> Any:
        Gtk = self.Gtk
        center = getattr(Gtk.Align, "CENTER", Gtk.Align.START)
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        _set_margins(outer, top=10, bottom=12, start=16, end=16)

        conn_hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        lbl_conn = self._make_label("Connection", css_classes=("sidecar-group-label",))
        _set_align(lbl_conn, valign=center)
        conn_hdr.pack_start(lbl_conn, False, False, 0)

        self.spn_scan = Gtk.Spinner()
        if hasattr(self.spn_scan, "set_no_show_all"):
            self.spn_scan.set_no_show_all(True)
        if hasattr(self.spn_scan, "set_visible"):
            self.spn_scan.set_visible(False)
        self.lbl_scan_status = self._make_label(
            "",
            css_classes=("sidecar-row-subtitle",),
            ellipsize=True,
            halign=Gtk.Align.END,
            xalign=1.0,
        )
        _set_align(self.lbl_scan_status, valign=center)
        self.lbl_scan_status.set_hexpand(True)

        self.btn_scan = Gtk.Button(label="Scan LAN")
        scan_icon = _build_symbolic_icon(Gtk, "system-search-symbolic")
        if scan_icon is not None and hasattr(self.btn_scan, "set_image"):
            self.btn_scan.set_image(scan_icon)
            if hasattr(self.btn_scan, "set_always_show_image"):
                self.btn_scan.set_always_show_image(True)
        self.btn_scan.connect("clicked", self._on_scan_clicked)
        conn_hdr.pack_start(self.lbl_scan_status, True, True, 0)
        conn_hdr.pack_start(self.spn_scan, False, False, 0)
        conn_hdr.pack_end(self.btn_scan, False, False, 0)
        outer.pack_start(conn_hdr, False, False, 0)

        # Collapsible LAN Scan Results (hidden until scan returns clients)
        self.lst_clients = self._make_listbox(single_click=True)
        self.lst_clients.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.lst_clients.connect("row-activated", self._on_client_row_selected)
        sc = Gtk.ScrolledWindow()
        sc.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        sc.set_min_content_height(56)
        shadow_type = getattr(Gtk, "ShadowType", None)
        if shadow_type is not None and hasattr(sc, "set_shadow_type"):
            sc.set_shadow_type(shadow_type.NONE)
        if hasattr(sc, "set_no_show_all"):
            sc.set_no_show_all(True)
        if hasattr(sc, "set_visible"):
            sc.set_visible(False)
        sc.add(self.lst_clients)
        self.scan_scrolled = sc
        outer.pack_start(sc, False, False, 0)

        lst_conn = self._make_listbox()

        self.client_mode_picker = _SegmentedPicker(Gtk, CLIENT_MODE_OPTIONS)
        self.client_mode_picker.connect("changed", lambda _p: self._update_mode_sensitivity())
        row_mode, _, _, _ = self._make_list_row(
            "Client Mode",
            "How the second display connects",
            control=self.client_mode_picker.widget,
            compact=True,
        )
        lst_conn.add(row_mode)

        self.ent_client_name = Gtk.Entry()
        if hasattr(self.ent_client_name, "set_width_chars"):
            self.ent_client_name.set_width_chars(22)
        self.ent_client_name.set_placeholder_text("Remote Display")
        row_name, _, _, _ = self._make_list_row(
            "Display Name",
            "Label shown in Overview and tray",
            control=self.ent_client_name,
            compact=True,
        )
        lst_conn.add(row_name)

        self.sw_disable_input = Gtk.Switch()
        _add_class(self.sw_disable_input, "sidecar-switch")
        _set_accessible_name(self.sw_disable_input, "Block client input")
        row_input, _, _, _ = self._make_list_row(
            "Display-Only Mode",
            "Block client keyboard, mouse, and controller input",
            control=self.sw_disable_input,
            compact=True,
        )
        lst_conn.add(row_input)
        outer.pack_start(lst_conn, False, False, 0)

        # Mode-specific Stack
        self.client_mode_stack = Gtk.Stack()
        if hasattr(self.client_mode_stack, "set_vhomogeneous"):
            self.client_mode_stack.set_vhomogeneous(False)

        lst_manual = self._make_listbox()
        row_manual, _, _, _ = self._make_list_row(
            "Manual Moonlight Mode",
            "Turn on Extended Display in Overview, then connect from Moonlight on any device.",
            icon_name="dialog-information-symbolic",
            compact=True,
        )
        lst_manual.add(row_manual)
        if hasattr(lst_manual, "show_all"):
            lst_manual.show_all()
        self.client_mode_stack.add_named(lst_manual, "manual")

        # SSH Kiosk group
        ssh_group = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        ssh_group.pack_start(
            self._make_label("SSH & Kiosk Service", css_classes=("sidecar-group-label",)),
            False,
            False,
            0,
        )
        self.ssh_list = self._make_listbox()

        host_port_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.ent_client_host = Gtk.Entry()
        if hasattr(self.ent_client_host, "set_width_chars"):
            self.ent_client_host.set_width_chars(18)
        self.ent_client_host.set_placeholder_text("IP or hostname")
        self.spn_client_port = Gtk.SpinButton.new_with_range(1, 65535, 1)
        host_port_box.pack_start(self.ent_client_host, True, True, 0)
        host_port_box.pack_start(self.spn_client_port, False, False, 0)
        row_host, _, _, _ = self._make_list_row(
            "Host & SSH Port",
            "Client network address and SSH port",
            control=host_port_box,
            compact=True,
        )
        self.ssh_list.add(row_host)

        self.ent_client_user = Gtk.Entry()
        if hasattr(self.ent_client_user, "set_width_chars"):
            self.ent_client_user.set_width_chars(20)
        self.ent_client_user.set_placeholder_text("Remote username")
        row_user, _, _, _ = self._make_list_row(
            "SSH User",
            "Remote account on client",
            control=self.ent_client_user,
            compact=True,
        )
        self.ssh_list.add(row_user)

        self.ent_client_service = Gtk.Entry()
        if hasattr(self.ent_client_service, "set_width_chars"):
            self.ent_client_service.set_width_chars(20)
        self.ent_client_service.set_placeholder_text("moonlight.service")
        row_svc, _, _, _ = self._make_list_row(
            "Systemd Unit",
            "Moonlight kiosk unit name",
            control=self.ent_client_service,
            compact=True,
        )
        self.ssh_list.add(row_svc)

        self.spn_poll = Gtk.SpinButton.new_with_range(0, 3600, 5)
        row_poll, _, _, _ = self._make_list_row(
            "Status Poll (s)",
            "Tray refresh interval (0 disables polling)",
            control=self.spn_poll,
            compact=True,
        )
        self.ssh_list.add(row_poll)

        self.sw_panel_off_on_stop = Gtk.Switch()
        _add_class(self.sw_panel_off_on_stop, "sidecar-switch")
        _set_accessible_name(self.sw_panel_off_on_stop, "Power off client DRM panel on stop")
        row_panel_stop, _, _, _ = self._make_list_row(
            "Power Off Panel on Stop",
            "Disable client DRM and backlight when extended display turns off",
            control=self.sw_panel_off_on_stop,
            compact=True,
        )
        self.ssh_list.add(row_panel_stop)

        self.sw_sudo = Gtk.Switch()
        _add_class(self.sw_sudo, "sidecar-switch")
        _set_accessible_name(self.sw_sudo, "Use passwordless sudo")
        row_sudo, _, _, _ = self._make_list_row(
            "Passwordless Sudo",
            "Use sudo -n for service and DRM panel control",
            control=self.sw_sudo,
            compact=True,
        )
        self.ssh_list.add(row_sudo)
        ssh_group.pack_start(self.ssh_list, False, False, 0)
        if hasattr(ssh_group, "show_all"):
            ssh_group.show_all()
        self.client_mode_stack.add_named(ssh_group, "ssh-systemd")

        # Custom Command group
        cmd_group = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        cmd_group.pack_start(
            self._make_label("Custom Commands", css_classes=("sidecar-group-label",)),
            False,
            False,
            0,
        )
        self.cmd_list = self._make_listbox()
        self.ent_cmd_start = Gtk.Entry()
        self.ent_cmd_stop = Gtk.Entry()
        self.ent_cmd_status = Gtk.Entry()
        for ent, title, placeholder in (
            (self.ent_cmd_start, "Start Command", "Command to start client"),
            (self.ent_cmd_stop, "Stop Command", "Command to stop client"),
            (self.ent_cmd_status, "Status Command", "Exit 0 when client is active"),
        ):
            if hasattr(ent, "set_width_chars"):
                ent.set_width_chars(28)
            ent.set_placeholder_text(placeholder)
            _add_class(ent, "sidecar-mono")
            row_c, _, _, _ = self._make_list_row(title, None, control=ent, compact=True)
            self.cmd_list.add(row_c)
        cmd_group.pack_start(self.cmd_list, False, False, 0)
        if hasattr(cmd_group, "show_all"):
            cmd_group.show_all()
        self.client_mode_stack.add_named(cmd_group, "command")
        self.client_mode_stack.connect("map", lambda _w: self._update_mode_sensitivity())

        outer.pack_start(self.client_mode_stack, False, False, 0)
        return self._wrap_scroll_page(outer)

    def _build_diagnostics_tab(self) -> Any:
        Gtk = self.Gtk
        center = getattr(Gtk.Align, "CENTER", Gtk.Align.START)
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        _set_margins(outer, top=12, bottom=14, start=16, end=16)

        hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        hdr_left = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        _set_align(hdr_left, valign=center)
        hdr_left.pack_start(
            self._make_label("System Diagnostics", css_classes=("sidecar-group-label",)),
            False,
            False,
            0,
        )
        self.diag_page_pill, _dpd, self.lbl_diag_page_badge = self._make_pill("Checking…", "muted")
        hdr_left.pack_start(self.diag_page_pill, False, False, 0)
        hdr.pack_start(hdr_left, True, True, 0)

        self.btn_copy_doctor = Gtk.Button(label="Copy Report")
        copy_icon = _build_symbolic_icon(Gtk, "edit-copy-symbolic")
        if copy_icon is not None and hasattr(self.btn_copy_doctor, "set_image"):
            self.btn_copy_doctor.set_image(copy_icon)
            if hasattr(self.btn_copy_doctor, "set_always_show_image"):
                self.btn_copy_doctor.set_always_show_image(True)
        self.btn_copy_doctor.connect("clicked", self._on_copy_doctor_clicked)

        self.btn_doctor = Gtk.Button(label="Recheck")
        recheck_icon = _build_symbolic_icon(Gtk, "view-refresh-symbolic")
        if recheck_icon is not None and hasattr(self.btn_doctor, "set_image"):
            self.btn_doctor.set_image(recheck_icon)
            if hasattr(self.btn_doctor, "set_always_show_image"):
                self.btn_doctor.set_always_show_image(True)
        self.btn_doctor.connect("clicked", lambda _w: self.run_doctor_async())

        hdr.pack_end(self.btn_copy_doctor, False, False, 0)
        hdr.pack_end(self.btn_doctor, False, False, 0)
        outer.pack_start(hdr, False, False, 0)

        lst_checks = self._make_listbox()
        self.diag_rows: dict[str, _DiagRow] = {}
        check_specs: tuple[tuple[str, str, str | None, Callable[[Any], None] | None], ...] = (
            ("backend", "Display Backend", None, None),
            ("sunshine_service", "Sunshine Service", None, None),
            ("sunshine_config", "Sunshine Config", "Fix Config", self._on_configure_sunshine),
            ("input_policy", "Client Input Policy", "Sync Policy", self._on_sync_input_policy_clicked),
            ("paired_clients", "Paired Clients", None, None),
            ("client_target", "Client Connection", "Open Client", lambda _w: self._open_tab("client")),
            ("client_sudo", "Client Sudoers", None, None),
            ("mdns", "Avahi / mDNS", None, None),
            ("config_file", "Configuration File", None, None),
        )
        for key, title, action_label, action_cb in check_specs:
            right_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            action_btn = None
            if action_label and action_cb is not None:
                action_btn = Gtk.Button(label=action_label)
                if hasattr(action_btn, "set_no_show_all"):
                    action_btn.set_no_show_all(True)
                if hasattr(action_btn, "set_visible"):
                    action_btn.set_visible(False)
                action_btn.connect("clicked", action_cb)
                right_box.pack_start(action_btn, False, False, 0)
            pill, _dot, lbl_badge = self._make_pill("Checking…", "muted")
            right_box.pack_start(pill, False, False, 0)

            row, lbl_title, lbl_detail, icon_w = self._make_list_row(
                title,
                "Checking…",
                icon_name="dialog-information-symbolic",
                control=right_box,
                compact=True,
            )
            lst_checks.add(row)
            self.diag_rows[key] = _DiagRow(
                row=row,
                icon=icon_w,
                lbl_title=lbl_title,
                lbl_detail=lbl_detail,
                pill=pill,
                lbl_badge=lbl_badge,
                action_btn=action_btn,
            )
        outer.pack_start(lst_checks, False, False, 0)

        outer.pack_start(
            self._make_label("Host Environment", css_classes=("sidecar-group-label",)),
            False,
            False,
            0,
        )
        lst_env = self._make_listbox()
        self.env_labels: dict[str, Any] = {}
        for key, title in (
            ("host_ips", "Host & IPs"),
            ("session", "Session & Desktop"),
            ("runtime", "Runtime & Tray"),
        ):
            val_lbl = self._make_label(
                "…",
                css_classes=("sidecar-row-subtitle",),
                ellipsize=True,
                halign=Gtk.Align.END,
                xalign=1.0,
            )
            row_e, _, _, _ = self._make_list_row(title, None, control=val_lbl, compact=True)
            lst_env.add(row_e)
            self.env_labels[key] = val_lbl
        outer.pack_start(lst_env, False, False, 0)

        return self._wrap_scroll_page(outer)

    def _open_tab(self, name: str) -> None:
        if hasattr(self.stack, "set_visible_child_name"):
            self.stack.set_visible_child_name(name)

    def _on_stack_page_changed(self, _stack: Any, _pspec: Any = None) -> None:
        self._sync_footer_visibility()

    def _sync_footer_visibility(self) -> None:
        page = (
            self.stack.get_visible_child_name()
            if hasattr(self.stack, "get_visible_child_name")
            else "overview"
        )
        show_save = page in ("display", "client")
        if hasattr(self.btn_save, "set_visible"):
            self.btn_save.set_visible(show_save)

    def _set_feedback(self, message: str, is_error: bool = False) -> None:
        if is_error:
            _remove_class(self.lbl_feedback, "dim-label")
            _add_class(self.lbl_feedback, "sidecar-feedback-error")
        else:
            _remove_class(self.lbl_feedback, "sidecar-feedback-error")
            _add_class(self.lbl_feedback, "dim-label")
        self.lbl_feedback.set_text(message)
        _set_tooltip(self.lbl_feedback, message)

    @staticmethod
    def _set_switch_state(switch: Any, active: bool) -> None:
        switch.set_active(active)
        if hasattr(switch, "set_state"):
            switch.set_state(active)

    def _preview_topology_from_form(self) -> None:
        if not self._last_status:
            return
        preview = dict(self._last_status)
        preview["position"] = self.position_picker.get_active_id()
        preview["virtual_x"] = None
        preview["virtual_y"] = None
        res = self.resolution_picker.get_text()
        if parse_resolution(res) is not None:
            preview["resolution"] = res
        self._pending_layout = None
        self.topology_canvas.set_pending_offset(None)
        self.topology_canvas.update(preview)
        self._sync_layout_toolbar()

    def _on_topology_dragged(self, vx: int, vy: int, inferred_pos: str) -> None:
        self._pending_layout = (vx, vy, inferred_pos)
        self._sync_layout_toolbar()

    def _sync_layout_toolbar(self) -> None:
        has_custom = (
            self._last_status.get("virtual_x") is not None
            and self._last_status.get("virtual_y") is not None
        )
        if self._layout_busy:
            self.btn_layout_apply.set_sensitive(False)
            self.btn_layout_reset.set_sensitive(False)
            return
        if self._pending_layout is not None:
            vx, vy, pos = self._pending_layout
            self.lbl_layout_hint.set_text(
                f"Unsaved layout: {pos.capitalize()} ({vx}, {vy})"
            )
            self.btn_layout_apply.set_sensitive(True)
            self.btn_layout_reset.set_sensitive(True)
        elif has_custom:
            vx = self._last_status.get("virtual_x")
            vy = self._last_status.get("virtual_y")
            pos = str(self._last_status.get("position", "right")).capitalize()
            self.lbl_layout_hint.set_text(
                f"Custom layout: {pos} ({vx}, {vy}) · Drag Virtual-1 to adjust"
            )
            self.btn_layout_apply.set_sensitive(False)
            self.btn_layout_reset.set_sensitive(True)
        else:
            pos = str(self._last_status.get("position", "right")).capitalize()
            self.lbl_layout_hint.set_text(
                f"Layout: {pos} · Drag Virtual-1 to arrange"
            )
            self.btn_layout_apply.set_sensitive(False)
            self.btn_layout_reset.set_sensitive(False)

    def _on_apply_layout_clicked(self, _widget: Any) -> None:
        if self._layout_busy or self._pending_layout is None:
            return
        vx, vy, pos = self._pending_layout
        self._commit_layout_async(pos, vx, vy)

    def _on_reset_layout_clicked(self, _widget: Any) -> None:
        if self._layout_busy:
            return
        had_saved_custom = (
            self._last_status.get("virtual_x") is not None
            and self._last_status.get("virtual_y") is not None
        )
        self._pending_layout = None
        self.topology_canvas.set_pending_offset(None)
        if had_saved_custom:
            pos = self.position_picker.get_active_id() or str(
                self._last_status.get("position", "right")
            )
            self._commit_layout_async(pos, None, None)
        else:
            self._sync_layout_toolbar()
            self._set_feedback("Reverted unsaved layout drag.", is_error=False)

    def _commit_layout_async(
        self,
        pos: str,
        vx: int | None,
        vy: int | None,
    ) -> None:
        self._layout_busy = True
        self._set_spinner_active(self.spn_layout_busy, True)
        self.btn_layout_apply.set_sensitive(False)
        self.btn_layout_reset.set_sensitive(False)
        self.lbl_layout_hint.set_text("Applying display layout…")
        self._set_feedback("Applying display layout…", is_error=False)

        def worker() -> None:
            try:
                with self._lock:
                    ok, msg = self.controller.set_layout(pos, vx, vy)
            except Exception as exc:
                ok, msg = False, str(exc)
            self.GLib.idle_add(self._after_layout_applied, ok, msg, pos, vx, vy)

        threading.Thread(target=worker, daemon=True).start()

    def _after_layout_applied(
        self,
        ok: bool,
        msg: str,
        pos: str,
        vx: int | None,
        vy: int | None,
    ) -> bool:
        self._layout_busy = False
        self._set_spinner_active(self.spn_layout_busy, False)
        if ok:
            self._pending_layout = None
            self.topology_canvas.set_pending_offset(None)
            self.position_picker.set_active_id(pos)
            self._last_status["position"] = pos
            self._last_status["virtual_x"] = vx
            self._last_status["virtual_y"] = vy
            self._set_feedback(msg, is_error=False)
            if self.on_config_saved:
                self.on_config_saved()
            self.refresh_status()
        else:
            self._set_feedback(f"Error: {msg}", is_error=True)
        self._sync_layout_toolbar()
        return False

    def _load_form_from_config(self) -> None:
        with self._lock:
            cfg = load_config(self.controller.config_path)
            self.controller.config = cfg

        self.backend_picker.set_active_id(str_field(cfg, "display_backend", "auto"))
        self.resolution_picker.set_text(str_field(cfg, "resolution", "1920x1080"))
        self.spn_refresh.set_value(int(cfg.get("refresh_rate", 60)))
        self.spn_scale.set_value(float(cfg.get("scale", 1.0)))
        self.position_picker.set_active_id(str_field(cfg, "position", "right"))
        self.ent_sunshine.set_text(str_field(cfg, "sunshine_service", "auto"))

        self.client_mode_picker.set_active_id(str_field(cfg, "client_mode", "manual"))
        self.sw_disable_input.set_active(bool(cfg.get("disable_client_input", False)))
        self.ent_client_name.set_text(str_field(cfg, "client_name", "Remote Display"))
        self.ent_client_host.set_text(str_field(cfg, "client_host"))
        self.ent_client_user.set_text(str_field(cfg, "client_user"))
        self.spn_client_port.set_value(int(cfg.get("client_port", 22)))
        self.ent_client_service.set_text(str_field(cfg, "client_service", "moonlight.service"))
        self.sw_panel_off_on_stop.set_active(bool(cfg.get("disable_client_panel_on_stop", True)))
        self.sw_sudo.set_active(bool(cfg.get("use_sudo", True)))
        self.spn_poll.set_value(int(cfg.get("poll_interval_sec", 30)))

        self.ent_cmd_start.set_text(str_field(cfg, "client_start_cmd"))
        self.ent_cmd_stop.set_text(str_field(cfg, "client_stop_cmd"))
        self.ent_cmd_status.set_text(str_field(cfg, "client_status_cmd"))
        self._update_mode_sensitivity()

    def _update_mode_sensitivity(self) -> None:
        mode = self.client_mode_picker.get_active_id() or "manual"
        self.ssh_list.set_sensitive(mode == "ssh-systemd")
        self.cmd_list.set_sensitive(mode == "command")
        if hasattr(self.client_mode_stack, "set_visible_child_name"):
            self.client_mode_stack.set_visible_child_name(mode)

    def _collect_config_from_form(self) -> dict[str, Any]:
        with self._lock:
            cfg = self.controller.config.copy()
        cfg["display_backend"] = self.backend_picker.get_active_id() or "auto"
        cfg["resolution"] = self.resolution_picker.get_text()
        cfg["refresh_rate"] = int(self.spn_refresh.get_value())
        cfg["scale"] = round(float(self.spn_scale.get_value()), 2)
        cfg["position"] = self.position_picker.get_active_id() or "right"
        if cfg["position"] != str_field(self.controller.config, "position", "right"):
            cfg["virtual_x"] = None
            cfg["virtual_y"] = None
        cfg["sunshine_service"] = self.ent_sunshine.get_text().strip() or "auto"

        cfg["client_mode"] = self.client_mode_picker.get_active_id() or "manual"
        cfg["disable_client_input"] = bool(self.sw_disable_input.get_active())
        cfg["client_name"] = self.ent_client_name.get_text().strip() or "Remote Display"
        cfg["client_host"] = self.ent_client_host.get_text().strip()
        cfg["client_user"] = self.ent_client_user.get_text().strip()
        cfg["client_port"] = int(self.spn_client_port.get_value())
        cfg["client_service"] = self.ent_client_service.get_text().strip() or "moonlight.service"
        cfg["disable_client_panel_on_stop"] = bool(self.sw_panel_off_on_stop.get_active())
        cfg["use_sudo"] = bool(self.sw_sudo.get_active())
        cfg["poll_interval_sec"] = int(self.spn_poll.get_value())

        cfg["client_start_cmd"] = self.ent_cmd_start.get_text().strip()
        cfg["client_stop_cmd"] = self.ent_cmd_stop.get_text().strip()
        cfg["client_status_cmd"] = self.ent_cmd_status.get_text().strip()
        return cfg

    def _on_save_clicked(self, _widget: Any) -> None:
        if self._saving:
            return
        with self._lock:
            prev_disable_input = bool(self.controller.config.get("disable_client_input", False))
            prev_position = str_field(self.controller.config, "position", "right")
        cfg = self._collect_config_from_form()
        errors = validate_config(cfg, require_client=False)
        if errors:
            self._set_feedback(f"Error: {errors[0]}", is_error=True)
            return
        try:
            with self._lock:
                save_config(self.controller.config_path, cfg)
                self.controller.config = cfg
        except OSError as exc:
            self._set_feedback(f"Failed to save configuration: {exc}", is_error=True)
            return

        base_feedback = f"Saved to {self.controller.config_path}"
        if cfg["position"] != prev_position and self._last_status.get("virtual_active"):
            self._commit_layout_async(cfg["position"], None, None)
        disable_input = bool(cfg["disable_client_input"])
        if disable_input != prev_disable_input:
            self._apply_input_policy_async(disable_input, base_feedback=base_feedback)
            return

        self._set_feedback(base_feedback, is_error=False)
        if self.on_config_saved:
            self.on_config_saved()
        self.refresh_status()
        self.run_doctor_async()

    def _apply_input_policy_async(self, disable_input: bool, base_feedback: str = "") -> None:
        if self._saving:
            return
        self._saving = True
        self.btn_save.set_sensitive(False)
        prefix = f"{base_feedback}. " if base_feedback else ""
        self._set_feedback(f"{prefix}Applying Sunshine client input policy…", is_error=False)

        def worker() -> None:
            try:
                ok, policy_msg = self.controller.apply_sunshine_input_policy(disable_input)
            except Exception as exc:
                ok, policy_msg = False, str(exc)
            self.GLib.idle_add(self._finish_save_policy, base_feedback, ok, policy_msg)

        threading.Thread(target=worker, daemon=True).start()

    def _on_sync_input_policy_clicked(self, _widget: Any) -> None:
        disable_input = bool(self.sw_disable_input.get_active())
        self._apply_input_policy_async(disable_input)

    def _finish_save_policy(self, base_feedback: str, ok: bool, policy_msg: str) -> bool:
        self._saving = False
        self.btn_save.set_sensitive(True)
        msg = f"{base_feedback}. {policy_msg}" if base_feedback else policy_msg
        self._set_feedback(msg, is_error=not ok)
        if self.on_config_saved:
            self.on_config_saved()
        self.refresh_status()
        self.run_doctor_async()
        return False

    def _on_configure_sunshine(self, _widget: Any) -> None:
        cfg = self._collect_config_from_form()
        backend = create_backend(cfg)
        capture = backend.sunshine_capture_hint() if backend else "automatic"
        conf_file = find_sunshine_config_dir() / "sunshine.conf"
        fallback_cli = str(pathlib.Path.home() / ".local" / "bin" / "linux-sidecar")
        cli_path = shutil.which("linux-sidecar") or fallback_cli
        quoted_cli = shlex.quote(cli_path)
        disable_input = bool(cfg.get("disable_client_input", False))
        try:
            configure_sunshine_conf(
                conf_file,
                capture,
                f"{quoted_cli} hook start",
                f"{quoted_cli} hook stop",
                disable_input=disable_input,
            )
        except OSError as exc:
            self._set_feedback(f"Failed to update {conf_file}: {exc}", is_error=True)
            return
        input_label = "disabled" if disable_input else "enabled"
        self._set_feedback(
            f"Updated {conf_file} (capture={capture}, input={input_label}). Restart Sunshine if running.",
            is_error=False,
        )
        self.run_doctor_async()

    def _set_spinner_active(self, spinner: Any, active: bool) -> None:
        if hasattr(spinner, "set_visible"):
            spinner.set_visible(active)
        if active and hasattr(spinner, "start"):
            spinner.start()
        elif not active and hasattr(spinner, "stop"):
            spinner.stop()

    def _on_scan_clicked(self, _widget: Any) -> None:
        self.btn_scan.set_sensitive(False)
        self._set_spinner_active(self.spn_scan, True)
        self.lbl_scan_status.set_text("Scanning LAN neighbors and mDNS…")
        user_hint = self.ent_client_user.get_text().strip()
        port_hint = int(self.spn_client_port.get_value())

        def worker() -> None:
            found = discover_lan_clients(ssh_user=user_hint, port=port_hint, timeout=1)
            self.GLib.idle_add(self._apply_scan_results, found)

        threading.Thread(target=worker, daemon=True).start()

    def _apply_scan_results(self, found: list[DiscoveredClient]) -> bool:
        self.btn_scan.set_sensitive(True)
        self._set_spinner_active(self.spn_scan, False)
        self._discovered = found
        for child in self.lst_clients.get_children():
            self.lst_clients.remove(child)

        if not found:
            self.lbl_scan_status.set_text("No reachable SSH Linux clients found on LAN.")
            if hasattr(self.scan_scrolled, "set_visible"):
                self.scan_scrolled.set_visible(False)
            return False

        self.lbl_scan_status.set_text(f"Found {len(found)} client(s). Click a client to select:")
        for client in found:
            tags = []
            if client.has_moonlight:
                tags.append("moonlight")
            if client.has_moonlight_unit:
                tags.append("service")
            if client.sudo_ok:
                tags.append("sudo OK")
            badge_text = ", ".join(tags) if tags else "ssh"
            pill, _dot, _lbl = self._make_pill(badge_text, "muted")
            row, _, _, _ = self._make_list_row(
                client.hostname or client.ip,
                f"{client.ssh_user}@{client.ip}",
                icon_name="computer-symbolic",
                control=pill,
                activatable=True,
                compact=True,
            )
            self.lst_clients.add(row)
        self.lst_clients.show_all()
        if hasattr(self.scan_scrolled, "set_min_content_height"):
            self.scan_scrolled.set_min_content_height(min(132, max(54, len(found) * 54)))
        if hasattr(self.scan_scrolled, "set_visible"):
            self.scan_scrolled.set_visible(True)
        return False

    def _on_client_row_selected(self, _listbox: Any, row: Any) -> None:
        idx = row.get_index()
        if 0 <= idx < len(self._discovered):
            c = self._discovered[idx]
            port = int(self.spn_client_port.get_value()) if hasattr(self, "spn_client_port") else 22
            addr = preferred_client_address(c, port=port)
            self.client_mode_picker.set_active_id("ssh-systemd")
            self.ent_client_host.set_text(addr)
            self.ent_client_user.set_text(c.ssh_user)
            if c.hostname:
                self.ent_client_name.set_text(c.hostname)
            self._update_mode_sensitivity()
            self._set_feedback(
                f"Selected {c.hostname or addr} ({addr}). Click Save & Apply to persist.",
                is_error=False,
            )

    def _on_stream_switch_state_set(self, _switch: Any, desired_state: bool) -> bool:
        if self._syncing_switches:
            return False
        self._start_or_stop_stream(bool(desired_state))
        return True

    def _start_or_stop_stream(self, turn_on: bool) -> None:
        if self._busy:
            return
        self._busy = True
        self.sw_stream.set_sensitive(False)
        self._set_spinner_active(self.spn_stream_busy, True)
        if turn_on:
            self._set_pill_state(self.stream_pill, self.lbl_stream_badge, "Starting…", "active")
            self.lbl_banner.set_text("Creating virtual display and connecting client…")
            self._set_feedback("Starting extended display…", is_error=False)
        else:
            stop_panel = bool(self.controller.config.get("disable_client_panel_on_stop", True))
            sub = (
                "Stopping stream and powering off client display…"
                if stop_panel
                else "Stopping stream and removing virtual display…"
            )
            self._set_pill_state(self.stream_pill, self.lbl_stream_badge, "Stopping…", "muted")
            self.lbl_banner.set_text(sub)
            self._set_feedback("Stopping extended display…", is_error=False)

        def worker() -> None:
            try:
                with self._lock:
                    self.controller.reload_config()
                if turn_on:
                    ok, msg = self.controller.start_screen(verbose=False)
                else:
                    ok, msg = self.controller.stop_screen(verbose=False)
            except Exception as exc:
                ok, msg = False, str(exc)
            self.GLib.idle_add(self._after_toggle, turn_on, ok, msg)

        threading.Thread(target=worker, daemon=True).start()

    def _after_toggle(self, desired_on: bool, ok: bool, msg: str) -> bool:
        self._busy = False
        self.sw_stream.set_sensitive(True)
        self._set_spinner_active(self.spn_stream_busy, False)
        self._syncing_switches = True
        try:
            self._set_switch_state(
                self.sw_stream,
                desired_on if ok else bool(self._last_status.get("virtual_active", False)),
            )
        finally:
            self._syncing_switches = False
        self._set_feedback(msg if ok else f"Error: {msg}", is_error=not ok)
        if not ok:
            self._set_alert("diagnostics", msg, "Diagnostics", is_error=True)
        self.refresh_status()
        if self.on_config_saved:
            self.on_config_saved()
        return False

    def _on_panel_switch_state_set(self, _switch: Any, desired_state: bool) -> bool:
        if self._syncing_switches:
            return False
        action = "on" if bool(desired_state) else "off"
        self._on_panel_action_clicked(action)
        return True

    def _on_panel_action_clicked(self, action: str) -> None:
        if self._panel_busy:
            return
        self._panel_busy = True
        self.sw_panel.set_sensitive(False)
        self.btn_panel_wake.set_sensitive(False)
        self._set_spinner_active(self.spn_panel_busy, True)
        if action == "on":
            self._set_pill_state(self.panel_pill, self.lbl_panel_badge, "Waking…", "active")
            self.lbl_panel_subtitle.set_text("Enabling client DRM connector and backlight…")
            self._set_feedback("Waking client display panel…", is_error=False)
        else:
            self._set_pill_state(self.panel_pill, self.lbl_panel_badge, "Powering Off…", "muted")
            self.lbl_panel_subtitle.set_text("Disabling client DRM connector and backlight…")
            self._set_feedback("Powering off client display panel…", is_error=False)

        def worker() -> None:
            try:
                with self._lock:
                    self.controller.reload_config()
                ok, msg = self.controller.control_client_panel(action, verbose=False)
            except Exception as exc:
                ok, msg = False, str(exc)
            self.GLib.idle_add(self._after_panel_action, action, ok, msg)

        threading.Thread(target=worker, daemon=True).start()

    def _after_panel_action(self, action: str, ok: bool, msg: str) -> bool:
        self._panel_busy = False
        self._set_spinner_active(self.spn_panel_busy, False)
        self._syncing_switches = True
        try:
            if ok:
                self._set_switch_state(self.sw_panel, action == "on")
            else:
                was_on = self._last_status.get("panel_is_off") is False
                self._set_switch_state(self.sw_panel, was_on)
        finally:
            self._syncing_switches = False
        self._set_feedback(msg if ok else f"Error: {msg}", is_error=not ok)
        self._update_panel_controls(self._last_status)
        self.refresh_status()
        return False

    def _on_alert_action_clicked(self, _widget: Any) -> None:
        kind = self._alert_action_kind
        if kind == "reconnect":
            self._start_or_stop_stream(True)
        elif kind == "wake_panel":
            self._on_panel_action_clicked("on")
        elif kind == "client":
            self._open_tab("client")
        elif kind == "diagnostics":
            self._open_tab("diagnostics")

    def _set_alert(self, kind: str, message: str, btn_label: str, is_error: bool) -> None:
        self._alert_action_kind = kind
        msg_type_cls = getattr(self.Gtk, "MessageType", None)
        if msg_type_cls is not None and hasattr(self.info_alert, "set_message_type"):
            self.info_alert.set_message_type(msg_type_cls.ERROR if is_error else msg_type_cls.WARNING)
        _remove_class(self.info_alert, "warning", "error")
        _add_class(self.info_alert, "error" if is_error else "warning")
        self.lbl_alert_msg.set_text(message)
        self.btn_alert_action.set_label(btn_label)
        for w in (self.lbl_alert_msg, self.btn_alert_action, self.info_alert):
            if hasattr(w, "set_visible"):
                w.set_visible(True)
        if hasattr(self.info_alert, "set_revealed"):
            self.info_alert.set_revealed(True)

    def _hide_alert(self) -> None:
        self._alert_action_kind = ""
        if hasattr(self.info_alert, "set_revealed"):
            self.info_alert.set_revealed(False)
        if hasattr(self.info_alert, "set_visible"):
            self.info_alert.set_visible(False)

    def _update_panel_controls(self, st: dict[str, Any]) -> None:
        mode = str(st.get("client_mode", "manual"))
        client_host = str(st.get("client_host", ""))
        online = bool(st.get("client_online", False))
        display_state = str(st.get("display_state", "unknown"))
        connector = str(st.get("drm_connector", ""))
        drm_enabled = str(st.get("drm_enabled", "unknown"))
        drm_dpms = str(st.get("drm_dpms", "unknown"))
        backlight_dev = str(st.get("backlight_device", ""))
        backlight_power = str(st.get("backlight_power", "unknown"))
        raw_svc = str(st.get("raw_service_state", ""))
        service_state = str(st.get("service_state", ""))
        stream_live = bool(
            mode == "ssh-systemd"
            and online
            and (
                st.get("moonlight_streaming")
                or raw_svc in ("active", "activating")
                or service_state.startswith("active")
            )
        )

        panel_is_off = st.get("panel_is_off")
        if panel_is_off is None and display_state:
            if display_state.startswith("ON"):
                panel_is_off = False
            elif display_state.startswith("OFF") or "BLANKED" in display_state:
                panel_is_off = True

        self._syncing_switches = True
        try:
            if mode != "ssh-systemd":
                self._set_pill_state(self.panel_pill, self.lbl_panel_badge, "Not Remote", "muted")
                self.lbl_panel_subtitle.set_text("Available in SSH Kiosk mode")
                self._set_switch_state(self.sw_panel, False)
                self.sw_panel.set_sensitive(False)
                self.btn_panel_wake.set_sensitive(False)
                _set_tooltip(self.sw_panel, "Available in SSH Kiosk mode")
                _set_tooltip(self.btn_panel_wake, "Available in SSH Kiosk mode")
                return

            if not client_host:
                self._set_pill_state(self.panel_pill, self.lbl_panel_badge, "Unconfigured", "muted")
                self.lbl_panel_subtitle.set_text("Set a client host in the Client tab")
                self._set_switch_state(self.sw_panel, False)
                self.sw_panel.set_sensitive(False)
                self.btn_panel_wake.set_sensitive(False)
                _set_tooltip(self.sw_panel, "Set a client host in the Client tab")
                _set_tooltip(self.btn_panel_wake, "Set a client host in the Client tab")
                return

            if not online:
                self._set_pill_state(self.panel_pill, self.lbl_panel_badge, "Offline", "error")
                self.lbl_panel_subtitle.set_text(f"{client_host} is unreachable over SSH")
                self._set_switch_state(self.sw_panel, False)
                self.sw_panel.set_sensitive(False)
                self.btn_panel_wake.set_sensitive(False)
                _set_tooltip(self.sw_panel, "Client is offline over SSH")
                _set_tooltip(self.btn_panel_wake, "Client is offline over SSH")
                return

            is_blanked = (
                drm_dpms.lower() == "off"
                or "BLANKED" in display_state
                or (drm_enabled == "enabled" and backlight_power not in ("0", "unknown", ""))
            )
            conn_part = connector if connector and connector != "none" else "Panel"
            bl_part = (
                f"{backlight_dev} on"
                if backlight_dev and backlight_dev != "none" and backlight_power == "0"
                else (
                    f"{backlight_dev} off"
                    if backlight_dev and backlight_dev != "none" and backlight_power not in ("unknown", "")
                    else display_state
                )
            )
            self.lbl_panel_subtitle.set_text(f"{conn_part} · {bl_part}")

            if stream_live:
                is_streaming = bool(st.get("moonlight_streaming"))
                if is_blanked or panel_is_off is True:
                    self._set_pill_state(self.panel_pill, self.lbl_panel_badge, "Blanked", "warn")
                    self._set_switch_state(self.sw_panel, True)
                    self.sw_panel.set_sensitive(False)
                    self.btn_panel_wake.set_sensitive(not self._panel_busy)
                    _set_tooltip(
                        self.sw_panel,
                        "Panel stays on while streaming. Click Wake to recover backlight.",
                    )
                    _set_tooltip(self.btn_panel_wake, "Wake client backlight without interrupting stream")
                else:
                    label = "On (Streaming)" if is_streaming else "On (In Use)"
                    self._set_pill_state(self.panel_pill, self.lbl_panel_badge, label, "active")
                    self._set_switch_state(self.sw_panel, True)
                    self.sw_panel.set_sensitive(False)
                    self.btn_panel_wake.set_sensitive(not self._panel_busy)
                    _set_tooltip(self.sw_panel, "Client display stays on while stream service is active")
                    _set_tooltip(self.btn_panel_wake, "Wake client backlight without interrupting stream")
                return

            if is_blanked:
                badge, state = "Blanked", "warn"
                sw_on = False
            elif panel_is_off is False:
                badge, state = "Panel On", "ok"
                sw_on = True
            elif panel_is_off is True:
                badge, state = "Panel Off", "muted"
                sw_on = False
            else:
                badge, state = "Unknown", "muted"
                sw_on = False

            self._set_pill_state(self.panel_pill, self.lbl_panel_badge, badge, state)
            self._set_switch_state(self.sw_panel, sw_on)
            self.sw_panel.set_sensitive(not self._panel_busy)
            self.btn_panel_wake.set_sensitive(not self._panel_busy)
            _set_tooltip(self.sw_panel, "Toggle client DRM and backlight independently")
            _set_tooltip(self.btn_panel_wake, "Force wake client DRM connector and backlight")
        finally:
            self._syncing_switches = False

    def refresh_status(self) -> None:
        if self._refreshing:
            return
        self._refreshing = True

        def worker() -> None:
            try:
                with self._lock:
                    self.controller.reload_config()
                st = self.controller.get_status()
            except Exception as exc:
                self.GLib.idle_add(self._apply_status_error, str(exc))
                return
            self.GLib.idle_add(self._apply_status, st)

        threading.Thread(target=worker, daemon=True).start()

    def _apply_status_error(self, message: str) -> bool:
        self._refreshing = False
        self._set_feedback(f"Status refresh failed: {message}", is_error=True)
        return False

    def _apply_status(self, st: dict[str, Any]) -> bool:
        self._refreshing = False
        self._last_status = dict(st)
        active = bool(st["virtual_active"])
        raw_svc = str(st.get("raw_service_state", ""))
        service_state = str(st.get("service_state", ""))
        ml_err = str(st.get("moonlight_error", "")).strip()
        client_failed = bool(
            st.get("client_service_failed")
            or (
                st.get("client_mode") == "ssh-systemd"
                and st.get("client_online")
                and (
                    raw_svc == "failed"
                    or service_state.startswith("failed")
                    or (bool(ml_err) and not st.get("moonlight_streaming"))
                )
            )
        )

        self._syncing_switches = True
        try:
            self._set_switch_state(self.sw_stream, active)
        finally:
            self._syncing_switches = False

        virt_spec = f"{st['virtual_output']} · {st['resolution']} @ {st['refresh_rate']} Hz"
        if active and st.get("capture_mismatch"):
            self._set_pill_state(self.stream_pill, self.lbl_stream_badge, "Capture Mismatch", "warn")
            self.lbl_banner.set_text(f"{virt_spec} · Capturing {st.get('captured_output')}")
        elif active and client_failed:
            self._set_pill_state(self.stream_pill, self.lbl_stream_badge, "Client Failed", "error")
            self.lbl_banner.set_text(f"{virt_spec} · {service_state}")
        elif active and st.get("moonlight_streaming"):
            self._set_pill_state(self.stream_pill, self.lbl_stream_badge, "Streaming Live", "active")
            self.lbl_banner.set_text(f"{virt_spec} · {st['client_name']}")
        elif active:
            self._set_pill_state(self.stream_pill, self.lbl_stream_badge, "Virtual Active", "active")
            self.lbl_banner.set_text(f"{virt_spec} · {st['sunshine_capture']}")
        else:
            self._set_pill_state(self.stream_pill, self.lbl_stream_badge, "Inactive", "muted")
            self.lbl_banner.set_text(f"{st['host_name']} ({st['display_backend']}) · Off")

        # Update InfoBar alerts by severity priority.
        if active and st.get("capture_mismatch") and st.get("captured_output"):
            self._set_alert(
                "reconnect",
                f"Sunshine is capturing {st['captured_output']} instead of {st['virtual_output']}. "
                "Reconnect to stream the virtual monitor.",
                "Reconnect",
                is_error=False,
            )
        elif st.get("panel_blanked_while_streaming"):
            self._set_alert(
                "wake_panel",
                "Client stream is active, but the local display panel looks blanked.",
                "Force Wake",
                is_error=False,
            )
        elif st.get("target_mismatch") and st.get("exec_target"):
            self._set_alert(
                "client",
                f"Client service targets {st['exec_target']} instead of {st['host_name']}.",
                "Open Client",
                is_error=False,
            )
        elif client_failed or (ml_err and not st.get("moonlight_streaming")):
            detail = ml_err or service_state or "client unit failed"
            self._set_alert(
                "diagnostics",
                f"Client stream failed: {detail}",
                "Diagnostics",
                is_error=True,
            )
        else:
            self._hide_alert()

        self.topology_canvas.update(st)
        self._sync_layout_toolbar()
        self._update_panel_controls(st)
        return False

    def run_doctor_async(self) -> None:
        if self._doctor_running:
            return
        self._doctor_running = True
        self.btn_doctor.set_sensitive(False)
        self._set_pill_state(self.diag_summary_pill, self.lbl_diag_summary_badge, "Checking…", "muted")
        self._set_pill_state(self.diag_page_pill, self.lbl_diag_page_badge, "Checking…", "muted")

        def worker() -> None:
            report: dict[str, Any] | None = None
            try:
                with self._lock:
                    self.controller.reload_config()
                report = self.controller.run_doctor()
                text = self.controller.format_doctor_text(report)
            except Exception as exc:
                text = f"Doctor check failed: {exc}"
            self.GLib.idle_add(self._apply_doctor_result, report, text)

        threading.Thread(target=worker, daemon=True).start()

    def _set_diag_row(
        self,
        key: str,
        state: str,
        badge: str,
        detail: str,
        *,
        show_action: bool = False,
        visible: bool = True,
    ) -> None:
        dr = self.diag_rows[key]
        if hasattr(dr.row, "set_visible"):
            dr.row.set_visible(visible)
        self._set_pill_state(dr.pill, dr.lbl_badge, badge, state if state != "info" else "muted")
        if dr.lbl_detail is not None:
            dr.lbl_detail.set_text(detail)
            _set_tooltip(dr.lbl_detail, detail)
        if dr.icon is not None:
            _remove_class(dr.icon, *_DIAG_ICON_CLASSES)
            icon_map = {
                "ok": ("emblem-ok-symbolic", "object-select-symbolic", "diag-icon-ok"),
                "warn": ("dialog-warning-symbolic", "", "diag-icon-warn"),
                "error": ("dialog-error-symbolic", "", "diag-icon-error"),
                "info": ("dialog-information-symbolic", "", "diag-icon-info"),
            }
            icon_name, fb, css_cls = icon_map.get(state, icon_map["info"])
            resolved = _resolve_symbolic_icon_name(self.Gtk, icon_name, fallback=fb)
            icon_size = getattr(getattr(self.Gtk, "IconSize", None), "LARGE_TOOLBAR", 3)
            if hasattr(dr.icon, "set_from_icon_name"):
                dr.icon.set_from_icon_name(resolved, icon_size)
            _add_class(dr.icon, css_cls)
        if dr.action_btn is not None and hasattr(dr.action_btn, "set_visible"):
            dr.action_btn.set_visible(show_action)

    def _apply_doctor_result(self, report: dict[str, Any] | None, text: str) -> bool:
        self._doctor_running = False
        self._doctor_text = text
        self._last_doctor = report
        self.btn_doctor.set_sensitive(True)

        if report is None:
            self._set_pill_state(self.diag_summary_pill, self.lbl_diag_summary_badge, "Check Failed", "error")
            self._set_pill_state(self.diag_page_pill, self.lbl_diag_page_badge, "Check Failed", "error")
            self.lbl_diag_summary.set_text(text)
            return False

        issues: list[str] = []

        # 1. Backend
        backend_ok = bool(report.get("backend_available"))
        missing_tools = report.get("missing_backend_tools") or []
        if backend_ok:
            self._set_diag_row("backend", "ok", "Ready", f"{report.get('active_backend')} available")
        else:
            detail = (
                f"Missing tools: {', '.join(missing_tools)}"
                if missing_tools
                else "No supported display backend detected"
            )
            self._set_diag_row("backend", "error", "Unavailable", detail)
            issues.append(detail)

        # 2. Sunshine Service
        sun_active = bool(report.get("sunshine_active"))
        sun_unit = report.get("sunshine_unit") or report.get("sunshine_binary") or "sunshine"
        if sun_active:
            self._set_diag_row("sunshine_service", "ok", "Running", f"{sun_unit} active")
        else:
            detail = f"{sun_unit} is stopped. Start Sunshine before streaming."
            self._set_diag_row("sunshine_service", "error", "Stopped", detail)
            issues.append("Sunshine service is stopped")

        # 3. Sunshine Config
        sun_cap = str(report.get("sunshine_conf_capture", "unset"))
        sun_rec = str(report.get("recommended_sunshine_capture", "automatic"))
        sun_prep = bool(report.get("sunshine_prep_configured"))
        if sun_cap == sun_rec and sun_prep:
            self._set_diag_row(
                "sunshine_config",
                "ok",
                "Configured",
                f"capture={sun_cap}, virtual monitor hooks configured",
                show_action=False,
            )
        else:
            detail = f"capture={sun_cap} (expected {sun_rec}), hooks={'yes' if sun_prep else 'missing'}"
            self._set_diag_row("sunshine_config", "warn", "Needs Update", detail, show_action=True)
            issues.append("Sunshine config needs update")

        # 4. Input Policy
        sun_in = str(report.get("sunshine_input_state", "enabled"))
        want_disabled = bool(report.get("disable_client_input", False))
        expected_in = "disabled" if want_disabled else "enabled"
        if sun_in == expected_in:
            desc = (
                "Display-only (client input blocked)"
                if want_disabled
                else "Client keyboard and mouse enabled"
            )
            self._set_diag_row("input_policy", "ok", "Synced", desc, show_action=False)
        else:
            detail = f"Sunshine is {sun_in}, config expects {expected_in}"
            self._set_diag_row("input_policy", "warn", "Out of Sync", detail, show_action=True)
            issues.append("Client input policy out of sync")

        # 5. Paired Clients
        paired = list(report.get("sunshine_paired_devices") or [])
        if paired:
            self._set_diag_row("paired_clients", "ok", f"{len(paired)} Paired", ", ".join(paired))
        else:
            self._set_diag_row("paired_clients", "info", "None", "Pair a Moonlight client in Sunshine Web UI")

        # 6 & 7. Client Connection & Sudoers
        mode = str(report.get("client_mode", "manual"))
        cst = report.get("client_status") or {}
        if mode == "manual":
            self._set_diag_row("client_target", "ok", "Manual", "Connect from Moonlight on any device")
            self._set_diag_row("client_sudo", "info", "Not Needed", "Manual mode", visible=False)
        elif mode == "command":
            self._set_diag_row("client_target", "ok", "Command", "Using custom shell hooks")
            self._set_diag_row("client_sudo", "info", "Not Needed", "Command mode", visible=False)
        elif not cst:
            self._set_diag_row(
                "client_target",
                "info",
                "Unconfigured",
                "Set a client host in the Client tab",
                show_action=True,
            )
            self._set_diag_row("client_sudo", "info", "Unconfigured", "No SSH host configured", visible=False)
        elif not cst.get("online"):
            self._set_diag_row(
                "client_target",
                "warn",
                "Offline",
                "SSH client is unreachable",
                show_action=True,
            )
            self._set_diag_row(
                "client_sudo",
                "info",
                "Offline",
                "Connect client to check sudoers",
                visible=False,
            )
            issues.append("SSH client is offline")
        else:
            target_valid = report.get("client_target_valid")
            exec_target = str(report.get("client_exec_target") or "")
            raw_svc = str(cst.get("raw_service_state") or cst.get("service_state") or "")
            ml_err = str(cst.get("moonlight_error") or "").strip()
            if target_valid is False:
                detail = f"Client unit targets {exec_target} instead of {report.get('hostname')}"
                self._set_diag_row("client_target", "warn", "Host Mismatch", detail, show_action=True)
                issues.append(detail)
            elif raw_svc == "failed" or (bool(ml_err) and not cst.get("moonlight_streaming")):
                detail = ml_err or cst.get("service_state", "failed")
                badge = "Unit Failed" if raw_svc == "failed" else "Disconnected"
                self._set_diag_row(
                    "client_target",
                    "error",
                    badge,
                    f"Client error: {detail}",
                    show_action=False,
                )
                issues.append("Client Moonlight connection failed")
            else:
                self._set_diag_row(
                    "client_target",
                    "ok",
                    "Online",
                    f"Targets {exec_target or report.get('hostname')} · {cst.get('service_state', 'ready')}",
                )
            sudo_ok = str(cst.get("sudo_ok", "unknown"))
            if sudo_ok == "no":
                self._set_diag_row(
                    "client_sudo",
                    "warn",
                    "Password Required",
                    "Run install-client.sh --install-sudoers on client",
                    visible=True,
                )
                issues.append("Client passwordless sudo failed")
            elif sudo_ok == "na":
                self._set_diag_row("client_sudo", "info", "Disabled", "use_sudo=false", visible=True)
            else:
                self._set_diag_row(
                    "client_sudo",
                    "ok",
                    "Passwordless",
                    "sudo -n systemctl and panel ready",
                    visible=True,
                )

        # 8. mDNS
        if report.get("avahi_active"):
            self._set_diag_row("mdns", "ok", "Active", "Avahi mDNS hostname resolution active")
        else:
            self._set_diag_row("mdns", "info", "Inactive", "Optional for LAN auto-discovery")

        # 9. Config file
        if report.get("config_valid"):
            self._set_diag_row("config_file", "ok", "Valid", str(report.get("config_path", "")))
        else:
            errs = "; ".join(str(e) for e in (report.get("config_errors") or [])) or "Invalid configuration"
            self._set_diag_row("config_file", "error", "Invalid", errs)
            issues.append(errs)

        # Environment rows
        ips = ", ".join(report.get("local_ips") or []) or "none"
        self.env_labels["host_ips"].set_text(f"{report.get('hostname', '')} ({ips})")
        self.env_labels["session"].set_text(
            f"{report.get('session_type', '?')} / {report.get('desktop', '?')}"
        )
        self.env_labels["runtime"].set_text(
            f"Python {report.get('python', '?')} · Tray: {report.get('tray_binding', 'none')}"
        )

        # Summary row & tab attention badge
        issue_count = len(issues)
        if issue_count == 0:
            self._set_pill_state(self.diag_summary_pill, self.lbl_diag_summary_badge, "Ready", "ok")
            self._set_pill_state(self.diag_page_pill, self.lbl_diag_page_badge, "All Checks Passed", "ok")
            self.lbl_diag_summary.set_text("All host and client checks passed")
            self._set_summary_icon("ok")
        else:
            label = "1 Issue" if issue_count == 1 else f"{issue_count} Issues"
            def _pill_has_error(p: Any) -> bool:
                ctx = p.get_style_context()
                if hasattr(ctx, "has_class"):
                    return bool(ctx.has_class("state-error"))
                return "state-error" in getattr(ctx, "classes", ())

            has_err = any(_pill_has_error(self.diag_rows[k].pill) for k in self.diag_rows)
            sev = "error" if has_err else "warn"
            self._set_pill_state(self.diag_summary_pill, self.lbl_diag_summary_badge, label, sev)
            self._set_pill_state(self.diag_page_pill, self.lbl_diag_page_badge, label, sev)
            self.lbl_diag_summary.set_text(issues[0])
            self._set_summary_icon(sev)

        if hasattr(self.stack, "child_set_property"):
            try:
                self.stack.child_set_property(self._page_diagnostics, "needs-attention", issue_count > 0)
            except Exception:
                pass
        return False

    def _set_summary_icon(self, state: str) -> None:
        if self.img_diag_summary is None:
            return
        _remove_class(self.img_diag_summary, *_DIAG_ICON_CLASSES)
        icon_map = {
            "ok": ("emblem-ok-symbolic", "object-select-symbolic", "diag-icon-ok"),
            "warn": ("dialog-warning-symbolic", "", "diag-icon-warn"),
            "error": ("dialog-error-symbolic", "", "diag-icon-error"),
        }
        icon_name, fb, css_cls = icon_map.get(state, icon_map["ok"])
        resolved = _resolve_symbolic_icon_name(self.Gtk, icon_name, fallback=fb)
        icon_size = getattr(getattr(self.Gtk, "IconSize", None), "LARGE_TOOLBAR", 3)
        if hasattr(self.img_diag_summary, "set_from_icon_name"):
            self.img_diag_summary.set_from_icon_name(resolved, icon_size)
        _add_class(self.img_diag_summary, css_cls)

    def _on_copy_doctor_clicked(self, _widget: Any) -> None:
        text = self._doctor_text
        if not text:
            self._set_feedback("No diagnostic report available yet.", is_error=True)
            return
        clipboard_cls = getattr(self.Gtk, "Clipboard", None)
        get_display = getattr(self.window, "get_display", None)
        if clipboard_cls is None or not callable(get_display):
            self._set_feedback("Clipboard unavailable in this environment.", is_error=True)
            return
        try:
            display = get_display()
            cb = clipboard_cls.get_default(display) if display is not None else None
            if cb is None:
                self._set_feedback("Clipboard unavailable.", is_error=True)
                return
            cb.set_text(text, -1)
            self._set_feedback("Copied diagnostic report to clipboard.", is_error=False)
        except Exception as exc:
            self._set_feedback(f"Clipboard copy failed: {exc}", is_error=True)

    def _on_delete_event(self, _widget: Any, _event: Any) -> bool:
        if self.standalone:
            self.Gtk.main_quit()
            return False
        self.window.hide()
        return True

    def present(self) -> None:
        if self._shown_once:
            self._load_form_from_config()
            self.refresh_status()
            self.run_doctor_async()
        self._shown_once = True
        self.window.show_all()
        self._sync_footer_visibility()
        self._update_mode_sensitivity()
        if self._last_doctor is not None:
            mode = str(self._last_doctor.get("client_mode", "manual"))
            cst = self._last_doctor.get("client_status") or {}
            show_sudo = mode == "ssh-systemd" and bool(cst.get("online"))
            if hasattr(self.diag_rows["client_sudo"].row, "set_visible"):
                self.diag_rows["client_sudo"].row.set_visible(show_sudo)
        self.window.present()

    def run(self) -> None:
        signal.signal(signal.SIGINT, signal.SIG_DFL)
        signal.signal(signal.SIGTERM, signal.SIG_DFL)
        self.present()
        self.Gtk.main()


def launch_gui(controller: SidecarController) -> int:
    try:
        _load_gtk()
    except (ImportError, ValueError) as exc:
        print(f"Error: GTK3 Python bindings are required for GUI mode ({exc}).", file=sys.stderr)
        return 1
    SidecarWindow(controller, standalone=True).run()
    return 0
