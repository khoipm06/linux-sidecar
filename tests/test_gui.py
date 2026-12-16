import json
import pathlib
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))

from linux_sidecar.controller import SidecarController
from linux_sidecar.discover import DiscoveredClient
from linux_sidecar.gui import SidecarWindow


class _FakeStyleContext:
    def __init__(self) -> None:
        self.classes: set[str] = set()

    def add_class(self, cls: str) -> None:
        self.classes.add(cls)

    def remove_class(self, cls: str) -> None:
        self.classes.discard(cls)


class _FakeBuffer:
    def __init__(self) -> None:
        self.text = ""

    def set_text(self, text: str) -> None:
        self.text = text


class _FakeWidget:
    def __init__(self, **_kwargs: object) -> None:
        self.label = str(_kwargs.get("label", ""))
        self.text = self.label
        self.sensitive = True
        self.visible = True
        self.no_show_all = False
        self.expanded = False
        self.tooltip: str | None = None
        self.min_content_height = 0
        self.style_context = _FakeStyleContext()
        self.children: list[object] = []
        self.callbacks: dict[str, object] = {}
        self.packing: dict[object, tuple[bool, bool, int, object]] = {}
        self.center_widget: object = None

    def set_default_size(self, *_args: int) -> None:
        pass

    def set_border_width(self, *_args: int) -> None:
        pass

    def set_icon_name(self, *_args: str) -> None:
        pass

    def add(self, w: object) -> None:
        self.children.append(w)

    def remove(self, w: object) -> None:
        if w in self.children:
            self.children.remove(w)

    def get_children(self) -> list[object]:
        return list(self.children)

    def pack_start(self, child: object, expand: bool = False, fill: bool = False, padding: int = 0) -> None:
        self.children.append(child)
        self.packing[child] = (expand, fill, padding, 0)

    def pack_end(self, child: object, expand: bool = False, fill: bool = False, padding: int = 0) -> None:
        self.children.append(child)
        self.packing[child] = (expand, fill, padding, 1)

    def set_child_packing(
        self,
        child: object,
        expand: bool,
        fill: bool,
        padding: int,
        pack_type: object,
    ) -> None:
        self.packing[child] = (expand, fill, padding, pack_type)

    def set_center_widget(self, w: object) -> None:
        self.center_widget = w

    def attach(self, *_args: object) -> None:
        pass

    def append_page(self, *_args: object) -> None:
        pass

    def connect(self, sig: str, cb: object) -> None:
        self.callbacks[sig] = cb

    def get_style_context(self) -> _FakeStyleContext:
        return self.style_context

    def set_markup(self, text: str) -> None:
        self.text = text

    def set_text(self, text: str) -> None:
        self.text = text

    def get_text(self) -> str:
        return self.text

    def set_label(self, label: str) -> None:
        self.label = label

    def set_halign(self, *_args: object) -> None:
        pass

    def set_valign(self, *_args: object) -> None:
        pass

    def set_xalign(self, *_args: float) -> None:
        pass

    def set_line_wrap(self, *_args: bool) -> None:
        pass

    def set_margin_top(self, *_args: int) -> None:
        pass

    def set_margin_bottom(self, *_args: int) -> None:
        pass

    def set_margin_start(self, *_args: int) -> None:
        pass

    def set_margin_end(self, *_args: int) -> None:
        pass

    def set_selectable(self, *_args: bool) -> None:
        pass

    def set_editable(self, *_args: bool) -> None:
        pass

    def set_monospace(self, *_args: bool) -> None:
        pass

    def set_policy(self, *_args: object) -> None:
        pass

    def set_min_content_height(self, height: int) -> None:
        self.min_content_height = height

    def set_hexpand(self, *_args: bool) -> None:
        pass

    def set_vexpand(self, *_args: bool) -> None:
        pass

    def set_sensitive(self, val: bool) -> None:
        self.sensitive = val

    def set_visible(self, val: bool) -> None:
        self.visible = val

    def get_visible(self) -> bool:
        return self.visible

    def set_no_show_all(self, val: bool) -> None:
        self.no_show_all = val

    def set_expanded(self, val: bool) -> None:
        self.expanded = val

    def get_expanded(self) -> bool:
        return self.expanded

    def set_tooltip_text(self, text: str | None) -> None:
        self.tooltip = text

    def set_placeholder_text(self, *_args: str) -> None:
        pass

    def set_selection_mode(self, *_args: object) -> None:
        pass

    def show_all(self) -> None:
        pass

    def present(self) -> None:
        pass

    def hide(self) -> None:
        self.visible = False


