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
from linux_sidecar.gui import SidecarWindow, _compute_topology_rects


class _FakeStyleContext:
    def __init__(self) -> None:
        self.classes: set[str] = set()

    def add_class(self, cls: str) -> None:
        self.classes.add(cls)

    def remove_class(self, cls: str) -> None:
        self.classes.discard(cls)

    def has_class(self, cls: str) -> bool:
        return cls in self.classes


class _FakeAccessible:
    def __init__(self) -> None:
        self.name = ""

    def set_name(self, name: str) -> None:
        self.name = name


class _FakeClipboard:
    def __init__(self) -> None:
        self.text = ""

    def set_text(self, text: str, _length: int = -1) -> None:
        self.text = text


class _FakeWidget:
    def __init__(self, **_kwargs: object) -> None:
        self.label = str(_kwargs.get("label", ""))
        self.text = self.label
        self.sensitive = True
        self.visible = True
        self.no_show_all = False
        self.selectable = False
        self.activatable = False
        self.tooltip: str | None = None
        self.min_content_height = 0
        self.style_context = _FakeStyleContext()
        self.accessible = _FakeAccessible()
        self.children: list[object] = []
        self.callbacks: dict[str, tuple[object, tuple[object, ...]]] = {}
        self.center_widget: object = None
        self.properties: dict[str, object] = {}

    def set_default_size(self, *_args: int) -> None:
        pass

    def set_border_width(self, *_args: int) -> None:
        pass

    def set_icon_name(self, *_args: str) -> None:
        pass

    def set_size_request(self, *_args: int) -> None:
        pass

    def set_width_chars(self, *_args: int) -> None:
        pass

    def add(self, w: object) -> None:
        self.children.append(w)

    def remove(self, w: object) -> None:
        if w in self.children:
            self.children.remove(w)

    def get_children(self) -> list[object]:
        return list(self.children)

    def pack_start(self, child: object, *_args: object) -> None:
        self.children.append(child)

    def pack_end(self, child: object, *_args: object) -> None:
        self.children.append(child)

    def set_center_widget(self, w: object) -> None:
        self.center_widget = w

    def connect(self, sig: str, cb: object, *extra: object) -> None:
        self.callbacks[sig] = (cb, extra)

    def emit(self, sig: str, *args: object) -> None:
        entry = self.callbacks.get(sig)
        if entry is not None:
            cb, extra = entry
            if callable(cb):
                cb(self, *args, *extra)

    def get_style_context(self) -> _FakeStyleContext:
        return self.style_context

    def get_accessible(self) -> _FakeAccessible:
        return self.accessible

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

    def set_selectable(self, val: bool) -> None:
        self.selectable = bool(val)

    def set_activatable(self, val: bool) -> None:
        self.activatable = bool(val)

    def set_activate_on_single_click(self, *_args: bool) -> None:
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
        self.sensitive = bool(val)

    def set_visible(self, val: bool) -> None:
        self.visible = bool(val)

    def get_visible(self) -> bool:
        return self.visible

    def set_no_show_all(self, val: bool) -> None:
        self.no_show_all = bool(val)

    def set_tooltip_text(self, text: str | None) -> None:
        self.tooltip = text

    def set_placeholder_text(self, *_args: str) -> None:
        pass

    def set_selection_mode(self, *_args: object) -> None:
        pass

    def set_property(self, key: str, val: object) -> None:
        self.properties[key] = val

    def get_property(self, key: str) -> object:
        return self.properties.get(key)

    def get_display(self) -> object:
        return object()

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
        self.child_props: dict[tuple[object, str], object] = {}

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
        self.emit("notify::visible-child-name", None)

    def get_visible_child_name(self) -> str | None:
        return self.visible_child_name

    def child_set_property(self, child: object, prop: str, val: object) -> None:
        self.child_props[(child, prop)] = val


class _FakeStackSwitcher(_FakeWidget):
    def __init__(self, **kwargs: object) -> None:
        super().__init__(**kwargs)
        self.stack: object = None

    def set_stack(self, stack: object) -> None:
        self.stack = stack


