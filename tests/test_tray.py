import json
import pathlib
import sys
import tempfile
import threading
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))

from linux_sidecar import cli
from linux_sidecar.controller import SidecarController
from linux_sidecar.layout import DisplayOutput
from linux_sidecar.tray import MAX_TRAY_LABEL, SidecarTray, truncate_tray_label


class _FakeMenuItem:
    def __init__(self, label: str = "") -> None:
        self.label = label
        self.sensitive = True
        self.visible = True
        self.use_underline = False
        self.submenu: object = None
        self.callbacks: dict[str, tuple[object, tuple[object, ...]]] = {}

    def set_sensitive(self, val: bool) -> None:
        self.sensitive = val

    def set_visible(self, val: bool) -> None:
        self.visible = val

    def set_use_underline(self, val: bool) -> None:
        self.use_underline = val

    def set_label(self, label: str) -> None:
        self.label = label

    def set_submenu(self, submenu: object) -> None:
        self.submenu = submenu

    def connect(self, sig: str, cb: object, *args: object) -> None:
        self.callbacks[sig] = (cb, args)


class _FakeRadioMenuItem(_FakeMenuItem):
    def __init__(self, group: list[object], label: str = "") -> None:
        super().__init__(label=label)
        self._group = group
        self._group.append(self)
        self.active = False

    @classmethod
    def new_with_label(cls, group: list[object], label: str) -> "_FakeRadioMenuItem":
        return cls(group, label)

    def get_group(self) -> list[object]:
        return self._group

    def get_active(self) -> bool:
        return self.active

    def set_active(self, val: bool) -> None:
        if val:
            for item in self._group:
                if item is not self and isinstance(item, _FakeRadioMenuItem):
                    item.active = False
        self.active = bool(val)
        cb_entry = self.callbacks.get("toggled")
        if cb_entry is not None:
            cb, args = cb_entry
            cb(self, *args)


class _FakeMenu:
    def __init__(self) -> None:
        self.items: list[object] = []
        self.shown = False

    def append(self, item: object) -> None:
        self.items.append(item)

    def show_all(self) -> None:
        self.shown = True


class _FakeGtk:
    Menu = _FakeMenu
    MenuItem = _FakeMenuItem
    RadioMenuItem = _FakeRadioMenuItem

    @staticmethod
    def SeparatorMenuItem() -> _FakeMenuItem:
        return _FakeMenuItem("---")

    @staticmethod
    def main() -> None:
        pass

    @staticmethod
    def main_quit() -> None:
        pass


class _FakeIndicator:
    def __init__(self, icon: str) -> None:
        self.icon = icon
        self.icon_theme_path = ""
        self.menu = None

    def set_icon_theme_path(self, path: str) -> None:
        self.icon_theme_path = path

    def set_status(self, _status: int) -> None:
        pass

    def set_title(self, _title: str) -> None:
        pass

    def set_menu(self, menu: object) -> None:
        self.menu = menu

    def set_icon_full(self, icon: str, _desc: str) -> None:
        self.icon = icon


class _FakeIndicatorMod:
    class IndicatorCategory:
        APPLICATION_STATUS = 0

    class IndicatorStatus:
        ACTIVE = 1

    class Indicator:
        @staticmethod
        def new(_app_id: str, icon: str, _cat: int) -> _FakeIndicator:
            return _FakeIndicator(icon)


class _FakeGLib:
    prgname: str = ""
    app_name: str = ""

    @classmethod
    def set_prgname(cls, name: str) -> None:
        cls.prgname = name

    @classmethod
    def set_application_name(cls, name: str) -> None:
        cls.app_name = name

    @staticmethod
    def timeout_add_seconds(_interval: int, _cb: object) -> int:
        return 1

    @staticmethod
    def idle_add(fn: object, *args: object) -> int:
        fn(*args)
        return 0