class _FakeStack(_FakeWidget):
    def __init__(self, **kwargs: object) -> None:
        super().__init__(**kwargs)
        self.pages: dict[str, object] = {}
        self.visible_child_name: str | None = None

    def set_transition_type(self, *_args: object) -> None:
        pass

    def set_transition_duration(self, *_args: int) -> None:
        pass

    def set_vhomogeneous(self, *_args: bool) -> None:
        pass

    def add_titled(self, child: object, name: str, _title: str) -> None:
        self.pages[name] = child
        if self.visible_child_name is None:
            self.visible_child_name = name

    def add_named(self, child: object, name: str) -> None:
        self.pages[name] = child
        if self.visible_child_name is None:
            self.visible_child_name = name

    def set_visible_child_name(self, name: str) -> None:
        self.visible_child_name = name
        cb = self.callbacks.get("notify::visible-child-name")
        if callable(cb):
            cb(self, None)

    def get_visible_child_name(self) -> str | None:
        return self.visible_child_name


class _FakeStackSwitcher(_FakeWidget):
    def __init__(self, **kwargs: object) -> None:
        super().__init__(**kwargs)
        self.stack: object = None

    def set_stack(self, stack: object) -> None:
        self.stack = stack


class _FakeCombo(_FakeWidget):
    def __init__(self) -> None:
        super().__init__()
        self.items: list[str] = []
        self.active_idx = 0
        self.entry = _FakeWidget()

    @classmethod
    def new_with_entry(cls) -> "_FakeCombo":
        return cls()

    def append_text(self, text: str) -> None:
        self.items.append(text)

    def set_active(self, idx: int) -> None:
        self.active_idx = idx

    def get_active_text(self) -> str | None:
        if 0 <= self.active_idx < len(self.items):
            return self.items[self.active_idx]
        return None

    def get_child(self) -> _FakeWidget:
        return self.entry


class _FakeSpin(_FakeWidget):
    def __init__(self) -> None:
        super().__init__()
        self.val = 0.0

    @classmethod
    def new_with_range(cls, *_args: float) -> "_FakeSpin":
        return cls()

    def set_digits(self, *_args: int) -> None:
        pass

    def set_value(self, val: float) -> None:
        self.val = float(val)

    def get_value(self) -> float:
        return self.val


class _FakeCheck(_FakeWidget):
    def __init__(self, label: str = "") -> None:
        super().__init__(label=label)
        self.active = False

    def set_active(self, val: bool) -> None:
        self.active = val

    def get_active(self) -> bool:
        return self.active


class _FakeListBoxRow(_FakeWidget):
    def __init__(self, idx: int = 0) -> None:
        super().__init__()
        self._idx = idx

    def get_index(self) -> int:
        return self._idx


class _FakeTextView(_FakeWidget):
    def __init__(self) -> None:
        super().__init__()
        self._buf = _FakeBuffer()

    def get_buffer(self) -> _FakeBuffer:
        return self._buf


class _FakeGtk:
    class Orientation:
        VERTICAL = 0
        HORIZONTAL = 1

    class Align:
        START = 0
        END = 1
        CENTER = 2
        FILL = 3

    class PolicyType:
        AUTOMATIC = 0
        NEVER = 1

    class SelectionMode:
        SINGLE = 0

    class StackTransitionType:
        CROSSFADE = 1

    class PackType:
        START = 0
        END = 1

    Window = _FakeWidget
    Box = _FakeWidget
    Label = _FakeWidget
    Button = _FakeWidget
    Stack = _FakeStack
    StackSwitcher = _FakeStackSwitcher
    Expander = _FakeWidget
    Separator = _FakeWidget
    Notebook = _FakeWidget
    Frame = _FakeWidget
    Grid = _FakeWidget
    Entry = _FakeWidget
    ListBox = _FakeWidget
    ListBoxRow = _FakeListBoxRow
    ScrolledWindow = _FakeWidget
    ComboBoxText = _FakeCombo
    SpinButton = _FakeSpin
    CheckButton = _FakeCheck
    TextView = _FakeTextView

    @staticmethod
    def main_quit() -> None:
        pass