class _FakeSwitch(_FakeWidget):
    def __init__(self) -> None:
        super().__init__()
        self.active = False
        self.state = False

    def set_active(self, val: bool) -> None:
        new_val = bool(val)
        changed = new_val != self.active
        self.active = new_val
        if changed:
            self.emit("notify::active", None)
            cb_entry = self.callbacks.get("state-set")
            if cb_entry is not None:
                cb, extra = cb_entry
                handled = cb(self, new_val, *extra)
                if not handled:
                    self.state = new_val
            else:
                self.state = new_val

    def get_active(self) -> bool:
        return self.active

    def set_state(self, val: bool) -> None:
        self.state = bool(val)

    def get_state(self) -> bool:
        return self.state


class _FakeRadioButton(_FakeWidget):
    def __init__(self, label: str = "", group: "_FakeRadioButton | None" = None) -> None:
        super().__init__(label=label)
        self.active = group is None
        self.mode = True
        if group is None:
            self._group: list[_FakeRadioButton] = [self]
        else:
            self._group = group._group
            self._group.append(self)

    @classmethod
    def new_with_label_from_widget(cls, group: "_FakeRadioButton", label: str) -> "_FakeRadioButton":
        return cls(label=label, group=group)

    def set_mode(self, draw_indicator: bool) -> None:
        self.mode = draw_indicator

    def get_active(self) -> bool:
        return self.active

    def set_active(self, val: bool) -> None:
        if val:
            for member in self._group:
                if member is not self and member.active:
                    member.active = False
                    member.emit("toggled")
            if not self.active:
                self.active = True
                self.emit("toggled")
        elif self.active:
            self.active = False
            self.emit("toggled")


class _FakePopover(_FakeWidget):
    def __init__(self) -> None:
        super().__init__()
        self.popped = False

    def popup(self) -> None:
        self.popped = True
        self.emit("show")

    def popdown(self) -> None:
        self.popped = False


class _FakeMenuButton(_FakeWidget):
    def __init__(self) -> None:
        super().__init__()
        self.popover: object = None

    def set_popover(self, pop: object) -> None:
        self.popover = pop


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


class _FakeSpinner(_FakeWidget):
    def __init__(self) -> None:
        super().__init__()
        self.spinning = False

    def start(self) -> None:
        self.spinning = True

    def stop(self) -> None:
        self.spinning = False


class _FakeInfoBar(_FakeWidget):
    def __init__(self) -> None:
        super().__init__()
        self.revealed = False
        self.message_type = 0
        self._content = _FakeWidget()
        self._action = _FakeWidget()

    def set_message_type(self, mt: int) -> None:
        self.message_type = mt

    def set_revealed(self, val: bool) -> None:
        self.revealed = bool(val)

    def get_content_area(self) -> _FakeWidget:
        return self._content

    def get_action_area(self) -> _FakeWidget:
        return self._action


class _FakeDrawingArea(_FakeWidget):
    def __init__(self) -> None:
        super().__init__()
        self.draw_count = 0

    def queue_draw(self) -> None:
        self.draw_count += 1


class _FakeListBoxRow(_FakeWidget):
    def __init__(self, idx: int = 0) -> None:
        super().__init__()
        self._idx = idx

    def get_index(self) -> int:
        return self._idx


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
        NONE = 0
        SINGLE = 1

    class StackTransitionType:
        CROSSFADE = 1

    class ButtonRole:
        RADIO = 2

    class MessageType:
        WARNING = 1
        ERROR = 3

    class IconSize:
        MENU = 1
        LARGE_TOOLBAR = 3

    class Clipboard:
        last_instance = _FakeClipboard()

        @classmethod
        def get_default(cls, _display: object) -> _FakeClipboard:
            cls.last_instance = _FakeClipboard()
            return cls.last_instance

    Window = _FakeWidget
    Box = _FakeWidget
    Label = _FakeWidget
    Button = _FakeWidget
    ModelButton = _FakeWidget
    MenuButton = _FakeMenuButton
    Popover = _FakePopover
    RadioButton = _FakeRadioButton
    Switch = _FakeSwitch
    Spinner = _FakeSpinner
    InfoBar = _FakeInfoBar
    DrawingArea = _FakeDrawingArea
    Stack = _FakeStack
    StackSwitcher = _FakeStackSwitcher
    ListBox = _FakeWidget
    ListBoxRow = _FakeListBoxRow
    ScrolledWindow = _FakeWidget
    Entry = _FakeWidget
    SpinButton = _FakeSpin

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
        "sunshine_paired_devices": ["Client"],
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
        "position": "right",
        "physical_displays": [
            {"name": "DP-1", "enabled": True, "priority": 1, "x": 0, "y": 0, "width": 1920, "height": 1080}
        ],
        "client_mode": "ssh-systemd",
        "client_name": "Client",
        "client_host": "192.0.2.50",
        "client_online": True,
        "moonlight_streaming": True,
        "service_state": "active (streaming, 3 sockets)",
        "raw_service_state": "active",
        "moonlight_error": "",
        "client_service_failed": False,
        "panel_blanked_while_streaming": False,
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


