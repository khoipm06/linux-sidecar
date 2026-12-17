"""GTK3 / AppIndicator3 system tray UI (supports AyatanaAppIndicator3 and AppIndicator3)."""

from __future__ import annotations

import fcntl
import shutil
import signal
import subprocess
import sys
import threading
from typing import Any

from linux_sidecar.config import save_config, validate_config
from linux_sidecar.controller import SidecarController
from linux_sidecar.icons import (
    configure_app_identity,
    notification_icon,
    tray_icon_spec,
)
from linux_sidecar.theme import sync_gtk_theme


def _load_tray_modules():
    import gi

    gi.require_version("Gtk", "3.0")
    from gi.repository import GLib, Gtk

    for namespace in ("AyatanaAppIndicator3", "AppIndicator3"):
        try:
            gi.require_version(namespace, "0.1")
            module = __import__("gi.repository", fromlist=[namespace])
            return Gtk, getattr(module, namespace), GLib
        except (ImportError, ValueError):
            continue
    raise ImportError("Neither AyatanaAppIndicator3 nor AppIndicator3 is available")


class SidecarTray:
    def __init__(self, controller: SidecarController, gi_modules: tuple[Any, Any, Any] | None = None):
        self.controller = controller
        self.lock_file = None
        self._config_lock = getattr(controller, "_lock", threading.Lock())
        self._ensure_single_instance()

        if gi_modules is not None:
            Gtk, IndicatorMod, GLib = gi_modules
        else:
            try:
                Gtk, IndicatorMod, GLib = _load_tray_modules()
            except (ImportError, ValueError) as exc:
                print(
                    "Error: GTK3 and (Ayatana)AppIndicator3 Python bindings are required for tray mode "
                    f"({exc}).\n"
                    "Install python3-gobject + libayatana-appindicator3 (or libappindicator-gtk3), "
                    "or use CLI commands.",
                    file=sys.stderr,
                )
                sys.exit(1)

        self.Gtk = Gtk
        self.IndicatorMod = IndicatorMod
        self.GLib = GLib
        configure_app_identity(GLib, Gtk)
        self._theme_proxy = sync_gtk_theme(Gtk, GLib)

        self.indicator = IndicatorMod.Indicator.new(
            "linux_sidecar_tray",
            tray_icon_spec(active=False),
            IndicatorMod.IndicatorCategory.APPLICATION_STATUS,
        )
        self.indicator.set_status(IndicatorMod.IndicatorStatus.ACTIVE)
        self.indicator.set_title("Linux Sidecar")

        self.is_busy = False
        self.is_refreshing = False
        self._panel_action = "toggle"
        self._window: Any = None
        self._poll_timer_id: int | None = None
        self._poll_interval: int = self._parse_poll_interval(self.controller.config)
        self.build_menu()
        self.refresh_status(send_notification=False)

        if self._poll_interval > 0:
            self._poll_timer_id = self.GLib.timeout_add_seconds(self._poll_interval, self._on_timer)

    @staticmethod
    def _parse_poll_interval(cfg: dict[str, Any]) -> int:
        raw_interval = cfg.get("poll_interval_sec", 30)
        try:
            interval = 30 if isinstance(raw_interval, bool) else int(raw_interval)
            return max(0, interval)
        except (TypeError, ValueError):
            return 30

    def _sync_poll_timer(self, cfg: dict[str, Any]) -> None:
        new_interval = self._parse_poll_interval(cfg)
        if new_interval == self._poll_interval:
            return
        if self._poll_timer_id is not None:
            source_remove = getattr(self.GLib, "source_remove", None)
            if source_remove is not None:
                source_remove(self._poll_timer_id)
            self._poll_timer_id = None
        self._poll_interval = new_interval
        if new_interval > 0:
            self._poll_timer_id = self.GLib.timeout_add_seconds(new_interval, self._on_timer)

    def _ensure_single_instance(self) -> None:
        lock_dir = self.controller.config_path.parent
        lock_dir.mkdir(parents=True, exist_ok=True)
        lock_path = lock_dir / "tray.lock"
        try:
            self.lock_file = open(lock_path, "w", encoding="utf-8")
            fcntl.flock(self.lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            print("linux-sidecar tray is already running.")
            sys.exit(0)

    def build_menu(self) -> None:
        menu = self.Gtk.Menu()

        self.item_header = self.Gtk.MenuItem(label="Linux Sidecar")
        self.item_header.set_sensitive(False)
        menu.append(self.item_header)
        menu.append(self.Gtk.SeparatorMenuItem())

        self.item_toggle = self.Gtk.MenuItem(label="Toggle Extended Display")
        self.item_toggle.connect("activate", self._on_toggle_clicked)
        menu.append(self.item_toggle)
        menu.append(self.Gtk.SeparatorMenuItem())

        self.item_host = self.Gtk.MenuItem(label="Host: checking...")
        self.item_host.set_sensitive(False)
        menu.append(self.item_host)

        self.item_client = self.Gtk.MenuItem(label="Client: checking...")
        self.item_client.set_sensitive(False)
        menu.append(self.item_client)

        self.item_panel_toggle = self.Gtk.MenuItem(label="Client Panel (DRM): Toggle")
        self.item_panel_toggle.set_sensitive(False)
        self.item_panel_toggle.connect("activate", self._on_panel_toggle_clicked)
        menu.append(self.item_panel_toggle)
        menu.append(self.Gtk.SeparatorMenuItem())

        self.item_refresh = self.Gtk.MenuItem(label="Refresh Status")
        self.item_refresh.connect("activate", lambda _w: self.refresh_status(send_notification=True))
        menu.append(self.item_refresh)

        self.item_gui = self.Gtk.MenuItem(label="Open Dashboard & Settings...")
        self.item_gui.connect("activate", self._on_gui_clicked)
        menu.append(self.item_gui)

        self.item_config = self.Gtk.MenuItem(label="Open Config File")
        self.item_config.connect("activate", self._on_config_clicked)
        menu.append(self.item_config)
        menu.append(self.Gtk.SeparatorMenuItem())

        self.item_quit = self.Gtk.MenuItem(label="Quit")
        self.item_quit.connect("activate", lambda _w: self.Gtk.main_quit())
        menu.append(self.item_quit)

        menu.show_all()
        self.indicator.set_menu(menu)

    def _on_toggle_clicked(self, _widget: Any) -> None:
        if self.is_busy:
            return
        self.is_busy = True

        self.item_toggle.set_label("Updating extended display...")
        self.indicator.set_icon_full("network-transmit-receive", "Updating extended display")

        def worker() -> None:
            try:
                with self._config_lock:
                    self.controller.reload_config()
                    was_active = self.controller.is_active()
                    title_action = "Disabled" if was_active else "Enabled"
                    if was_active:
                        success, msg = self.controller.stop_screen(verbose=False)
                        icon = notification_icon(active=False) if success else "dialog-error"
                    else:
                        success, msg = self.controller.start_screen(verbose=False)
                        icon = notification_icon(active=True) if success else "dialog-error"
            except Exception as exc:
                success = False
                title_action = "Error"
                msg = str(exc) or "Unexpected error while toggling display."
                icon = "dialog-error"
            finally:
                self.GLib.idle_add(self._after_toggle)

            self.controller.notify(
                f"Linux Sidecar: {title_action}" if success else "Linux Sidecar: Error",
                msg,
                icon=icon,
                urgency="normal" if success else "critical",
            )

        threading.Thread(target=worker, daemon=True).start()

    def _on_panel_toggle_clicked(self, _widget: Any) -> None:
        if self.is_busy:
            return
        self.is_busy = True
        action = self._panel_action
        self.item_panel_toggle.set_label("Client Panel (DRM): Updating...")
        self.item_panel_toggle.set_sensitive(False)

        def worker() -> None:
            try:
                with self._config_lock:
                    self.controller.reload_config()
                    success, msg = self.controller.control_client_panel(action, verbose=False)
            except Exception as exc:
                success = False
                msg = str(exc) or "Unexpected error toggling client panel."
            finally:
                self.GLib.idle_add(self._after_toggle)

            self.controller.notify(
                "Linux Sidecar: Client Panel" if success else "Linux Sidecar: Panel Error",
                msg,
                icon=notification_icon(active=True) if success else "dialog-error",
                urgency="normal" if success else "critical",
            )

        threading.Thread(target=worker, daemon=True).start()

    def _after_toggle(self) -> bool:
        self.is_busy = False
        self.refresh_status(send_notification=False)
        return False

    def refresh_status(self, send_notification: bool = False) -> None:
        if self.is_busy or self.is_refreshing:
            return
        self.is_refreshing = True

        def worker() -> None:
            cfg: dict[str, Any] | None = None
            st: dict[str, Any] | None = None
            err_msg: str | None = None
            try:
                with self._config_lock:
                    cfg = self.controller.reload_config().copy()
                errors = validate_config(cfg, require_client=False)
                if errors:
                    err_msg = errors[0]
                else:
                    st = self.controller.get_status()
            except Exception as exc:
                err_msg = str(exc) or "Status check failed."

            if err_msg is not None:
                self.GLib.idle_add(self._apply_error, err_msg, send_notification)
            elif st is not None and cfg is not None:
                self.GLib.idle_add(self._sync_and_apply_status, cfg, st, send_notification)
            else:
                self.GLib.idle_add(self._clear_refreshing)

        threading.Thread(target=worker, daemon=True).start()

    def _clear_refreshing(self) -> bool:
        self.is_refreshing = False
        return False

    def _sync_and_apply_status(
        self,
        cfg: dict[str, Any],
        st: dict[str, Any],
        send_notification: bool,
    ) -> bool:
        self.is_refreshing = False
        self._sync_poll_timer(cfg)
        return self._apply_status(st, send_notification)

    def _apply_error(self, err_msg: str, send_notification: bool) -> bool:
        self.is_refreshing = False
        if self.is_busy:
            return False
        self.indicator.set_icon_full("dialog-warning", "Linux Sidecar configuration error")
        self.item_header.set_label("Linux Sidecar: Config Error")
        self.item_client.set_label(f"Error: {err_msg}")
        if send_notification:
            self.controller.notify("Linux Sidecar: Error", err_msg, icon="dialog-error", urgency="critical")
        return False

    def _apply_status(self, st: dict[str, Any], send_notification: bool) -> bool:
        if self.is_busy:
            return False

        active = st["virtual_active"]
        if active:
            self.indicator.set_icon_full(tray_icon_spec(active=True), "Extended display active")
            self.item_header.set_label("Extended Display: Active")
            self.item_toggle.set_label("Turn Off Extended Display")
            res_info = f"{st['resolution']}@{st['refresh_rate']}Hz"
            self.item_host.set_label(f"Host ({st['host_name']}): {st['virtual_output']} ({res_info})")
        else:
            self.indicator.set_icon_full(tray_icon_spec(active=False), "Extended display inactive")
            self.item_header.set_label("Extended Display: Inactive")
            self.item_toggle.set_label("Turn On Extended Display")
            self.item_host.set_label(f"Host ({st['host_name']} | {st['display_backend']}): Off")

        if st["client_mode"] == "manual":
            self.item_client.set_label("Client: Moonlight (connect from any device)")
            self.item_panel_toggle.set_label("Client Panel (DRM): Unavailable (manual mode)")
            self.item_panel_toggle.set_sensitive(False)
        elif st["client_mode"] == "command":
            self.item_client.set_label(f"{st['client_name']}: {st['service_state']}")
            self.item_panel_toggle.set_label("Client Panel (DRM): Unavailable (command mode)")
            self.item_panel_toggle.set_sensitive(False)
        elif not st["client_host"]:
            self.item_client.set_label("Client: Not configured")
            self.item_panel_toggle.set_label("Client Panel (DRM): Not configured")
            self.item_panel_toggle.set_sensitive(False)
        elif st["client_online"]:
            label = (
                f"{st['client_name']} ({st['client_host']}): "
                f"{st['service_state']} | {st['display_state']}"
            )
            if st.get("target_mismatch"):
                label += f" [target mismatch: {st.get('exec_target')}]"
            self.item_client.set_label(label)
            panel_off = st.get("panel_is_off")
            raw_svc = str(st.get("raw_service_state", ""))
            stream_live = bool(
                st.get("moonlight_streaming")
                or raw_svc in ("active", "activating")
                or str(st.get("service_state", "")).startswith("active")
            )
            if stream_live:
                if panel_off is True:
                    self._panel_action = "on"
                    self.item_panel_toggle.set_label("Client Panel (DRM): Wake Panel")
                    self.item_panel_toggle.set_sensitive(True)
                else:
                    self._panel_action = "on"
                    self.item_panel_toggle.set_label("Client Panel (DRM): On (Streaming)")
                    self.item_panel_toggle.set_sensitive(False)
            elif panel_off is True:
                self._panel_action = "toggle"
                self.item_panel_toggle.set_label("Client Panel (DRM): Turn On")
                self.item_panel_toggle.set_sensitive(True)
            elif panel_off is False:
                self._panel_action = "toggle"
                self.item_panel_toggle.set_label("Client Panel (DRM): Turn Off")
                self.item_panel_toggle.set_sensitive(True)
            else:
                self._panel_action = "toggle"
                self.item_panel_toggle.set_label("Client Panel (DRM): Toggle")
                self.item_panel_toggle.set_sensitive(True)
        else:
            self.item_client.set_label(f"{st['client_name']} ({st['client_host']}): Offline")
            self.item_panel_toggle.set_label("Client Panel (DRM): Offline")
            self.item_panel_toggle.set_sensitive(False)

        if send_notification:
            state_str = "ACTIVE" if active else "INACTIVE"
            if st["client_mode"] == "manual":
                client_str = "manual"
            else:
                client_str = "Online" if st["client_online"] else "Offline"
            self.controller.notify(
                "Linux Sidecar Status",
                f"Display: {state_str} | {st['client_name']}: {client_str}",
                icon=notification_icon(active=active),
            )
        return False

    def _on_gui_clicked(self, _widget: Any) -> None:
        from linux_sidecar.gui import SidecarWindow

        if self._window is None:
            self._window = SidecarWindow(
                self.controller,
                on_config_saved=lambda: self.refresh_status(send_notification=False),
                standalone=False,
                gtk_modules=(self.Gtk, self.GLib),
            )
        self._window.present()

    def _on_config_clicked(self, _widget: Any) -> None:
        try:
            with self._config_lock:
                if not self.controller.config_path.exists():
                    save_config(self.controller.config_path, self.controller.config)
        except OSError:
            return
        if shutil.which("xdg-open"):
            try:
                subprocess.Popen(["xdg-open", str(self.controller.config_path)], start_new_session=True)
            except OSError:
                pass

    def _on_timer(self) -> bool:
        self.refresh_status(send_notification=False)
        return True

    def run(self) -> None:
        signal.signal(signal.SIGINT, signal.SIG_DFL)
        signal.signal(signal.SIGTERM, signal.SIG_DFL)
        self.Gtk.main()