class _FakeGLib:
    @staticmethod
    def idle_add(fn: object, *args: object) -> int:
        fn(*args)
        return 0


def _sample_doctor(cfg_path: pathlib.Path, **overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "os": "Linux-test",
        "python": "3.12.0",
        "hostname": "host",
        "local_ips": ["192.0.2.10"],
        "session_type": "wayland",
        "desktop": "KDE",
        "detected_backend": "kde-wayland",
        "active_backend": "kde-wayland",
        "backend_available": True,
        "missing_backend_tools": [],
        "recommended_sunshine_capture": "kwin",
        "sunshine_unit": "sunshine.service",
        "sunshine_binary": "/usr/bin/sunshine",
        "sunshine_active": True,
        "sunshine_conf_path": str(cfg_path.parent / "sunshine.conf"),
        "sunshine_conf_capture": "kwin",
        "sunshine_prep_configured": True,
        "sunshine_input_state": "enabled",
        "disable_client_input": False,
        "sunshine_paired_devices": [],
        "avahi_active": True,
        "tray_binding": "AppIndicator3",
        "notify_send": True,
        "config_path": str(cfg_path),
        "config_valid": True,
        "config_errors": [],
        "client_mode": "manual",
        "client_status": {},
        "client_exec_target": "",
        "client_target_valid": None,
    }
    base.update(overrides)
    return base


def _sample_status(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "host_name": "host",
        "display_backend": "kde-wayland",
        "sunshine_capture": "kwin",
        "virtual_output": "Virtual-1",
        "virtual_active": True,
        "captured_output": "Virtual-1",
        "capture_mismatch": False,
        "resolution": "1920x1080",
        "actual_pos": [1920, 0],
        "refresh_rate": 60,
        "physical_displays": [{"name": "DP-1", "enabled": True}],
        "client_mode": "ssh-systemd",
        "client_name": "Client",
        "client_host": "192.0.2.50",
        "client_online": True,
        "moonlight_streaming": True,
        "service_state": "active (streaming, 3 sockets)",
        "display_state": "ON (bl0, DRM enabled)",
        "drm_connector": "card1-eDP-1",
        "drm_status": "connected",
        "drm_enabled": "enabled",
        "drm_dpms": "On",
        "backlight_device": "acpi_video0",
        "backlight_power": "0",
        "panel_is_off": False,
        "target_mismatch": False,
        "exec_target": "host",
    }
    base.update(overrides)
    return base


