import json
import pathlib
import sys
import tempfile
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
        self.text = ""
        self.sensitive = True
        self.min_content_height = 0
        self.style_context = _FakeStyleContext()
        self.children: list[object] = []
        self.callbacks: dict[str, object] = {}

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

    def pack_start(self, *_args: object) -> None:
        pass

    def pack_end(self, *_args: object) -> None:
        pass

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

    def set_sensitive(self, val: bool) -> None:
        self.sensitive = val

    def set_placeholder_text(self, *_args: str) -> None:
        pass

    def set_selection_mode(self, *_args: object) -> None:
        pass

    def show_all(self) -> None:
        pass

    def present(self) -> None:
        pass

    def hide(self) -> None:
        pass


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

    class PolicyType:
        AUTOMATIC = 0

    class SelectionMode:
        SINGLE = 0

    Window = _FakeWidget
    Box = _FakeWidget
    Label = _FakeWidget
    Button = _FakeWidget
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


class GuiTests(unittest.TestCase):
    def test_gui_form_save_and_client_selection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = pathlib.Path(tmp) / "config.json"
            cfg_path.write_text(json.dumps({"poll_interval_sec": 0}), encoding="utf-8")
            ctrl = SidecarController(config_path=cfg_path)
            saved_calls: list[int] = []

            fake_doctor = {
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
                "sunshine_conf_path": str(pathlib.Path(tmp) / "sunshine.conf"),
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
            with (
                patch.object(ctrl, "get_status", return_value={
                    "host_name": "host",
                    "display_backend": "kde-wayland",
                    "sunshine_capture": "kwin",
                    "virtual_output": "Virtual-1",
                    "virtual_active": True,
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
                }),
                patch.object(ctrl, "run_doctor", return_value=fake_doctor),
            ):
                win = SidecarWindow(
                    ctrl,
                    on_config_saved=lambda: saved_calls.append(1),
                    standalone=False,
                    gtk_modules=(_FakeGtk, _FakeGLib),
                )
                import threading
                for _ in range(50):
                    if "Streaming Live" in win.lbl_banner.text:
                        break
                    threading.Event().wait(0.01)
                self.assertIn("Streaming Live", win.lbl_banner.text)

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
                win._on_client_row_selected(win.lst_clients, _FakeListBoxRow(0))
                self.assertEqual(win.ent_client_host.get_text(), "192.0.2.50")
                self.assertEqual(win.ent_client_user.get_text(), "alice")

                win._on_save_clicked(None)
                saved = json.loads(cfg_path.read_text(encoding="utf-8"))
                self.assertEqual(saved["client_mode"], "ssh-systemd")
                self.assertEqual(saved["client_host"], "192.0.2.50")
                self.assertEqual(len(saved_calls), 1)
                self.assertGreaterEqual(win.doctor_scrolled.min_content_height, 300)

                # Wait for automatic initial doctor check to populate doctor TextView.
                for _ in range(100):
                    if "=== linux-sidecar doctor ===" in win.txt_doctor.get_buffer().text:
                        break
                    threading.Event().wait(0.01)
                self.assertIn("=== linux-sidecar doctor ===", win.txt_doctor.get_buffer().text)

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

    def test_gui_save_does_not_block_on_slow_doctor(self) -> None:
        import threading

        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = pathlib.Path(tmp) / "config.json"
            cfg_path.write_text(json.dumps({"poll_interval_sec": 0}), encoding="utf-8")
            ctrl = SidecarController(config_path=cfg_path)
            doctor_entered = threading.Event()
            release_doctor = threading.Event()

            def slow_doctor() -> dict[str, object]:
                doctor_entered.set()
                release_doctor.wait(timeout=3.0)
                return {
                    "os": "Linux", "python": "3.12", "hostname": "h", "local_ips": [],
                    "session_type": "wayland", "desktop": "KDE", "detected_backend": "kde-wayland",
                    "active_backend": "kde-wayland", "backend_available": True,
                    "missing_backend_tools": [], "recommended_sunshine_capture": "kwin",
                    "sunshine_unit": None, "sunshine_binary": None, "sunshine_active": False,
                    "sunshine_conf_path": "", "sunshine_conf_capture": "unset",
                    "sunshine_prep_configured": False, "sunshine_input_state": "enabled",
                    "disable_client_input": False, "sunshine_paired_devices": [],
                    "avahi_active": False, "tray_binding": "none", "notify_send": False,
                    "config_path": str(cfg_path), "config_valid": True, "config_errors": [],
                    "client_mode": "manual", "client_status": {}, "client_exec_target": "",
                    "client_target_valid": None,
                }

            with (
                patch.object(ctrl, "get_status", return_value={
                    "host_name": "h", "display_backend": "kde-wayland", "sunshine_capture": "kwin",
                    "virtual_output": "Virtual-1", "virtual_active": False,
                    "resolution": "1920x1080", "actual_pos": None, "refresh_rate": 60,
                    "physical_displays": [], "client_mode": "manual", "client_name": "Remote",
                    "client_host": "", "client_online": True, "moonlight_streaming": False,
                    "service_state": "manual", "display_state": "Connect",
                }),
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
