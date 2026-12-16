"""GTK3 Dashboard & Settings GUI for linux-sidecar."""

from __future__ import annotations

import html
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


def _load_gtk():
    import gi

    gi.require_version("Gtk", "3.0")
    from gi.repository import GLib, Gtk

    return Gtk, GLib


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
        self._saving = False
        self._refreshing = False
        self._doctor_running = False
        self._shown_once = False
        self._discovered: list[DiscoveredClient] = []

        if gtk_modules is not None:
            Gtk, GLib = gtk_modules
        else:
            Gtk, GLib = _load_gtk()
        self.Gtk = Gtk
        self.GLib = GLib
        configure_app_identity(GLib, Gtk)
        self._theme_proxy = sync_gtk_theme(Gtk, GLib)

        self.window = Gtk.Window(title="Linux Sidecar")
        self.window.set_default_size(860, 740)
        self.window.set_border_width(12)
        self._apply_window_icon()
        self.window.connect("delete-event", self._on_delete_event)

        self._build_ui()
        self._load_form_from_config()
        self.refresh_status()
        self.run_doctor_async()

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

                pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(svg_path), 36, 36, True)
                return image_cls.new_from_pixbuf(pixbuf)
            except Exception:
                pass
        new_from_name = getattr(image_cls, "new_from_icon_name", None)
        icon_size = getattr(getattr(self.Gtk, "IconSize", None), "DND", None)
        if callable(new_from_name) and icon_size is not None:
            return new_from_name(ICON_NAME_ACTIVE, icon_size)
        return None

    def _build_ui(self) -> None:
        Gtk = self.Gtk
        vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.window.add(vbox)

        # Header / Quick Actions
        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        vbox.pack_start(header, False, False, 0)

        header_icon = self._build_header_icon()
        if header_icon is not None:
            header.pack_start(header_icon, False, False, 0)

        title_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        self.lbl_title = Gtk.Label()
        ver = html.escape(__version__)
        self.lbl_title.set_markup(f"<b><big>Linux Sidecar</big></b>  <small>v{ver}</small>")
        self.lbl_title.set_halign(Gtk.Align.START)
        self.lbl_banner = Gtk.Label(label="Checking status...")
        self.lbl_banner.set_halign(Gtk.Align.START)
        title_box.pack_start(self.lbl_title, False, False, 0)
        title_box.pack_start(self.lbl_banner, False, False, 0)
        header.pack_start(title_box, True, True, 0)

        self.btn_refresh = Gtk.Button(label="Refresh")
        self.btn_refresh.connect("clicked", lambda _w: self.refresh_status())
        header.pack_start(self.btn_refresh, False, False, 0)

        self.btn_toggle = Gtk.Button(label="Turn On")
        self.btn_toggle.get_style_context().add_class("suggested-action")
        self.btn_toggle.connect("clicked", self._on_toggle_clicked)
        header.pack_start(self.btn_toggle, False, False, 0)

        # Tabs
        self.notebook = Gtk.Notebook()
        vbox.pack_start(self.notebook, True, True, 0)

        self.notebook.append_page(self._build_status_tab(), Gtk.Label(label="Status & Diagnostics"))
        self.notebook.append_page(self._build_display_tab(), Gtk.Label(label="Display & Sunshine"))
        self.notebook.append_page(self._build_client_tab(), Gtk.Label(label="Client & LAN Scan"))

        # Bottom save bar
        bottom = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        vbox.pack_start(bottom, False, False, 0)

        self.lbl_feedback = Gtk.Label(label="")
        self.lbl_feedback.set_halign(Gtk.Align.START)
        self.lbl_feedback.set_line_wrap(True)
        bottom.pack_start(self.lbl_feedback, True, True, 0)

        self.btn_save = Gtk.Button(label="Save & Apply")
        self.btn_save.get_style_context().add_class("suggested-action")
        self.btn_save.connect("clicked", self._on_save_clicked)
        bottom.pack_end(self.btn_save, False, False, 0)

    def _build_status_tab(self) -> Any:
        Gtk = self.Gtk
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.set_border_width(10)

        # Place Host and Client summaries side-by-side so Diagnostics gets full vertical space.
        summary_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        if hasattr(summary_row, "set_homogeneous"):
            summary_row.set_homogeneous(True)

        host_frame = Gtk.Frame(label="Host Display & Sunshine")
        self.lbl_host_info = Gtk.Label(label="Loading...")
        self.lbl_host_info.set_halign(Gtk.Align.START)
        self.lbl_host_info.set_line_wrap(True)
        self.lbl_host_info.set_margin_top(6)
        self.lbl_host_info.set_margin_bottom(6)
        self.lbl_host_info.set_margin_start(10)
        self.lbl_host_info.set_margin_end(10)
        self.lbl_host_info.set_selectable(True)
        host_frame.add(self.lbl_host_info)
        summary_row.pack_start(host_frame, True, True, 0)

        client_frame = Gtk.Frame(label="Client & Stream Verification")
        self.lbl_client_info = Gtk.Label(label="Loading...")
        self.lbl_client_info.set_halign(Gtk.Align.START)
        self.lbl_client_info.set_line_wrap(True)
        self.lbl_client_info.set_margin_top(6)
        self.lbl_client_info.set_margin_bottom(6)
        self.lbl_client_info.set_margin_start(10)
        self.lbl_client_info.set_margin_end(10)
        self.lbl_client_info.set_selectable(True)
        client_frame.add(self.lbl_client_info)
        summary_row.pack_start(client_frame, True, True, 0)
        box.pack_start(summary_row, False, False, 0)

        diag_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.btn_doctor = Gtk.Button(label="Run Full Doctor Check")
        self.btn_doctor.connect("clicked", lambda _w: self.run_doctor_async())
        diag_bar.pack_start(self.btn_doctor, False, False, 0)
        box.pack_start(diag_bar, False, False, 0)

        doctor_frame = Gtk.Frame(label="Environment Diagnostics (doctor)")
        scrolled = Gtk.ScrolledWindow()
        scrolled.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scrolled.set_min_content_height(380)
        if hasattr(scrolled, "set_vexpand"):
            scrolled.set_vexpand(True)
        scrolled.set_hexpand(True)
        shadow_type = getattr(Gtk, "ShadowType", None)
        if shadow_type is not None and hasattr(scrolled, "set_shadow_type"):
            scrolled.set_shadow_type(shadow_type.IN)

        self.txt_doctor = Gtk.TextView()
        self.txt_doctor.set_editable(False)
        self.txt_doctor.set_monospace(True)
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
        doctor_frame.add(scrolled)
        box.pack_start(doctor_frame, True, True, 0)
        self.doctor_scrolled = scrolled
        return box

    def _build_display_tab(self) -> Any:
        Gtk = self.Gtk
        grid = Gtk.Grid(column_spacing=12, row_spacing=10)
        grid.set_border_width(12)

        row = 0
        self.cmb_backend = Gtk.ComboBoxText()
        for item in VALID_BACKENDS:
            self.cmb_backend.append_text(item)
        self._add_row(grid, row, "Display Backend:", self.cmb_backend)
        row += 1

        self.cmb_resolution = Gtk.ComboBoxText.new_with_entry()
        for res in RESOLUTION_PRESETS:
            self.cmb_resolution.append_text(res)
        self._add_row(grid, row, "Resolution (WxH):", self.cmb_resolution)
        row += 1

        self.spn_refresh = Gtk.SpinButton.new_with_range(1, 480, 1)
        self._add_row(grid, row, "Refresh Rate (Hz):", self.spn_refresh)
        row += 1

        self.spn_scale = Gtk.SpinButton.new_with_range(0.5, 4.0, 0.25)
        self.spn_scale.set_digits(2)
        self._add_row(grid, row, "Display Scale:", self.spn_scale)
        row += 1

        self.cmb_position = Gtk.ComboBoxText()
        for pos in VALID_POSITIONS:
            self.cmb_position.append_text(pos)
        self._add_row(grid, row, "Position:", self.cmb_position)
        row += 1

        self.ent_sunshine = Gtk.Entry()
        self.ent_sunshine.set_placeholder_text("auto, none, or systemd unit")
        self._add_row(grid, row, "Sunshine Service:", self.ent_sunshine)
        row += 1

        btn_sun = Gtk.Button(label="Configure Sunshine Automatically (capture + prep_cmd + input)")
        btn_sun.connect("clicked", self._on_configure_sunshine)
        grid.attach(btn_sun, 1, row, 1, 1)
        return grid

    def _build_client_tab(self) -> Any:
        Gtk = self.Gtk
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        outer.set_border_width(12)

        mode_grid = Gtk.Grid(column_spacing=12, row_spacing=8)
        self.cmb_client_mode = Gtk.ComboBoxText()
        for m in VALID_CLIENT_MODES:
            self.cmb_client_mode.append_text(m)
        self.cmb_client_mode.connect("changed", lambda _w: self._update_mode_sensitivity())
        self._add_row(mode_grid, 0, "Client Mode:", self.cmb_client_mode)

        self.chk_disable_input = Gtk.CheckButton(
            label="Disable client input (display-only mode: block keyboard, mouse & gamepad)"
        )
        mode_grid.attach(self.chk_disable_input, 1, 1, 1, 1)
        outer.pack_start(mode_grid, False, False, 0)

        # LAN Discovery box
        scan_frame = Gtk.Frame(label="LAN Client Auto-Discovery")
        scan_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        scan_box.set_border_width(8)
        scan_frame.add(scan_box)

        scan_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.btn_scan = Gtk.Button(label="Scan LAN for SSH Clients")
        self.btn_scan.connect("clicked", self._on_scan_clicked)
        self.lbl_scan_status = Gtk.Label(label="Click to discover Linux clients on your network")
        self.lbl_scan_status.set_halign(Gtk.Align.START)
        scan_bar.pack_start(self.btn_scan, False, False, 0)
        scan_bar.pack_start(self.lbl_scan_status, True, True, 0)
        scan_box.pack_start(scan_bar, False, False, 0)

        self.lst_clients = Gtk.ListBox()
        self.lst_clients.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.lst_clients.connect("row-activated", self._on_client_row_selected)
        sc = Gtk.ScrolledWindow()
        sc.set_min_content_height(70)
        sc.add(self.lst_clients)
        scan_box.pack_start(sc, False, False, 0)
        outer.pack_start(scan_frame, False, False, 0)

        # SSH settings
        self.ssh_grid = Gtk.Grid(column_spacing=12, row_spacing=8)
        self.ent_client_name = Gtk.Entry()
        self.ent_client_host = Gtk.Entry()
        self.ent_client_user = Gtk.Entry()
        self.spn_client_port = Gtk.SpinButton.new_with_range(1, 65535, 1)
        self.ent_client_service = Gtk.Entry()
        self.chk_sudo = Gtk.CheckButton(label="Use passwordless sudo (sudo -n systemctl)")
        self.spn_poll = Gtk.SpinButton.new_with_range(0, 3600, 5)

        self._add_row(self.ssh_grid, 0, "Client Label:", self.ent_client_name)
        self._add_row(self.ssh_grid, 1, "Client IP / Host:", self.ent_client_host)
        self._add_row(self.ssh_grid, 2, "SSH Username:", self.ent_client_user)
        self._add_row(self.ssh_grid, 3, "SSH Port:", self.spn_client_port)
        self._add_row(self.ssh_grid, 4, "Client Unit:", self.ent_client_service)
        self.ssh_grid.attach(self.chk_sudo, 1, 5, 1, 1)
        self._add_row(self.ssh_grid, 6, "Tray Poll Interval (s):", self.spn_poll)
        outer.pack_start(self.ssh_grid, False, False, 0)

        # Custom command hooks
        self.cmd_grid = Gtk.Grid(column_spacing=12, row_spacing=8)
        self.ent_cmd_start = Gtk.Entry()
        self.ent_cmd_stop = Gtk.Entry()
        self.ent_cmd_status = Gtk.Entry()
        self._add_row(self.cmd_grid, 0, "Start Command:", self.ent_cmd_start)
        self._add_row(self.cmd_grid, 1, "Stop Command:", self.ent_cmd_stop)
        self._add_row(self.cmd_grid, 2, "Status Command:", self.ent_cmd_status)
        outer.pack_start(self.cmd_grid, False, False, 0)

        return outer

    def _add_row(self, grid: Any, row: int, label_text: str, widget: Any) -> None:
        lbl = self.Gtk.Label(label=label_text)
        lbl.set_halign(self.Gtk.Align.END)
        widget.set_hexpand(True)
        grid.attach(lbl, 0, row, 1, 1)
        grid.attach(widget, 1, row, 1, 1)

    def _set_feedback(self, message: str, is_error: bool = False) -> None:
        ctx = self.lbl_feedback.get_style_context()
        if is_error:
            ctx.add_class("error")
        elif hasattr(ctx, "remove_class"):
            ctx.remove_class("error")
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
                f"{base_feedback} — applying Sunshine client input policy...",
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
        self._set_feedback(f"{base_feedback} — {policy_msg}", is_error=not ok)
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
            summary = f"{client.hostname} ({client.ssh_user}@{client.ip})  [{', '.join(tags) or 'ssh'}]"
            row = self.Gtk.ListBoxRow()
            lbl = self.Gtk.Label(label=summary)
            lbl.set_halign(self.Gtk.Align.START)
            lbl.set_margin_top(4)
            lbl.set_margin_bottom(4)
            lbl.set_margin_start(6)
            row.add(lbl)
            self.lst_clients.add(row)
        self.lst_clients.show_all()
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
        active = st["virtual_active"]
        self.btn_toggle.set_label("Turn Off" if active else "Turn On")

        if active and st.get("moonlight_streaming"):
            self.lbl_banner.set_markup("<b>Streaming Live</b> — Virtual display &amp; client active")
        elif active:
            self.lbl_banner.set_markup("<b>Virtual Display Active</b> — Ready for Moonlight connection")
        else:
            self.lbl_banner.set_text("Inactive — Extended display is off")

        pos = st.get("actual_pos")
        pos_str = f" @ {pos[0]},{pos[1]}" if pos else ""
        phys = ", ".join(
            f"{p['name']} ({'ON' if p['enabled'] else 'OFF'})" for p in st["physical_displays"]
        ) or "none"
        virt_state = (
            f"ACTIVE {st['resolution']}@{st['refresh_rate']}Hz{pos_str}" if active else "INACTIVE"
        )
        self.lbl_host_info.set_text(
            f"Host: {st['host_name']}  |  "
            f"Backend: {st['display_backend']} (capture={st['sunshine_capture']})\n"
            f"Virtual Output: {st['virtual_output']} — {virt_state}\n"
            f"Physical Displays: {phys}"
        )

        if st["client_mode"] == "manual":
            client_text = "Mode: manual — Connect via Moonlight on a client device"
        elif st["client_mode"] == "command":
            client_text = f"Mode: command — {st['service_state']} ({st['display_state']})"
        elif not st["client_host"]:
            client_text = "Mode: ssh-systemd — Not configured (use 'Client & LAN Scan' tab)"
        elif st["client_online"]:
            client_text = (
                f"Target: {st['client_name']} ({st['client_host']})  |  SSH: ONLINE\n"
                f"Service & Stream: {st['service_state']}\n"
                f"Client Panel: {st['display_state']}"
            )
            if st.get("target_mismatch"):
                client_text += f"\nWarning: Client unit targets '{st.get('exec_target')}' (host mismatch)"
        else:
            client_text = f"Target: {st['client_name']} ({st['client_host']})  |  SSH: OFFLINE"
        self.lbl_client_info.set_text(client_text)
        return False

    def run_doctor_async(self) -> None:
        if self._doctor_running:
            return
        self._doctor_running = True
        self.btn_doctor.set_sensitive(False)

        def worker() -> None:
            try:
                with self._lock:
                    self.controller.reload_config()
                report = self.controller.run_doctor()
                text = self.controller.format_doctor_text(report)
            except Exception as exc:
                text = f"Doctor check failed: {exc}"
            self.GLib.idle_add(self._apply_doctor_text, text)

        threading.Thread(target=worker, daemon=True).start()

    def _apply_doctor_text(self, text: str) -> bool:
        self._doctor_running = False
        self.btn_doctor.set_sensitive(True)
        buf = self.txt_doctor.get_buffer()
        buf.set_text(text)
        return False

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
