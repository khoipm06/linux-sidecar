"""GTK3 Dashboard & Settings GUI for linux-sidecar."""

from __future__ import annotations

import pathlib
import shlex
import shutil
import signal
import sys
import threading
from typing import Any, Callable

from linux_sidecar import __version__
from linux_sidecar.backends import create_backend
from linux_sidecar.config import (
    VALID_BACKENDS,
    VALID_CLIENT_MODES,
    VALID_POSITIONS,
    load_config,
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
)
from linux_sidecar.icons import ICON_NAME_ACTIVE, configure_app_identity, icon_file_path
from linux_sidecar.theme import sync_gtk_theme

RESOLUTION_PRESETS = ("1920x1080", "2560x1440", "2560x1600", "1920x1200", "1280x800", "1280x720")

_FALLBACK_CSS = b"""
@define-color success_color #27ae60;
@define-color warning_color #e67e22;
@define-color error_color #da4453;
@define-color borders rgba(127, 127, 127, 0.35);
"""

_APP_CSS = b"""
.sidecar-card {
    background-color: mix(@theme_base_color, @theme_bg_color, 0.35);
    border: 1px solid alpha(@borders, 0.85);
    border-radius: 8px;
    padding: 12px 14px;
}
.sidecar-card-compact {
    background-color: mix(@theme_base_color, @theme_bg_color, 0.35);
    border: 1px solid alpha(@borders, 0.85);
    border-radius: 8px;
    padding: 8px 12px;
}
.sidecar-pill {
    border-radius: 999px;
    padding: 2px 9px;
    border: 1px solid alpha(@borders, 0.7);
    background-color: alpha(@theme_fg_color, 0.05);
}
.sidecar-pill label {
    color: @theme_fg_color;
    font-size: 0.86em;
    font-weight: 600;
}
.sidecar-dot {
    min-width: 8px;
    min-height: 8px;
    border-radius: 999px;
    background-color: alpha(@theme_fg_color, 0.45);
}
.sidecar-pill.state-ok {
    background-color: alpha(@success_color, 0.14);
    border-color: alpha(@success_color, 0.45);
}
.sidecar-pill.state-ok .sidecar-dot {
    background-color: @success_color;
}
.sidecar-pill.state-active {
    background-color: alpha(@theme_selected_bg_color, 0.14);
    border-color: alpha(@theme_selected_bg_color, 0.45);
}
.sidecar-pill.state-active .sidecar-dot {
    background-color: @theme_selected_bg_color;
}
.sidecar-pill.state-warn {
    background-color: alpha(@warning_color, 0.14);
    border-color: alpha(@warning_color, 0.45);
}
.sidecar-pill.state-warn .sidecar-dot {
    background-color: @warning_color;
}
.sidecar-pill.state-error {
    background-color: alpha(@error_color, 0.14);
    border-color: alpha(@error_color, 0.45);
}
.sidecar-pill.state-error .sidecar-dot {
    background-color: @error_color;
}
.sidecar-alert-warn {
    background-color: alpha(@warning_color, 0.12);
    border: 1px solid alpha(@warning_color, 0.45);
    border-radius: 6px;
    padding: 6px 10px;
}
.sidecar-title {
    font-weight: 700;
    font-size: 1.08em;
}
.sidecar-section-title {
    font-weight: 700;
    font-size: 0.96em;
}
.sidecar-meta-key {
    font-size: 0.90em;
    opacity: 0.70;
}
.sidecar-meta-val {
    font-size: 0.92em;
}
.sidecar-mono {
    font-family: monospace;
    font-size: 0.88em;
}
.sidecar-diag-log {
    font-family: monospace;
    font-size: 0.86em;
}
.error {
    color: @error_color;
}
"""

_PILL_STATE_CLASSES = ("state-ok", "state-active", "state-warn", "state-error")


def _load_gtk():
    import gi

    gi.require_version("Gtk", "3.0")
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