def _walk_widgets(root: object) -> list[object]:
    seen: list[object] = []
    stack = [root]
    while stack:
        w = stack.pop()
        if w in seen:
            continue
        seen.append(w)
        for child in getattr(w, "children", []):
            stack.append(child)
        for page in getattr(w, "pages", {}).values():
            stack.append(page)
        cw = getattr(w, "center_widget", None)
        if cw is not None:
            stack.append(cw)
    return seen


class GuiTests(unittest.TestCase):
    def test_topology_geometry_all_positions_and_mismatch(self) -> None:
        for pos in ("left", "right", "above", "below"):
            layout = _compute_topology_rects(
                _sample_status(position=pos, virtual_active=False),
                660.0,
                168.0,
            )
            self.assertEqual(layout.position, pos)
            self.assertEqual(layout.state, "inactive")
            self.assertEqual(len(layout.physical), 1)
            p0 = layout.physical[0]
            if pos == "right":
                self.assertGreaterEqual(layout.virtual.x, p0.x + p0.width)
            elif pos == "left":
                self.assertLessEqual(layout.virtual.x + layout.virtual.width, p0.x)
            elif pos == "below":
                self.assertGreaterEqual(layout.virtual.y, p0.y + p0.height)
            elif pos == "above":
                self.assertLessEqual(layout.virtual.y + layout.virtual.height, p0.y)

        mismatch = _compute_topology_rects(
            _sample_status(capture_mismatch=True, captured_output="DP-1", physical_displays=[]),
            660.0,
            168.0,
        )
        self.assertEqual(mismatch.state, "warn")
        self.assertEqual(len(mismatch.physical), 1)

    def test_gui_native_pickers_save_diagnostics_and_no_selectable_labels(self) -> None:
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
                    if win.lbl_stream_badge.text == "Streaming Live":
                        break
                    threading.Event().wait(0.01)
                self.assertEqual(win.lbl_stream_badge.text, "Streaming Live")
                self.assertTrue(win.sw_stream.get_active())
                self.assertGreater(win.topology_canvas.widget.draw_count, 0)

                # Zero widgets may have selectable=True (prevents accidental label highlights).
                for w in _walk_widgets(win.window):
                    self.assertFalse(getattr(w, "selectable", False))

                # Save & Apply is visible only on settings pages (display, client).
                self.assertFalse(win.btn_save.get_visible())
                for page, expected in (
                    ("display", True),
                    ("client", True),
                    ("diagnostics", False),
                    ("overview", False),
                ):
                    win.stack.set_visible_child_name(page)
                    self.assertEqual(win.btn_save.get_visible(), expected)

                # Native Popover and Segmented pickers update config cleanly.
                win.backend_picker.items["hyprland"].emit("clicked")
                win.position_picker.buttons["left"].set_active(True)
                win.resolution_picker.preset_buttons["2560x1440"].emit("clicked")
                self.assertEqual(win.backend_picker.get_active_id(), "hyprland")
                self.assertEqual(win.position_picker.get_active_id(), "left")
                self.assertEqual(win.resolution_picker.get_text(), "2560x1440")

                # LAN scan reveals results list and selects ssh-systemd mode.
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
                self.assertEqual(win.client_mode_picker.get_active_id(), "ssh-systemd")
                self.assertEqual(win.client_mode_stack.get_visible_child_name(), "ssh-systemd")

                win._on_save_clicked(None)
                saved = json.loads(cfg_path.read_text(encoding="utf-8"))
                self.assertEqual(saved["display_backend"], "hyprland")
                self.assertEqual(saved["position"], "left")
                self.assertEqual(saved["resolution"], "2560x1440")
                self.assertEqual(saved["client_mode"], "ssh-systemd")
                self.assertEqual(saved["client_host"], "192.0.2.50")
                self.assertEqual(len(saved_calls), 1)

                # Wait for structured doctor rows & Copy Report clipboard behavior.
                for _ in range(100):
                    if not win._doctor_running:
                        break
                    threading.Event().wait(0.01)
                self.assertEqual(win.lbl_diag_summary_badge.text, "Ready")
                self.assertTrue(win.diag_rows["backend"].pill.get_style_context().has_class("state-ok"))
                self.assertFalse(win.stack.child_props[(win._page_diagnostics, "needs-attention")])

                win._on_copy_doctor_clicked(None)
                self.assertIn("=== linux-sidecar doctor ===", _FakeGtk.Clipboard.last_instance.text)

                # Toggle display-only switch triggers async Sunshine sync.
                with patch.object(
                    ctrl,
                    "apply_sunshine_input_policy",
                    return_value=(True, "Sunshine input disabled."),
                ) as mock_policy:
                    win.sw_disable_input.set_active(True)
                    win._on_save_clicked(None)
                    for _ in range(100):
                        if not win._saving:
                            break
                        threading.Event().wait(0.01)
                    self.assertFalse(win._saving)
                    self.assertTrue(win.btn_save.sensitive)
                    mock_policy.assert_called_once_with(True)
                    self.assertIn("Sunshine input disabled.", win.lbl_feedback.get_text())

                # Unwritable sunshine.conf uses .sidecar-feedback-error (not Breeze .error).
                with patch(
                    "linux_sidecar.gui.configure_sunshine_conf",
                    side_effect=PermissionError("read-only"),
                ):
                    win._on_configure_sunshine(None)
                    self.assertIn("sidecar-feedback-error", win.lbl_feedback.get_style_context().classes)
                    self.assertNotIn("error", win.lbl_feedback.get_style_context().classes)
                    self.assertIn("read-only", win.lbl_feedback.get_text())

                # Invalid resolution reports error cleanly.
                win.resolution_picker.set_text("<bad>&")
                win._on_save_clicked(None)
                self.assertIn("sidecar-feedback-error", win.lbl_feedback.get_style_context().classes)
                self.assertIn("<bad>&", win.lbl_feedback.get_text())

    def test_gui_stream_panel_invariant_alerts_and_diag_actions(self) -> None:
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
                    return_value=_sample_doctor(
                        cfg_path,
                        sunshine_conf_capture="unset",
                        sunshine_prep_configured=False,
                        avahi_active=False,
                    ),
                ),
            ):
                win = SidecarWindow(ctrl, standalone=False, gtk_modules=(_FakeGtk, _FakeGLib))
                for _ in range(50):
                    if win.lbl_panel_badge.text == "On (Streaming)" and not win._doctor_running:
                        break
                    threading.Event().wait(0.01)

                # While streaming: panel switch is locked ON, Wake button remains enabled.
                self.assertEqual(win.lbl_panel_badge.text, "On (Streaming)")
                self.assertTrue(win.sw_panel.get_active())
                self.assertFalse(win.sw_panel.sensitive)
                self.assertTrue(win.btn_panel_wake.sensitive)

                # Diagnostics detects Sunshine config drift and shows Fix Config action button.
                self.assertEqual(win.lbl_diag_summary_badge.text, "1 Issue")
                self.assertTrue(win.diag_rows["sunshine_config"].action_btn.get_visible())
                self.assertTrue(win.stack.child_props[(win._page_diagnostics, "needs-attention")])

                # Stream OFF: panel switch unlocks and calls control_client_panel independently.
                win._apply_status(
                    _sample_status(
                        virtual_active=False,
                        moonlight_streaming=False,
                        service_state="inactive",
                        raw_service_state="inactive",
                        panel_is_off=False,
                    )
                )
                self.assertEqual(win.lbl_panel_badge.text, "Panel On")
                self.assertTrue(win.sw_panel.sensitive)
                self.assertTrue(win.sw_panel.get_active())

                with (
                    patch.object(
                        ctrl,
                        "control_client_panel",
                        return_value=(True, "state=off"),
                    ) as mock_panel,
                    patch.object(ctrl, "start_screen") as mock_start,
                    patch.object(ctrl, "stop_screen") as mock_stop,
                ):
                    win.sw_panel.set_active(False)
                    for _ in range(50):
                        if not win._panel_busy:
                            break
                        threading.Event().wait(0.01)
                    mock_panel.assert_called_once_with("off", verbose=False)
                    mock_start.assert_not_called()
                    mock_stop.assert_not_called()

                # Client failure shows error InfoBar and switches pill to Client Failed.
                win._apply_status(
                    _sample_status(
                        virtual_active=True,
                        moonlight_streaming=False,
                        service_state="failed (invalid ELF header)",
                        raw_service_state="failed",
                        moonlight_error="invalid ELF header",
                        client_service_failed=True,
                    )
                )
                self.assertEqual(win.lbl_stream_badge.text, "Client Failed")
                self.assertTrue(win.info_alert.get_visible())
                self.assertIn("invalid ELF header", win.lbl_alert_msg.text)
                win.btn_alert_action.emit("clicked")
                self.assertEqual(win.stack.get_visible_child_name(), "diagnostics")

                # Offline client disables both panel switch and wake button.
                win._apply_status(_sample_status(client_online=False))
                self.assertEqual(win.lbl_panel_badge.text, "Offline")
                self.assertFalse(win.sw_panel.sensitive)
                self.assertFalse(win.btn_panel_wake.sensitive)

                # Dashboard drag-to-arrange updates toolbar and applies via controller.set_layout.
                win._on_topology_dragged(1360, -1080, "above")
                self.assertTrue(win.btn_layout_apply.sensitive)
                self.assertTrue(win.btn_layout_reset.sensitive)
                self.assertIn("Above", win.lbl_layout_hint.text)
                with (
                    patch.object(
                        ctrl,
                        "set_layout",
                        return_value=(True, "Display layout applied."),
                    ) as mock_layout,
                    patch.object(
                        ctrl,
                        "get_status",
                        return_value=_sample_status(position="above", virtual_x=1360, virtual_y=-1080),
                    ),
                ):
                    win.btn_layout_apply.emit("clicked")
                    for _ in range(50):
                        if not win._layout_busy and not win._refreshing:
                            break
                        threading.Event().wait(0.01)
                    mock_layout.assert_called_once_with("above", 1360, -1080)
                self.assertFalse(win.btn_layout_apply.sensitive)
                self.assertTrue(win.btn_layout_reset.sensitive)

                # Power Off Panel on Stop defaults to True and persists when toggled off.
                self.assertTrue(win.sw_panel_off_on_stop.get_active())
                win.sw_panel_off_on_stop.set_active(False)
                saved_cfg = win._collect_config_from_form()
                self.assertFalse(saved_cfg["disable_client_panel_on_stop"])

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
                return _sample_doctor(cfg_path, sunshine_active=False, avahi_active=False)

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
                        raw_service_state="manual",
                        display_state="Connect",
                    ),
                ),
                patch.object(ctrl, "run_doctor", side_effect=slow_doctor),
                patch.object(ctrl, "apply_sunshine_input_policy", return_value=(True, "ok")),
            ):
                win = SidecarWindow(ctrl, standalone=False, gtk_modules=(_FakeGtk, _FakeGLib))
                self.assertTrue(doctor_entered.wait(timeout=1.0))
                win.sw_disable_input.set_active(True)
                win._on_save_clicked(None)
                for _ in range(100):
                    if not win._saving:
                        break
                    threading.Event().wait(0.01)
                self.assertFalse(win._saving)
                release_doctor.set()


if __name__ == "__main__":
    unittest.main()
