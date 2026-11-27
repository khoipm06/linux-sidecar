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
    def add_class(self, _cls: str) -> None:
        pass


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
        return _FakeStyleContext()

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

    def set_min_content_height(self, *_args: int) -> None:
        pass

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

            with patch.object(ctrl, "get_status", return_value={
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
            }):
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


if __name__ == "__main__":
    unittest.main()