def _set_align(widget: Any, *, halign: Any = None, valign: Any = None, xalign: float | None = None) -> None:
    if halign is not None and hasattr(widget, "set_halign"):
        widget.set_halign(halign)
    if valign is not None and hasattr(widget, "set_valign"):
        widget.set_valign(valign)
    if xalign is not None and hasattr(widget, "set_xalign"):
        widget.set_xalign(xalign)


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
        self._saving = False
        self._refreshing = False
        self._doctor_running = False
        self._shown_once = False
        self._doctor_text = ""
        self._last_status: dict[str, Any] = {}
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
        self.window.set_default_size(660, 520)
        self.window.set_border_width(12)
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

                pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(svg_path), 24, 24, True)
                return image_cls.new_from_pixbuf(pixbuf)
            except Exception:
                pass
        new_from_name = getattr(image_cls, "new_from_icon_name", None)
        icon_size = getattr(getattr(self.Gtk, "IconSize", None), "LARGE_TOOLBAR", None)
        if callable(new_from_name) and icon_size is not None:
            return new_from_name(ICON_NAME_ACTIVE, icon_size)
        return None

    def _build_symbolic_icon(self, icon_name: str) -> Any:
        image_cls = getattr(self.Gtk, "Image", None)
        new_from_name = getattr(image_cls, "new_from_icon_name", None) if image_cls is not None else None
        icon_size = getattr(getattr(self.Gtk, "IconSize", None), "MENU", None)
        if callable(new_from_name) and icon_size is not None:
            try:
                return new_from_name(icon_name, icon_size)
            except Exception:
                return None
        return None

    def _make_pill(self, text: str, state: str = "muted") -> tuple[Any, Any, Any]:
        Gtk = self.Gtk
        center = getattr(Gtk.Align, "CENTER", Gtk.Align.START)
        pill = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        _set_align(pill, valign=center)
        _add_class(pill, "sidecar-pill")

        dot = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        _set_align(dot, halign=center, valign=center)
        _add_class(dot, "sidecar-dot")
        pill.pack_start(dot, False, False, 0)

        lbl = Gtk.Label(label=text)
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
        label.set_text(text)
        if tooltip is not None:
            _set_tooltip(pill, tooltip)

    def _make_meta_label(self, text: str = "-", mono: bool = False) -> Any:
        lbl = self.Gtk.Label(label=text)
        _set_align(lbl, halign=self.Gtk.Align.START, xalign=0.0)
        lbl.set_hexpand(True)
        lbl.set_selectable(True)
        if self._ellipsize_end is not None and hasattr(lbl, "set_ellipsize"):
            lbl.set_ellipsize(self._ellipsize_end)
        _add_class(lbl, "sidecar-mono" if mono else "sidecar-meta-val")
        return lbl

    def _set_meta_value(self, lbl: Any, value: str) -> None:
        lbl.set_text(value)
        _set_tooltip(lbl, value)

    def _attach_meta_pair(
        self,
        grid: Any,
        col_pair: int,
        row: int,
        key_text: str,
        val_widget: Any,
    ) -> None:
        lbl_key = self.Gtk.Label(label=key_text)
        _set_align(lbl_key, halign=self.Gtk.Align.START, xalign=0.0)
        _add_class(lbl_key, "sidecar-meta-key")
        grid.attach(lbl_key, col_pair * 2, row, 1, 1)
        grid.attach(val_widget, col_pair * 2 + 1, row, 1, 1)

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
        vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.window.add(vbox)

        # Single-row Header / Navigation Strip
        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        vbox.pack_start(header, False, False, 0)

        brand_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        _set_align(brand_box, valign=center)
        header_icon = self._build_header_icon()
        if header_icon is not None:
            brand_box.pack_start(header_icon, False, False, 0)

        self.lbl_title = Gtk.Label(label="Linux Sidecar")
        _set_align(self.lbl_title, halign=Gtk.Align.START, valign=center)
        _add_class(self.lbl_title, "sidecar-title")
        brand_box.pack_start(self.lbl_title, False, False, 0)

        self.lbl_version = Gtk.Label(label=f"v{__version__}")
        _set_align(self.lbl_version, halign=Gtk.Align.START, valign=center)
        _add_class(self.lbl_version, "dim-label")
        brand_box.pack_start(self.lbl_version, False, False, 0)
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
        if hasattr(self.stack_switcher, "set_stack"):
            self.stack_switcher.set_stack(self.stack)
        _set_align(self.stack_switcher, valign=center)
        if hasattr(header, "set_center_widget"):
            header.set_center_widget(self.stack_switcher)
        else:
            header.pack_start(self.stack_switcher, True, False, 0)

        self.btn_refresh = Gtk.Button(label="Refresh")
        refresh_icon = self._build_symbolic_icon("view-refresh-symbolic")
        if refresh_icon is not None and hasattr(self.btn_refresh, "set_image"):
            self.btn_refresh.set_image(refresh_icon)
            if hasattr(self.btn_refresh, "set_always_show_image"):
                self.btn_refresh.set_always_show_image(True)
        self.btn_refresh.connect("clicked", lambda _w: self.refresh_status())
        header.pack_end(self.btn_refresh, False, False, 0)

        vbox.pack_start(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL), False, False, 0)

        self.stack.add_titled(self._build_status_tab(), "overview", "Overview")
        self.stack.add_titled(self._build_display_tab(), "display", "Display")
        self.stack.add_titled(self._build_client_tab(), "client", "Client")
        self.stack.connect("notify::visible-child-name", self._on_stack_page_changed)
        vbox.pack_start(self.stack, True, True, 0)

        vbox.pack_start(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL), False, False, 0)

        # Compact Footer
        bottom = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        vbox.pack_start(bottom, False, False, 0)

        self.lbl_feedback = Gtk.Label(label="")
        _set_align(self.lbl_feedback, halign=Gtk.Align.START, xalign=0.0)
        self.lbl_feedback.set_line_wrap(True)
        _add_class(self.lbl_feedback, "dim-label")
        bottom.pack_start(self.lbl_feedback, True, True, 0)

        self.btn_save = Gtk.Button(label="Save & Apply")
        _add_class(self.btn_save, "suggested-action")
        if hasattr(self.btn_save, "set_no_show_all"):
            self.btn_save.set_no_show_all(True)
        if hasattr(self.btn_save, "set_visible"):
            self.btn_save.set_visible(False)
        self.btn_save.connect("clicked", self._on_save_clicked)
        bottom.pack_end(self.btn_save, False, False, 0)

    def _build_status_tab(self) -> Any:
        Gtk = self.Gtk
        center = getattr(Gtk.Align, "CENTER", Gtk.Align.START)
        overview_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self._overview_box = overview_box

        # Card 1: Host Display & Stream
        card_stream = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        _add_class(card_stream, "sidecar-card")

        stream_hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        stream_left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)

        stream_title_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        disp_icon = self._build_symbolic_icon("video-display-symbolic")
        if disp_icon is not None:
            stream_title_row.pack_start(disp_icon, False, False, 0)
        lbl_stream_title = Gtk.Label(label="Host Display & Stream")
        _set_align(lbl_stream_title, halign=Gtk.Align.START, valign=center)
        _add_class(lbl_stream_title, "sidecar-section-title")
        stream_title_row.pack_start(lbl_stream_title, False, False, 0)

        self.stream_pill, self.stream_dot, self.lbl_stream_badge = self._make_pill("Inactive", "muted")
        stream_title_row.pack_start(self.stream_pill, False, False, 0)
        stream_left.pack_start(stream_title_row, False, False, 0)

        self.lbl_banner = Gtk.Label(label="Checking status...")
        _set_align(self.lbl_banner, halign=Gtk.Align.START, xalign=0.0)
        _add_class(self.lbl_banner, "dim-label")
        stream_left.pack_start(self.lbl_banner, False, False, 0)

        stream_hdr.pack_start(stream_left, True, True, 0)

        self.btn_toggle = Gtk.Button(label="Turn On")
        _set_align(self.btn_toggle, valign=center)
        _add_class(self.btn_toggle, "suggested-action")
        self.btn_toggle.connect("clicked", self._on_toggle_clicked)
        stream_hdr.pack_end(self.btn_toggle, False, False, 0)
        card_stream.pack_start(stream_hdr, False, False, 0)

        stream_grid = Gtk.Grid(column_spacing=14, row_spacing=4)
        self.lbl_host_val = self._make_meta_label("-")
        self.lbl_capture_val = self._make_meta_label("-")
        self.lbl_virtual_val = self._make_meta_label("-", mono=True)
        self.lbl_physical_val = self._make_meta_label("-")
        self.lbl_stream_client_val = self._make_meta_label("-")
        self.lbl_stream_service_val = self._make_meta_label("-")

        self._attach_meta_pair(stream_grid, 0, 0, "Host", self.lbl_host_val)
        self._attach_meta_pair(stream_grid, 1, 0, "Capture", self.lbl_capture_val)
        self._attach_meta_pair(stream_grid, 0, 1, "Virtual Output", self.lbl_virtual_val)
        self._attach_meta_pair(stream_grid, 1, 1, "Physical", self.lbl_physical_val)
        self._attach_meta_pair(stream_grid, 0, 2, "Client", self.lbl_stream_client_val)
        self._attach_meta_pair(stream_grid, 1, 2, "Stream", self.lbl_stream_service_val)
        card_stream.pack_start(stream_grid, False, False, 0)

        self.box_stream_warning = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        _add_class(self.box_stream_warning, "sidecar-alert-warn")
        if hasattr(self.box_stream_warning, "set_no_show_all"):
            self.box_stream_warning.set_no_show_all(True)
        if hasattr(self.box_stream_warning, "set_visible"):
            self.box_stream_warning.set_visible(False)
        self.lbl_stream_warning = Gtk.Label(label="")
        _set_align(self.lbl_stream_warning, halign=Gtk.Align.START, xalign=0.0)
        self.lbl_stream_warning.set_line_wrap(True)
        self.box_stream_warning.pack_start(self.lbl_stream_warning, True, True, 0)
        card_stream.pack_start(self.box_stream_warning, False, False, 0)

        overview_box.pack_start(card_stream, False, False, 0)

        # Card 2: Client Display Power (Independent DRM & Backlight)
        card_panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        _add_class(card_panel, "sidecar-card")

        panel_hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        panel_left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)

        panel_title_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        panel_icon = self._build_symbolic_icon("display-brightness-symbolic")
        if panel_icon is not None:
            panel_title_row.pack_start(panel_icon, False, False, 0)
        lbl_panel_title = Gtk.Label(label="Client Display Power")
        _set_align(lbl_panel_title, halign=Gtk.Align.START, valign=center)
        _add_class(lbl_panel_title, "sidecar-section-title")
        panel_title_row.pack_start(lbl_panel_title, False, False, 0)

        self.panel_pill, self.panel_dot, self.lbl_panel_badge = self._make_pill("Not Remote", "muted")
        panel_title_row.pack_start(self.panel_pill, False, False, 0)
        panel_left.pack_start(panel_title_row, False, False, 0)

        lbl_panel_sub = Gtk.Label(label="Independent DRM and backlight control")
        _set_align(lbl_panel_sub, halign=Gtk.Align.START, xalign=0.0)
        _add_class(lbl_panel_sub, "dim-label", "sidecar-meta-key")
        panel_left.pack_start(lbl_panel_sub, False, False, 0)
        panel_hdr.pack_start(panel_left, True, True, 0)

        panel_actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        _set_align(panel_actions, valign=center)
        _add_class(panel_actions, "linked")
        self.btn_panel_on = Gtk.Button(label="Panel On")
        self.btn_panel_off = Gtk.Button(label="Panel Off")
        self.btn_panel_toggle = Gtk.Button(label="Toggle")
        self.btn_panel_on.connect("clicked", lambda _w: self._on_panel_action_clicked("on"))
        self.btn_panel_off.connect("clicked", lambda _w: self._on_panel_action_clicked("off"))
        self.btn_panel_toggle.connect("clicked", lambda _w: self._on_panel_action_clicked("toggle"))
        panel_actions.pack_start(self.btn_panel_on, False, False, 0)
        panel_actions.pack_start(self.btn_panel_off, False, False, 0)
        panel_actions.pack_start(self.btn_panel_toggle, False, False, 0)
        panel_hdr.pack_end(panel_actions, False, False, 0)
        card_panel.pack_start(panel_hdr, False, False, 0)

        panel_grid = Gtk.Grid(column_spacing=14, row_spacing=4)
        self.lbl_drm_connector_val = self._make_meta_label("-", mono=True)
        self.lbl_drm_state_val = self._make_meta_label("-")
        self.lbl_backlight_val = self._make_meta_label("-", mono=True)
        self.lbl_panel_summary_val = self._make_meta_label("-")

        self._attach_meta_pair(panel_grid, 0, 0, "Connector", self.lbl_drm_connector_val)
        self._attach_meta_pair(panel_grid, 1, 0, "DRM", self.lbl_drm_state_val)
        self._attach_meta_pair(panel_grid, 0, 1, "Backlight", self.lbl_backlight_val)
        self._attach_meta_pair(panel_grid, 1, 1, "Panel State", self.lbl_panel_summary_val)
        card_panel.pack_start(panel_grid, False, False, 0)

        overview_box.pack_start(card_panel, False, False, 0)

        # Card 3: Compact Diagnostics
        card_diag = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        _add_class(card_diag, "sidecar-card-compact")
        self._card_diag = card_diag

        diag_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        pills_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=5)
        self.diag_pills: dict[str, tuple[Any, Any, Any]] = {}
        for key, label in (
            ("backend", "Backend"),
            ("sunshine", "Sunshine"),
            ("config", "Config"),
            ("client", "Client"),
            ("mdns", "mDNS"),
        ):
            pill, dot, lbl = self._make_pill(label, "muted")
            self.diag_pills[key] = (pill, dot, lbl)
            pills_box.pack_start(pill, False, False, 0)
        diag_row.pack_start(pills_box, False, False, 0)

        self.lbl_diag_summary = Gtk.Label(label="Checking...")
        _set_align(self.lbl_diag_summary, halign=Gtk.Align.START, valign=center)
        _add_class(self.lbl_diag_summary, "dim-label", "sidecar-meta-key")
        diag_row.pack_start(self.lbl_diag_summary, True, True, 2)

        self.btn_doctor = Gtk.Button(label="Recheck")
        self.btn_doctor.connect("clicked", lambda _w: self.run_doctor_async())
        diag_row.pack_end(self.btn_doctor, False, False, 0)

        self.btn_copy_doctor = Gtk.Button(label="Copy")
        self.btn_copy_doctor.connect("clicked", self._on_copy_doctor_clicked)
        diag_row.pack_end(self.btn_copy_doctor, False, False, 0)
        card_diag.pack_start(diag_row, False, False, 0)

        self.exp_doctor = Gtk.Expander(label="Full doctor report")
        if hasattr(self.exp_doctor, "set_expanded"):
            self.exp_doctor.set_expanded(False)
        self.exp_doctor.connect("notify::expanded", self._on_doctor_expanded)

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scrolled.set_min_content_height(180)
        if hasattr(scrolled, "set_vexpand"):
            scrolled.set_vexpand(True)
        scrolled.set_hexpand(True)
        shadow_type = getattr(Gtk, "ShadowType", None)
        if shadow_type is not None and hasattr(scrolled, "set_shadow_type"):
            scrolled.set_shadow_type(shadow_type.IN)

        self.txt_doctor = Gtk.TextView()
        self.txt_doctor.set_editable(False)
        self.txt_doctor.set_monospace(True)
        _add_class(self.txt_doctor, "sidecar-diag-log")
        if hasattr(self.txt_doctor, "set_cursor_visible"):
            self.txt_doctor.set_cursor_visible(False)
        wrap_mode = getattr(Gtk, "WrapMode", None)
        if wrap_mode is not None and hasattr(self.txt_doctor, "set_wrap_mode"):
            self.txt_doctor.set_wrap_mode(wrap_mode.WORD_CHAR)
        for margin_setter, val in (
            ("set_left_margin", 8),
            ("set_right_margin", 8),
            ("set_top_margin", 6),
            ("set_bottom_margin", 6),
        ):
            if hasattr(self.txt_doctor, margin_setter):
                getattr(self.txt_doctor, margin_setter)(val)
        self.txt_doctor.get_buffer().set_text("Running diagnostics...")

        scrolled.add(self.txt_doctor)
        self.exp_doctor.add(scrolled)
        card_diag.pack_start(self.exp_doctor, True, True, 0)
        self.doctor_scrolled = scrolled

        overview_box.pack_start(card_diag, False, True, 0)
        self._set_panel_buttons_sensitive(False, "Checking client status...")
        return overview_box

    def _build_display_tab(self) -> Any:
        Gtk = self.Gtk
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)

        # Card 1: Virtual Display
        card_disp = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        _add_class(card_disp, "sidecar-card")
        lbl_disp = Gtk.Label(label="Virtual Display")
        _set_align(lbl_disp, halign=Gtk.Align.START, xalign=0.0)
        _add_class(lbl_disp, "sidecar-section-title")
        card_disp.pack_start(lbl_disp, False, False, 0)

        grid = Gtk.Grid(column_spacing=10, row_spacing=8)
        self.cmb_backend = Gtk.ComboBoxText()
        for item in VALID_BACKENDS:
            self.cmb_backend.append_text(item)

        self.cmb_position = Gtk.ComboBoxText()
        for pos in VALID_POSITIONS:
            self.cmb_position.append_text(pos)

        self.cmb_resolution = Gtk.ComboBoxText.new_with_entry()
        for res in RESOLUTION_PRESETS:
            self.cmb_resolution.append_text(res)

        self.spn_refresh = Gtk.SpinButton.new_with_range(1, 480, 1)

        self.spn_scale = Gtk.SpinButton.new_with_range(0.5, 4.0, 0.25)
        self.spn_scale.set_digits(2)

        self._attach_form_pair(grid, 0, 0, "Backend", self.cmb_backend)
        self._attach_form_pair(grid, 1, 0, "Position", self.cmb_position)
        self._attach_form_pair(grid, 0, 1, "Resolution", self.cmb_resolution)
        self._attach_form_pair(grid, 1, 1, "Refresh (Hz)", self.spn_refresh)
        self._attach_form_pair(grid, 0, 2, "Scale", self.spn_scale)
        card_disp.pack_start(grid, False, False, 0)
        outer.pack_start(card_disp, False, False, 0)

        # Card 2: Sunshine
        card_sun = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        _add_class(card_sun, "sidecar-card")
        lbl_sun = Gtk.Label(label="Sunshine")
        _set_align(lbl_sun, halign=Gtk.Align.START, xalign=0.0)
        _add_class(lbl_sun, "sidecar-section-title")
        card_sun.pack_start(lbl_sun, False, False, 0)

        sun_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        lbl_unit = Gtk.Label(label="Service Unit")
        _set_align(lbl_unit, halign=Gtk.Align.START)
        self.ent_sunshine = Gtk.Entry()
        self.ent_sunshine.set_placeholder_text("auto, none, or systemd unit")
        self.ent_sunshine.set_hexpand(True)
        sun_row.pack_start(lbl_unit, False, False, 0)
        sun_row.pack_start(self.ent_sunshine, True, True, 0)
        card_sun.pack_start(sun_row, False, False, 0)

        action_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.btn_configure_sunshine = Gtk.Button(label="Auto-Configure Sunshine")
        self.btn_configure_sunshine.connect("clicked", self._on_configure_sunshine)
        lbl_sun_hint = Gtk.Label(label="Updates capture, hooks, and input policy in sunshine.conf")
        _set_align(lbl_sun_hint, halign=Gtk.Align.START, xalign=0.0)
        lbl_sun_hint.set_line_wrap(True)
        _add_class(lbl_sun_hint, "dim-label", "sidecar-meta-key")
        action_row.pack_start(self.btn_configure_sunshine, False, False, 0)
        action_row.pack_start(lbl_sun_hint, True, True, 0)
        card_sun.pack_start(action_row, False, False, 0)
        outer.pack_start(card_sun, False, False, 0)

        return self._wrap_scroll_page(outer)

    def _build_client_tab(self) -> Any:
        Gtk = self.Gtk
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)

        # Card 1: Client Mode
        card_mode = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        _add_class(card_mode, "sidecar-card")
        lbl_mode = Gtk.Label(label="Client Mode")
        _set_align(lbl_mode, halign=Gtk.Align.START, xalign=0.0)
        _add_class(lbl_mode, "sidecar-section-title")
        card_mode.pack_start(lbl_mode, False, False, 0)

        mode_grid = Gtk.Grid(column_spacing=10, row_spacing=8)
        self.cmb_client_mode = Gtk.ComboBoxText()
        for m in VALID_CLIENT_MODES:
            self.cmb_client_mode.append_text(m)
        self.cmb_client_mode.connect("changed", lambda _w: self._update_mode_sensitivity())
        self.ent_client_name = Gtk.Entry()
        self._attach_form_pair(mode_grid, 0, 0, "Mode", self.cmb_client_mode)
        self._attach_form_pair(mode_grid, 1, 0, "Label", self.ent_client_name)
        card_mode.pack_start(mode_grid, False, False, 0)

        self.chk_disable_input = Gtk.CheckButton(
            label="Block client input (display-only mode)"
        )
        card_mode.pack_start(self.chk_disable_input, False, False, 0)
        outer.pack_start(card_mode, False, False, 0)

        # Card 2: Mode-Specific Stack
        self.client_mode_stack = Gtk.Stack()
        if hasattr(self.client_mode_stack, "set_vhomogeneous"):
            self.client_mode_stack.set_vhomogeneous(False)

        manual_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        _add_class(manual_card, "sidecar-card-compact")
        lbl_manual = Gtk.Label(
            label="Turn on the extended display from Overview, then connect with Moonlight."
        )
        _set_align(lbl_manual, halign=Gtk.Align.START, xalign=0.0)
        lbl_manual.set_line_wrap(True)
        _add_class(lbl_manual, "dim-label")
        manual_card.pack_start(lbl_manual, False, False, 0)
        self.client_mode_stack.add_named(manual_card, "manual")

        ssh_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        _add_class(ssh_card, "sidecar-card")
        lbl_ssh = Gtk.Label(label="SSH & Systemd Client")
        _set_align(lbl_ssh, halign=Gtk.Align.START, xalign=0.0)
        _add_class(lbl_ssh, "sidecar-section-title")
        ssh_card.pack_start(lbl_ssh, False, False, 0)

        self.ssh_grid = Gtk.Grid(column_spacing=10, row_spacing=8)
        self.ent_client_host = Gtk.Entry()
        self.ent_client_host.set_placeholder_text("IP or hostname")
        self.spn_client_port = Gtk.SpinButton.new_with_range(1, 65535, 1)
        self.ent_client_user = Gtk.Entry()
        self.ent_client_service = Gtk.Entry()
        self.spn_poll = Gtk.SpinButton.new_with_range(0, 3600, 5)
        self.chk_sudo = Gtk.CheckButton(label="Passwordless sudo (sudo -n)")

        self._attach_form_pair(self.ssh_grid, 0, 0, "Host / IP", self.ent_client_host)
        self._attach_form_pair(self.ssh_grid, 1, 0, "SSH Port", self.spn_client_port)
        self._attach_form_pair(self.ssh_grid, 0, 1, "SSH User", self.ent_client_user)
        self._attach_form_pair(self.ssh_grid, 1, 1, "Service Unit", self.ent_client_service)
        self._attach_form_pair(self.ssh_grid, 0, 2, "Poll (s)", self.spn_poll)
        self.ssh_grid.attach(self.chk_sudo, 2, 2, 2, 1)
        ssh_card.pack_start(self.ssh_grid, False, False, 0)
        self.client_mode_stack.add_named(ssh_card, "ssh-systemd")

        cmd_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        _add_class(cmd_card, "sidecar-card")
        lbl_cmd = Gtk.Label(label="Custom Command Hooks")
        _set_align(lbl_cmd, halign=Gtk.Align.START, xalign=0.0)
        _add_class(lbl_cmd, "sidecar-section-title")
        cmd_card.pack_start(lbl_cmd, False, False, 0)

        self.cmd_grid = Gtk.Grid(column_spacing=10, row_spacing=8)
        self.ent_cmd_start = Gtk.Entry()
        self.ent_cmd_stop = Gtk.Entry()
        self.ent_cmd_status = Gtk.Entry()
        self._add_row(self.cmd_grid, 0, "Start", self.ent_cmd_start)
        self._add_row(self.cmd_grid, 1, "Stop", self.ent_cmd_stop)
        self._add_row(self.cmd_grid, 2, "Status", self.ent_cmd_status)
        cmd_card.pack_start(self.cmd_grid, False, False, 0)
        self.client_mode_stack.add_named(cmd_card, "command")

        outer.pack_start(self.client_mode_stack, False, False, 0)

        # Card 3: LAN Discovery (always accessible)
        scan_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        _add_class(scan_card, "sidecar-card-compact")

        scan_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.btn_scan = Gtk.Button(label="Scan LAN")
        self.btn_scan.connect("clicked", self._on_scan_clicked)
        self.lbl_scan_status = Gtk.Label(label="Scan LAN for reachable SSH clients")
        _set_align(self.lbl_scan_status, halign=Gtk.Align.START, xalign=0.0)
        _add_class(self.lbl_scan_status, "dim-label")
        scan_bar.pack_start(self.btn_scan, False, False, 0)
        scan_bar.pack_start(self.lbl_scan_status, True, True, 0)
        scan_card.pack_start(scan_bar, False, False, 0)

        self.lst_clients = Gtk.ListBox()
        self.lst_clients.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.lst_clients.connect("row-activated", self._on_client_row_selected)
        sc = Gtk.ScrolledWindow()
        sc.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        sc.set_min_content_height(96)
        shadow_type = getattr(Gtk, "ShadowType", None)
        if shadow_type is not None and hasattr(sc, "set_shadow_type"):
            sc.set_shadow_type(shadow_type.IN)
        if hasattr(sc, "set_no_show_all"):
            sc.set_no_show_all(True)
        if hasattr(sc, "set_visible"):
            sc.set_visible(False)
        sc.add(self.lst_clients)
        self.scan_scrolled = sc
        scan_card.pack_start(sc, False, False, 0)
        outer.pack_start(scan_card, False, False, 0)

        return self._wrap_scroll_page(outer)

    def _add_row(self, grid: Any, row: int, label_text: str, widget: Any) -> None:
        lbl = self.Gtk.Label(label=label_text)
        _set_align(lbl, halign=self.Gtk.Align.END)
        widget.set_hexpand(True)
        grid.attach(lbl, 0, row, 1, 1)
        grid.attach(widget, 1, row, 1, 1)

    def _attach_form_pair(
        self,
        grid: Any,
        col_pair: int,
        row: int,
        label_text: str,
        widget: Any,
    ) -> None:
        lbl = self.Gtk.Label(label=label_text)
        _set_align(lbl, halign=self.Gtk.Align.END)
        widget.set_hexpand(True)
        grid.attach(lbl, col_pair * 2, row, 1, 1)
        grid.attach(widget, col_pair * 2 + 1, row, 1, 1)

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

    def _on_doctor_expanded(self, expander: Any, _pspec: Any = None) -> None:
        expanded = bool(expander.get_expanded()) if hasattr(expander, "get_expanded") else False
        if hasattr(self._overview_box, "set_child_packing"):
            pack_start = getattr(getattr(self.Gtk, "PackType", None), "START", 0)
            self._overview_box.set_child_packing(self._card_diag, expanded, True, 0, pack_start)

    def _set_feedback(self, message: str, is_error: bool = False) -> None:
        if is_error:
            _remove_class(self.lbl_feedback, "dim-label")
            _add_class(self.lbl_feedback, "error")
        else:
            _remove_class(self.lbl_feedback, "error")
            _add_class(self.lbl_feedback, "dim-label")
        self.lbl_feedback.set_text(message)

    @staticmethod
    def _set_combo_active(combo: Any, options: tuple[str, ...], value: str) -> None:
        if value in options:
            combo.set_active(options.index(value))
        else:
            combo.set_active(0)

    def _load_form_from_config(self) -> None:
        with self._lock:
            cfg = load_config(self.controller.config_path)
            self.controller.config = cfg

        self._set_combo_active(self.cmb_backend, VALID_BACKENDS, str_field(cfg, "display_backend", "auto"))
        res_entry = self.cmb_resolution.get_child()
        res_entry.set_text(str_field(cfg, "resolution", "1920x1080"))
        self.spn_refresh.set_value(int(cfg.get("refresh_rate", 60)))
        self.spn_scale.set_value(float(cfg.get("scale", 1.0)))
        self._set_combo_active(self.cmb_position, VALID_POSITIONS, str_field(cfg, "position", "right"))
        self.ent_sunshine.set_text(str_field(cfg, "sunshine_service", "auto"))

        self._set_combo_active(
            self.cmb_client_mode,
            VALID_CLIENT_MODES,
            str_field(cfg, "client_mode", "manual"),
        )
        self.chk_disable_input.set_active(bool(cfg.get("disable_client_input", False)))
        self.ent_client_name.set_text(str_field(cfg, "client_name", "Remote Display"))
        self.ent_client_host.set_text(str_field(cfg, "client_host"))
        self.ent_client_user.set_text(str_field(cfg, "client_user"))
        self.spn_client_port.set_value(int(cfg.get("client_port", 22)))
        self.ent_client_service.set_text(str_field(cfg, "client_service", "moonlight.service"))
        self.chk_sudo.set_active(bool(cfg.get("use_sudo", True)))
        self.spn_poll.set_value(int(cfg.get("poll_interval_sec", 30)))

        self.ent_cmd_start.set_text(str_field(cfg, "client_start_cmd"))
        self.ent_cmd_stop.set_text(str_field(cfg, "client_stop_cmd"))
        self.ent_cmd_status.set_text(str_field(cfg, "client_status_cmd"))
        self._update_mode_sensitivity()

    def _update_mode_sensitivity(self) -> None:
        mode = self.cmb_client_mode.get_active_text() or "manual"
        self.ssh_grid.set_sensitive(mode == "ssh-systemd")
        self.cmd_grid.set_sensitive(mode == "command")
        if hasattr(self.client_mode_stack, "set_visible_child_name"):
            self.client_mode_stack.set_visible_child_name(mode)

    def _collect_config_from_form(self) -> dict[str, Any]:
        with self._lock:
            cfg = self.controller.config.copy()
        cfg["display_backend"] = self.cmb_backend.get_active_text() or "auto"
        cfg["resolution"] = self.cmb_resolution.get_child().get_text().strip()
        cfg["refresh_rate"] = int(self.spn_refresh.get_value())
        cfg["scale"] = round(float(self.spn_scale.get_value()), 2)
        cfg["position"] = self.cmb_position.get_active_text() or "right"
        cfg["sunshine_service"] = self.ent_sunshine.get_text().strip() or "auto"

        cfg["client_mode"] = self.cmb_client_mode.get_active_text() or "manual"
        cfg["disable_client_input"] = bool(self.chk_disable_input.get_active())
        cfg["client_name"] = self.ent_client_name.get_text().strip() or "Remote Display"
        cfg["client_host"] = self.ent_client_host.get_text().strip()
        cfg["client_user"] = self.ent_client_user.get_text().strip()
        cfg["client_port"] = int(self.spn_client_port.get_value())
        cfg["client_service"] = self.ent_client_service.get_text().strip() or "moonlight.service"
        cfg["use_sudo"] = bool(self.chk_sudo.get_active())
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
        disable_input = bool(cfg["disable_client_input"])
        if disable_input != prev_disable_input:
            self._saving = True
            self.btn_save.set_sensitive(False)
            self._set_feedback(
                f"{base_feedback}. Applying Sunshine client input policy...",
                is_error=False,
            )

            def worker() -> None:
                try:
                    ok, policy_msg = self.controller.apply_sunshine_input_policy(disable_input)
                except Exception as exc:
                    ok, policy_msg = False, str(exc)
                self.GLib.idle_add(self._finish_save_policy, base_feedback, ok, policy_msg)

            threading.Thread(target=worker, daemon=True).start()
            return

        self._set_feedback(base_feedback, is_error=False)
        if self.on_config_saved:
            self.on_config_saved()
        self.refresh_status()
        self.run_doctor_async()

    def _finish_save_policy(self, base_feedback: str, ok: bool, policy_msg: str) -> bool:
        self._saving = False
        self.btn_save.set_sensitive(True)
        self._set_feedback(f"{base_feedback}. {policy_msg}", is_error=not ok)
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
            f"Updated {conf_file} (capture = {capture}, client input = {input_label}). "
            "Restart Sunshine if currently running.",
            is_error=False,
        )
        self.run_doctor_async()

    def _on_scan_clicked(self, _widget: Any) -> None:
        self.btn_scan.set_sensitive(False)
        self.lbl_scan_status.set_text("Scanning LAN neighbors & mDNS...")
        user_hint = self.ent_client_user.get_text().strip()
        port_hint = int(self.spn_client_port.get_value())

        def worker() -> None:
            found = discover_lan_clients(ssh_user=user_hint, port=port_hint, timeout=1)
            self.GLib.idle_add(self._apply_scan_results, found)

        threading.Thread(target=worker, daemon=True).start()

    def _apply_scan_results(self, found: list[DiscoveredClient]) -> bool:
        self.btn_scan.set_sensitive(True)
        self._discovered = found
        for child in self.lst_clients.get_children():
            self.lst_clients.remove(child)

        if not found:
            self.lbl_scan_status.set_text("No reachable SSH Linux clients found on LAN.")
            if hasattr(self.scan_scrolled, "set_visible"):
                self.scan_scrolled.set_visible(False)
            return False

        self.lbl_scan_status.set_text(f"Found {len(found)} client(s). Double-click a row to select:")
        for client in found:
            tags = []
            if client.has_moonlight:
                tags.append("moonlight")
            if client.has_moonlight_unit:
                tags.append("service")
            if client.sudo_ok:
                tags.append("sudo OK")
            summary = f"{client.hostname} ({client.ssh_user}@{client.ip}) [{', '.join(tags) or 'ssh'}]"
            row = self.Gtk.ListBoxRow()
            lbl = self.Gtk.Label(label=summary)
            _set_align(lbl, halign=self.Gtk.Align.START)
            lbl.set_margin_top(4)
            lbl.set_margin_bottom(4)
            lbl.set_margin_start(6)
            row.add(lbl)
            self.lst_clients.add(row)
        self.lst_clients.show_all()
        if hasattr(self.scan_scrolled, "set_visible"):
            self.scan_scrolled.set_visible(True)
        return False

    def _on_client_row_selected(self, _listbox: Any, row: Any) -> None:
        idx = row.get_index()
        if 0 <= idx < len(self._discovered):
            c = self._discovered[idx]
            self._set_combo_active(self.cmb_client_mode, VALID_CLIENT_MODES, "ssh-systemd")
            self.ent_client_host.set_text(c.ip)
            self.ent_client_user.set_text(c.ssh_user)
            if c.hostname:
                self.ent_client_name.set_text(c.hostname)
            self._update_mode_sensitivity()
            self._set_feedback(
                f"Selected {c.hostname} ({c.ip}). Click 'Save & Apply' to persist.",
                is_error=False,
            )

    def _on_toggle_clicked(self, _widget: Any) -> None:
        if self._busy:
            return
        self._busy = True
        self.btn_toggle.set_sensitive(False)
        self.lbl_banner.set_text("Updating extended display...")

        def worker() -> None:
            try:
                with self._lock:
                    self.controller.reload_config()
                    ok, msg = self.controller.toggle_screen(verbose=False)
            except Exception as exc:
                ok, msg = False, str(exc)
            self.GLib.idle_add(self._after_toggle, ok, msg)

        threading.Thread(target=worker, daemon=True).start()

    def _after_toggle(self, ok: bool, msg: str) -> bool:
        self._busy = False
        self.btn_toggle.set_sensitive(True)
        self._set_feedback(msg if ok else f"Error: {msg}", is_error=not ok)
        self.refresh_status()
        if self.on_config_saved:
            self.on_config_saved()
        return False

    def _set_panel_buttons_sensitive(self, sensitive: bool, tooltip: str = "") -> None:
        for btn, default_tip in (
            (self.btn_panel_on, "Wake client DRM connector and backlight"),
            (self.btn_panel_off, "Power off client DRM connector and backlight"),
            (self.btn_panel_toggle, "Toggle client local panel power"),
        ):
            btn.set_sensitive(sensitive)
            _set_tooltip(btn, default_tip if sensitive else tooltip)

    def _on_panel_action_clicked(self, action: str) -> None:
        if self._panel_busy:
            return
        self._panel_busy = True
        self._set_panel_buttons_sensitive(False, "Updating client display power...")
        self._set_feedback(f"Running client panel {action}...", is_error=False)

        def worker() -> None:
            try:
                with self._lock:
                    self.controller.reload_config()
                ok, msg = self.controller.control_client_panel(action, verbose=False)
            except Exception as exc:
                ok, msg = False, str(exc)
            self.GLib.idle_add(self._after_panel_action, ok, msg)

        threading.Thread(target=worker, daemon=True).start()

    def _after_panel_action(self, ok: bool, msg: str) -> bool:
        self._panel_busy = False
        self._set_feedback(msg if ok else f"Error: {msg}", is_error=not ok)
        self._update_panel_controls(self._last_status)
        self.refresh_status()
        return False

    def _update_panel_controls(self, st: dict[str, Any]) -> None:
        mode = str(st.get("client_mode", "manual"))
        client_host = str(st.get("client_host", ""))
        online = bool(st.get("client_online", False))
        display_state = str(st.get("display_state", "unknown"))
        connector = str(st.get("drm_connector", ""))
        drm_status = str(st.get("drm_status", "unknown"))
        drm_enabled = str(st.get("drm_enabled", "unknown"))
        drm_dpms = str(st.get("drm_dpms", "unknown"))
        backlight_dev = str(st.get("backlight_device", ""))
        backlight_power = str(st.get("backlight_power", "unknown"))
        panel_is_off = st.get("panel_is_off")
        if panel_is_off is None and display_state:
            if display_state.startswith("ON"):
                panel_is_off = False
            elif display_state.startswith("OFF"):
                panel_is_off = True

        if mode != "ssh-systemd":
            self._set_pill_state(self.panel_pill, self.lbl_panel_badge, "Not Remote", "muted")
            self._set_panel_buttons_sensitive(False, "Available in ssh-systemd client mode")
            self._set_meta_value(self.lbl_drm_connector_val, "-")
            self._set_meta_value(self.lbl_drm_state_val, "Local client only")
            self._set_meta_value(self.lbl_backlight_val, "-")
            self._set_meta_value(self.lbl_panel_summary_val, display_state or "Manual")
            return

        if not client_host:
            self._set_pill_state(self.panel_pill, self.lbl_panel_badge, "Not Configured", "muted")
            self._set_panel_buttons_sensitive(False, "Set a client host in the Client tab")
            self._set_meta_value(self.lbl_drm_connector_val, "-")
            self._set_meta_value(self.lbl_drm_state_val, "Configure SSH client in Client tab")
            self._set_meta_value(self.lbl_backlight_val, "-")
            self._set_meta_value(self.lbl_panel_summary_val, "Unconfigured")
            return

        if not online:
            self._set_pill_state(self.panel_pill, self.lbl_panel_badge, "Offline", "error")
            self._set_panel_buttons_sensitive(False, "Client is offline over SSH")
            self._set_meta_value(self.lbl_drm_connector_val, "-")
            self._set_meta_value(self.lbl_drm_state_val, "SSH unreachable")
            self._set_meta_value(self.lbl_backlight_val, "-")
            self._set_meta_value(self.lbl_panel_summary_val, "Offline")
            return

        if drm_enabled == "enabled" and backlight_power not in ("0", "unknown", ""):
            badge, badge_state = "Blanked", "warn"
        elif "DRM off" in display_state and "backlight on" in display_state:
            badge, badge_state = "Blanked", "warn"
        elif panel_is_off is False:
            badge, badge_state = "Panel On", "ok"
        elif panel_is_off is True:
            badge, badge_state = "Panel Off", "muted"
        else:
            badge, badge_state = "Unknown", "muted"

        self._set_pill_state(self.panel_pill, self.lbl_panel_badge, badge, badge_state)
        if self._panel_busy:
            self._set_panel_buttons_sensitive(False, "Updating client display power...")
        else:
            self._set_panel_buttons_sensitive(True)

        conn_text = connector if connector and connector != "none" else "auto"
        drm_parts = [p for p in (drm_status, drm_enabled) if p and p != "unknown"]
        if drm_parts:
            drm_text = ", ".join(drm_parts)
            if drm_dpms and drm_dpms != "unknown":
                drm_text = f"{drm_text} (DPMS {drm_dpms})"
        else:
            drm_text = display_state or "unknown"

        if backlight_dev and backlight_dev != "none":
            if backlight_power and backlight_power != "unknown":
                bl_text = f"{backlight_dev} (power {backlight_power})"
            else:
                bl_text = backlight_dev
        elif backlight_power and backlight_power != "unknown":
            bl_text = f"power {backlight_power}"
        else:
            bl_text = "none"

        self._set_meta_value(self.lbl_drm_connector_val, conn_text)
        self._set_meta_value(self.lbl_drm_state_val, drm_text)
        self._set_meta_value(self.lbl_backlight_val, bl_text)
        self._set_meta_value(self.lbl_panel_summary_val, display_state)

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
        self.btn_toggle.set_label("Turn Off" if active else "Turn On")
        if active:
            _remove_class(self.btn_toggle, "suggested-action")
        else:
            _add_class(self.btn_toggle, "suggested-action")

        virt_spec = f"{st['virtual_output']} {st['resolution']}@{st['refresh_rate']}Hz"
        if active and st.get("moonlight_streaming"):
            self._set_pill_state(self.stream_pill, self.lbl_stream_badge, "Streaming Live", "ok")
            self.lbl_banner.set_text(f"Streaming Live ({virt_spec})")
        elif active:
            self._set_pill_state(self.stream_pill, self.lbl_stream_badge, "Virtual Active", "active")
            self.lbl_banner.set_text(f"Virtual Display Active ({virt_spec})")
        else:
            self._set_pill_state(self.stream_pill, self.lbl_stream_badge, "Inactive", "muted")
            self.lbl_banner.set_text("Extended display off")

        pos = st.get("actual_pos")
        pos_str = f" @ {pos[0]},{pos[1]}" if pos else ""
        phys = ", ".join(
            f"{p['name']} ({'On' if p['enabled'] else 'Off'})" for p in st["physical_displays"]
        ) or "none"
        captured = st.get("captured_output")
        capture_str = (
            f"{captured} ({st['sunshine_capture']})" if captured else str(st["sunshine_capture"])
        )
        virt_str = f"{virt_spec}{pos_str}" if active else "Inactive"

        self._set_meta_value(self.lbl_host_val, f"{st['host_name']} ({st['display_backend']})")
        self._set_meta_value(self.lbl_capture_val, capture_str)
        self._set_meta_value(self.lbl_virtual_val, virt_str)
        self._set_meta_value(self.lbl_physical_val, phys)

        mode = st["client_mode"]
        if mode == "manual":
            client_val = "Manual (Moonlight app)"
            service_val = "Ready" if active else "Standby"
        elif mode == "command":
            client_val = f"{st['client_name']} (command)"
            service_val = str(st["service_state"])
        elif not st["client_host"]:
            client_val = "Not configured"
            service_val = "Configure in Client tab"
        elif st["client_online"]:
            client_val = f"{st['client_name']} ({st['client_host']}) Online"
            service_val = str(st["service_state"])
        else:
            client_val = f"{st['client_name']} ({st['client_host']}) Offline"
            service_val = "SSH unreachable"

        self._set_meta_value(self.lbl_stream_client_val, client_val)
        self._set_meta_value(self.lbl_stream_service_val, service_val)

        warnings: list[str] = []
        if st.get("capture_mismatch") and captured:
            warnings.append(
                f"Sunshine is capturing '{captured}' instead of '{st['virtual_output']}'. "
                "Turn On again or reconnect Moonlight."
            )
        if st.get("target_mismatch") and st.get("exec_target"):
            warnings.append(
                f"Client unit targets '{st['exec_target']}' instead of this host ({st['host_name']})."
            )
        if warnings:
            self.lbl_stream_warning.set_text(" ".join(warnings))
            if hasattr(self.lbl_stream_warning, "set_visible"):
                self.lbl_stream_warning.set_visible(True)
            if hasattr(self.box_stream_warning, "set_visible"):
                self.box_stream_warning.set_visible(True)
        elif hasattr(self.box_stream_warning, "set_visible"):
            self.box_stream_warning.set_visible(False)

        self._update_panel_controls(st)
        return False

    def run_doctor_async(self) -> None:
        if self._doctor_running:
            return
        self._doctor_running = True
        self.btn_doctor.set_sensitive(False)
        self.lbl_diag_summary.set_text("Checking...")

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

    def _apply_doctor_result(self, report: dict[str, Any] | None, text: str) -> bool:
        if report is None:
            for key, label in (
                ("backend", "Backend"),
                ("sunshine", "Sunshine"),
                ("config", "Config"),
                ("client", "Client"),
                ("mdns", "mDNS"),
            ):
                pill, _dot, lbl = self.diag_pills[key]
                self._set_pill_state(pill, lbl, label, "error", "Doctor check failed")
            self.lbl_diag_summary.set_text("Check failed")
            return self._apply_doctor_text(text)

        backend_ok = bool(report.get("backend_available"))
        missing_tools = report.get("missing_backend_tools") or []
        backend_tip = (
            f"Backend: {report.get('active_backend')}"
            if backend_ok
            else f"Backend unavailable ({', '.join(missing_tools) or 'unsupported'})"
        )

        sun_active = bool(report.get("sunshine_active"))
        sun_cap = str(report.get("sunshine_conf_capture", "unset"))
        sun_rec = str(report.get("recommended_sunshine_capture", "automatic"))
        sun_prep = bool(report.get("sunshine_prep_configured"))
        if not sun_active:
            sun_state = "error"
            sun_tip = "Sunshine service is not running"
        elif sun_cap == sun_rec and sun_prep:
            sun_state = "ok"
            sun_tip = f"Sunshine active (capture={sun_cap})"
        else:
            sun_state = "warn"
            sun_tip = (
                f"Sunshine active with config drift "
                f"(capture={sun_cap}, recommended={sun_rec}, prep={'yes' if sun_prep else 'no'})"
            )

        cfg_ok = bool(report.get("config_valid"))
        cfg_errors = report.get("config_errors") or []
        cfg_tip = (
            f"Config valid ({report.get('config_path', '')})"
            if cfg_ok
            else "; ".join(str(e) for e in cfg_errors) or "Invalid config"
        )

        client_mode = str(report.get("client_mode", "manual"))
        cst = report.get("client_status") or {}
        if client_mode == "manual":
            client_state, client_tip = "ok", "Client mode: manual"
        elif client_mode == "ssh-systemd" and not cst:
            client_state, client_tip = "muted", "SSH client not configured"
        elif client_mode == "ssh-systemd" and not cst.get("online"):
            client_state, client_tip = "warn", "SSH client offline"
        elif report.get("client_target_valid") is False:
            client_state = "warn"
            client_tip = f"Client targets {report.get('client_exec_target')} (host mismatch)"
        elif cst.get("sudo_ok") == "no":
            client_state, client_tip = "warn", "Passwordless sudo failed on client"
        else:
            client_state, client_tip = "ok", f"Client reachable ({client_mode})"

        mdns_ok = bool(report.get("avahi_active"))
        mdns_state = "ok" if mdns_ok else "muted"
        mdns_tip = "Avahi mDNS active" if mdns_ok else "Avahi mDNS inactive (optional)"

        pill_specs = (
            ("backend", "Backend", "ok" if backend_ok else "error", backend_tip),
            ("sunshine", "Sunshine", sun_state, sun_tip),
            ("config", "Config", "ok" if cfg_ok else "error", cfg_tip),
            ("client", "Client", client_state, client_tip),
            ("mdns", "mDNS", mdns_state, mdns_tip),
        )
        issues = 0
        for key, label, state, tip in pill_specs:
            pill, _dot, lbl = self.diag_pills[key]
            self._set_pill_state(pill, lbl, label, state, tip)
            if state in ("error", "warn"):
                issues += 1

        if issues == 0:
            self.lbl_diag_summary.set_text("Ready")
        elif issues == 1:
            self.lbl_diag_summary.set_text("1 issue")
        else:
            self.lbl_diag_summary.set_text(f"{issues} issues")
        return self._apply_doctor_text(text)

    def _apply_doctor_text(self, text: str) -> bool:
        self._doctor_running = False
        self._doctor_text = text
        self.btn_doctor.set_sensitive(True)
        buf = self.txt_doctor.get_buffer()
        buf.set_text(text)
        return False

    def _on_copy_doctor_clicked(self, _widget: Any) -> None:
        text = self._doctor_text
        if not text:
            self._set_feedback("No doctor report available yet.", is_error=True)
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
            self._set_feedback("Copied doctor report to clipboard.", is_error=False)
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