class TrayTests(unittest.TestCase):
    def test_tray_manual_mode_and_deadlock_recovery(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = pathlib.Path(tmp) / "config.json"
            cfg_path.write_text(
                json.dumps({"poll_interval_sec": 0, "client_mode": "manual", "position": "right"}),
                encoding="utf-8",
            )
            ctrl = SidecarController(config_path=cfg_path)

            with (
                patch.object(ctrl, "is_active", side_effect=RuntimeError("boom")),
                patch.object(ctrl, "get_status", return_value={
                    "host_name": "host",
                    "display_backend": "kde-wayland",
                    "virtual_output": "Virtual-1",
                    "virtual_active": False,
                    "resolution": "1920x1080",
                    "refresh_rate": 60,
                    "position": "right",
                    "client_mode": "manual",
                    "client_name": "Remote Display",
                    "client_host": "",
                    "client_online": True,
                    "service_state": "manual",
                    "display_state": "Connect via Moonlight on any device",
                }),
                patch.object(ctrl, "notify"),
            ):
                tray = SidecarTray(ctrl, gi_modules=(_FakeGtk, _FakeIndicatorMod, _FakeGLib))
                for _ in range(50):
                    if not tray.is_refreshing:
                        break
                    threading.Event().wait(0.01)
                self.assertEqual(tray.item_client.label, "Client: Manual (Moonlight)")
                self.assertTrue(tray.indicator.icon.endswith("linux-sidecar-inactive.svg"))
                self.assertEqual(tray.indicator.icon_theme_path, "")
                self.assertEqual(_FakeGLib.prgname, "linux-sidecar")
                self.assertEqual(_FakeGLib.app_name, "Linux Sidecar")
                self.assertFalse(tray.item_panel_toggle.sensitive)
                self.assertFalse(tray.item_panel_toggle.visible)
                self.assertEqual(tray.item_layout.label, "Layout: Right")
                self.assertTrue(tray.layout_submenu.shown)
                self.assertTrue(tray.layout_items["right"].active)

                # While streaming and panel is on, tray locks panel off action.
                tray._apply_status({
                    "host_name": "h", "display_backend": "kde-wayland",
                    "virtual_output": "Virtual-1", "virtual_active": True,
                    "resolution": "1920x1080", "refresh_rate": 60, "position": "right",
                    "client_mode": "ssh-systemd", "client_name": "Client",
                    "client_host": "192.0.2.50", "client_online": True,
                    "service_state": "active (streaming, 3 sockets)",
                    "raw_service_state": "active", "moonlight_streaming": True,
                    "display_state": "ON", "panel_is_off": False,
                }, send_notification=False)
                self.assertTrue(tray.item_panel_toggle.visible)
                self.assertFalse(tray.item_panel_toggle.sensitive)
                self.assertIn("On (Streaming)", tray.item_panel_toggle.label)
                self.assertEqual(tray.item_client.label, "Client: Streaming")

                # While service is active but disconnected, panel shows On (In Use) and label stays bounded.
                tray._apply_status({
                    "host_name": "workstation-very-long-hostname", "display_backend": "kde-wayland",
                    "virtual_output": "Virtual-1", "virtual_active": True,
                    "resolution": "1920x1080", "refresh_rate": 60, "position": "left",
                    "client_mode": "ssh-systemd", "client_name": "Client_With_Long_Name_123456",
                    "client_host": "192.0.2.50", "client_online": True,
                    "service_state": (
                        "active (disconnected: Failed to connect to workstation: "
                        + "x" * 160
                        + ")"
                    ),
                    "raw_service_state": "active", "moonlight_streaming": False,
                    "moonlight_error": "Failed to connect to workstation",
                    "display_state": "ON (panel_backlight_device, DRM enabled)",
                    "panel_is_off": False,
                }, send_notification=False)
                self.assertFalse(tray.item_panel_toggle.sensitive)
                self.assertIn("On (In Use)", tray.item_panel_toggle.label)
                self.assertIn("Disconnected", tray.item_client.label)
                self.assertNotIn("backlight", tray.item_client.label)
                # Double underscores escape DBusMenu mnemonics, so raw displayed text stays bounded.
                self.assertLessEqual(len(tray.item_client.label.replace("__", "_")), MAX_TRAY_LABEL)
                self.assertLessEqual(len(tray.item_host.label.replace("__", "_")), MAX_TRAY_LABEL)
                self.assertEqual(tray.item_layout.label, "Layout: Left")
                self.assertTrue(tray.layout_items["left"].active)

                # While streaming and panel is blanked, tray offers Wake Panel sending 'on'.
                tray._apply_status({
                    "host_name": "h", "display_backend": "kde-wayland",
                    "virtual_output": "Virtual-1", "virtual_active": True,
                    "resolution": "1920x1080", "refresh_rate": 60, "position": "right",
                    "client_mode": "ssh-systemd", "client_name": "Client",
                    "client_host": "192.0.2.50", "client_online": True,
                    "service_state": "active (streaming, 3 sockets)",
                    "raw_service_state": "active", "moonlight_streaming": True,
                    "display_state": "BLANKED (DPMS off)", "panel_is_off": True,
                }, send_notification=False)
                self.assertTrue(tray.item_panel_toggle.sensitive)
                self.assertIn("Wake Panel", tray.item_panel_toggle.label)

                # Restore non-streaming status so toggle test exercises 'toggle' action.
                tray._panel_action = "toggle"

                with patch.object(
                    ctrl,
                    "control_client_panel",
                    return_value=(True, "Client panel action 'toggle' completed"),
                ) as panel_mock:
                    tray._on_panel_toggle_clicked(None)
                    for _ in range(100):
                        if not tray.is_busy:
                            break
                        threading.Event().wait(0.01)
                    panel_mock.assert_called_once_with("toggle", verbose=False)

                # Selecting a new layout from the submenu invokes set_position.
                with patch.object(
                    ctrl,
                    "set_position",
                    return_value=(True, "Display layout moved to above."),
                ) as pos_mock:
                    tray.layout_items["above"].set_active(True)
                    for _ in range(100):
                        if not tray.is_busy:
                            break
                        threading.Event().wait(0.01)
                    pos_mock.assert_called_once_with("above")

                tray._on_toggle_clicked(None)
                for _ in range(100):
                    if not tray.is_busy:
                        break
                    threading.Event().wait(0.01)
                self.assertFalse(tray.is_busy)

                # Long config error messages remain strictly bounded in tray labels.
                tray._apply_error("Very long error " + ("detail " * 30), send_notification=False)
                self.assertIn("Config Error", tray.item_header.label)
                self.assertLessEqual(len(tray.item_client.label), MAX_TRAY_LABEL)
                self.assertTrue(tray.item_client.label.endswith("…"))

                cfg_path.write_text(
                    json.dumps({"client_port": "invalid", "poll_interval_sec": 0}),
                    encoding="utf-8",
                )
                tray.refresh_status(send_notification=False)
                for _ in range(100):
                    if not tray.is_refreshing and "Config Error" in tray.item_header.label:
                        break
                    threading.Event().wait(0.01)
                self.assertIn("Config Error", tray.item_header.label)
                if tray.lock_file is not None:
                    tray.lock_file.close()

    def test_truncate_tray_label_and_controller_set_position(self) -> None:
        self.assertEqual(truncate_tray_label("  short   text  ", 20), "short text")
        clamped = truncate_tray_label("x" * 100, 36)
        self.assertEqual(len(clamped), 36)
        self.assertTrue(clamped.endswith("…"))

        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = pathlib.Path(tmp) / "config.json"
            cfg_path.write_text(json.dumps({"position": "right"}), encoding="utf-8")
            ctrl = SidecarController(config_path=cfg_path)

            ok, msg = ctrl.set_position("diagonal")
            self.assertFalse(ok)
            self.assertIn("Invalid", msg)

            fake_backend = MagicMock()
            fake_backend.is_available.return_value = True
            fake_backend.is_active.return_value = True
            fake_backend.virtual_output_name.return_value = "Virtual-1"
            fake_backend.list_outputs.return_value = [
                DisplayOutput(
                    name="DP-1", x=0, y=0, width=1920, height=1080, connected=True, enabled=True
                ),
                DisplayOutput(
                    name="HDMI-1", x=0, y=0, width=1920, height=1080, connected=True, enabled=False
                ),
                DisplayOutput(
                    name="Virtual-1", x=1920, y=0, width=1920, height=1080, connected=True, enabled=True
                ),
            ]
            fake_backend.arrange.return_value = True

            with patch.object(ctrl, "get_backend", return_value=fake_backend):
                ok, msg = ctrl.set_position("left")
            self.assertTrue(ok)
            self.assertIn("left", msg)
            fake_backend.arrange.assert_called_once_with(["HDMI-1"])
            saved = json.loads(cfg_path.read_text(encoding="utf-8"))
            self.assertEqual(saved["position"], "left")

    def test_tray_symlink_entrypoint_with_config_flag(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = pathlib.Path(tmp) / "c.json"
            cfg_path.write_text("{}", encoding="utf-8")
            with (
                patch.object(sys, "argv", ["linux-sidecar-tray", "--config", str(cfg_path)]),
                patch.object(cli, "SidecarTray") as tray_cls,
            ):
                rc = cli.main(["--config", str(cfg_path)])
            self.assertEqual(rc, 0)
            tray_cls.return_value.run.assert_called_once()


if __name__ == "__main__":
    unittest.main()