class GuiTests(unittest.TestCase):
    def test_gui_form_save_and_client_selection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = pathlib.Path(tmp) / "config.json"
            cfg_path.write_text(json.dumps({"poll_interval_sec": 0}), encoding="utf-8")
            ctrl = SidecarController(config_path=cfg_path)
            saved_calls: list[int] = []

            with (
                patch.object(ctrl, "get_status", return_value=_sample_status()),
                patch.object(ctrl, "run_doctor", return_value=_sample_doctor(cfg_path)),
            ):
                win = SidecarWindow(
                    ctrl,
                    on_config_saved=lambda: saved_calls.append(1),
                    standalone=False,
                    gtk_modules=(_FakeGtk, _FakeGLib),
                )
                for _ in range(50):
                    if "Streaming Live" in win.lbl_banner.text:
                        break
                    threading.Event().wait(0.01)
                self.assertIn("Streaming Live", win.lbl_banner.text)
                self.assertEqual(win.lbl_stream_badge.text, "Streaming Live")
                self.assertFalse(win.btn_save.get_visible())

                # Switching stack pages shows Save & Apply only on settings pages.
                win.stack.set_visible_child_name("display")
                self.assertTrue(win.btn_save.get_visible())
                win.stack.set_visible_child_name("client")
                self.assertTrue(win.btn_save.get_visible())
                win.stack.set_visible_child_name("overview")
                self.assertFalse(win.btn_save.get_visible())

                # Diagnostics card stays collapsed by default with compact scrolled report.
                self.assertFalse(win.exp_doctor.get_expanded())
                self.assertLessEqual(win.doctor_scrolled.min_content_height, 220)
                self.assertFalse(win.scan_scrolled.get_visible())

                client = DiscoveredClient(
                    ip="192.0.2.50",
                    hostname="spare-client",
                    ssh_user="alice",
                    has_moonlight=True,
                    has_client_conf=True,
                    has_moonlight_unit=True,
                    sudo_ok=True,
                )
                win._apply_scan_results([client])
                self.assertTrue(win.scan_scrolled.get_visible())
                win._on_client_row_selected(win.lst_clients, _FakeListBoxRow(0))
                self.assertEqual(win.ent_client_host.get_text(), "192.0.2.50")
                self.assertEqual(win.ent_client_user.get_text(), "alice")
                self.assertEqual(win.client_mode_stack.get_visible_child_name(), "ssh-systemd")

                win._on_save_clicked(None)
                saved = json.loads(cfg_path.read_text(encoding="utf-8"))
                self.assertEqual(saved["client_mode"], "ssh-systemd")
                self.assertEqual(saved["client_host"], "192.0.2.50")
                self.assertEqual(len(saved_calls), 1)

                # Wait for doctor check (initial or post-save) to complete and populate pills.
                for _ in range(100):
                    if (
                        not win._doctor_running
                        and "=== linux-sidecar doctor ===" in win.txt_doctor.get_buffer().text
                    ):
                        break
                    threading.Event().wait(0.01)
                self.assertFalse(win._doctor_running)
                self.assertIn("=== linux-sidecar doctor ===", win.txt_doctor.get_buffer().text)
                self.assertEqual(win.lbl_diag_summary.text, "Ready")
                for key in ("backend", "sunshine", "config", "client", "mdns"):
                    pill, _dot, _lbl = win.diag_pills[key]
                    self.assertIn("state-ok", pill.get_style_context().classes)

                # Toggle display-only client input blocking and verify async Sunshine sync is triggered.
                with patch.object(
                    ctrl,
                    "apply_sunshine_input_policy",
                    return_value=(True, "Sunshine input disabled."),
                ) as mock_policy:
                    win.chk_disable_input.set_active(True)
                    win._on_save_clicked(None)
                    for _ in range(100):
                        if not win._saving:
                            break
                        threading.Event().wait(0.01)
                    self.assertFalse(win._saving)
                    self.assertTrue(win.btn_save.sensitive)
                    mock_policy.assert_called_once_with(True)
                    self.assertIn("Sunshine input disabled.", win.lbl_feedback.get_text())
                    saved2 = json.loads(cfg_path.read_text(encoding="utf-8"))
                    self.assertTrue(saved2["disable_client_input"])

                # Unwritable sunshine.conf reports clean error feedback instead of raising.
                with patch(
                    "linux_sidecar.gui.configure_sunshine_conf",
                    side_effect=PermissionError("read-only"),
                ):
                    win._on_configure_sunshine(None)
                    self.assertIn("error", win.lbl_feedback.get_style_context().classes)
                    self.assertIn("read-only", win.lbl_feedback.get_text())

                # Invalid config feedback uses semantic CSS class instead of unescaped Pango markup.
                win.cmb_resolution.get_child().set_text("<bad>&")
                win._on_save_clicked(None)
                self.assertIn("error", win.lbl_feedback.get_style_context().classes)
                self.assertIn("<bad>&", win.lbl_feedback.get_text())

    def test_gui_client_panel_drm_controls_and_states(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = pathlib.Path(tmp) / "config.json"
            cfg_path.write_text(
                json.dumps({"client_mode": "ssh-systemd", "client_host": "192.0.2.50"}),
                encoding="utf-8",
            )
            ctrl = SidecarController(config_path=cfg_path)
            with (
                patch.object(ctrl, "get_status", return_value=_sample_status()),
                patch.object(
                    ctrl,
                    "run_doctor",
                    return_value=_sample_doctor(cfg_path, sunshine_active=False, avahi_active=False),
                ),
            ):
                win = SidecarWindow(ctrl, standalone=False, gtk_modules=(_FakeGtk, _FakeGLib))
                for _ in range(50):
                    if win.lbl_drm_connector_val.text == "card1-eDP-1":
                        break
                    threading.Event().wait(0.01)

                self.assertEqual(win.lbl_panel_badge.text, "Panel On")
                self.assertIn("state-ok", win.panel_pill.get_style_context().classes)
                self.assertEqual(win.lbl_drm_connector_val.text, "card1-eDP-1")
                self.assertIn("connected, enabled", win.lbl_drm_state_val.text)
                self.assertIn("acpi_video0 (power 0)", win.lbl_backlight_val.text)
                # Panel On stays enabled even when reported ON (allows manual unblank recovery).
                self.assertTrue(win.btn_panel_on.sensitive)
                self.assertTrue(win.btn_panel_off.sensitive)
                self.assertTrue(win.btn_panel_toggle.sensitive)

                # Doctor pills reflect Sunshine stopped (error) and mDNS inactive (muted).
                for _ in range(50):
                    if not win._doctor_running:
                        break
                    threading.Event().wait(0.01)
                self.assertFalse(win._doctor_running)
                self.assertEqual(win.lbl_diag_summary.text, "1 issue")
                self.assertIn("state-error", win.diag_pills["sunshine"][0].get_style_context().classes)
                self.assertEqual(
                    win.diag_pills["mdns"][0].get_style_context().classes & {"state-ok", "state-error"},
                    set(),
                )

                # Trigger independent DRM panel actions without calling toggle_screen.
                with (
                    patch.object(
                        ctrl,
                        "control_client_panel",
                        return_value=(True, "state=off"),
                    ) as mock_panel,
                    patch.object(ctrl, "toggle_screen") as mock_toggle,
                ):
                    win.btn_panel_off.callbacks["clicked"](win.btn_panel_off)
                    for _ in range(50):
                        if not win._panel_busy:
                            break
                        threading.Event().wait(0.01)
                    mock_panel.assert_called_once_with("off", verbose=False)
                    mock_toggle.assert_not_called()
                    self.assertIn("state=off", win.lbl_feedback.get_text())

                # Offline client disables all panel buttons cleanly with a tooltip.
                win._apply_status(_sample_status(client_online=False))
                self.assertEqual(win.lbl_panel_badge.text, "Offline")
                self.assertIn("state-error", win.panel_pill.get_style_context().classes)
                self.assertFalse(win.btn_panel_on.sensitive)
                self.assertFalse(win.btn_panel_off.sensitive)
                self.assertFalse(win.btn_panel_toggle.sensitive)
                self.assertIn("offline", (win.btn_panel_on.tooltip or "").lower())

                # Manual mode shows Not Remote and keeps panel buttons disabled.
                win._apply_status(_sample_status(client_mode="manual", client_host=""))
                self.assertEqual(win.lbl_panel_badge.text, "Not Remote")
                self.assertFalse(win.btn_panel_toggle.sensitive)

    def test_gui_save_does_not_block_on_slow_doctor(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = pathlib.Path(tmp) / "config.json"
            cfg_path.write_text(json.dumps({"poll_interval_sec": 0}), encoding="utf-8")
            ctrl = SidecarController(config_path=cfg_path)
            doctor_entered = threading.Event()
            release_doctor = threading.Event()

            def slow_doctor() -> dict[str, object]:
                doctor_entered.set()
                release_doctor.wait(timeout=3.0)
                return _sample_doctor(
                    cfg_path,
                    sunshine_unit=None,
                    sunshine_binary=None,
                    sunshine_active=False,
                    sunshine_conf_capture="unset",
                    sunshine_prep_configured=False,
                    avahi_active=False,
                    tray_binding="none",
                    notify_send=False,
                )

            with (
                patch.object(
                    ctrl,
                    "get_status",
                    return_value=_sample_status(
                        virtual_active=False,
                        actual_pos=None,
                        physical_displays=[],
                        client_mode="manual",
                        client_name="Remote",
                        client_host="",
                        moonlight_streaming=False,
                        service_state="manual",
                        display_state="Connect",
                    ),
                ),
                patch.object(ctrl, "run_doctor", side_effect=slow_doctor),
                patch.object(ctrl, "apply_sunshine_input_policy", return_value=(True, "ok")),
            ):
                win = SidecarWindow(ctrl, standalone=False, gtk_modules=(_FakeGtk, _FakeGLib))
                self.assertTrue(doctor_entered.wait(timeout=1.0))
                # While run_doctor is still blocked in background, saving must complete immediately.
                win.chk_disable_input.set_active(True)
                win._on_save_clicked(None)
                for _ in range(100):
                    if not win._saving:
                        break
                    threading.Event().wait(0.01)
                self.assertFalse(win._saving)
                release_doctor.set()


if __name__ == "__main__":
    unittest.main()
