import json
import pathlib
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))

from linux_sidecar import cli
from linux_sidecar.controller import SidecarController
from linux_sidecar.tray import SidecarTray


class _FakeMenuItem:
    def __init__(self, label: str = "") -> None:
        self.label = label
        self.sensitive = True
        self.callbacks: dict[str, object] = {}

    def set_sensitive(self, val: bool) -> None:
        self.sensitive = val

    def set_label(self, label: str) -> None:
        self.label = label

    def connect(self, sig: str, cb: object) -> None:
        self.callbacks[sig] = cb


class _FakeMenu:
    def __init__(self) -> None:
        self.items: list[object] = []

    def append(self, item: object) -> None:
        self.items.append(item)

    def show_all(self) -> None:
        pass


class _FakeGtk:
    Menu = _FakeMenu
    MenuItem = _FakeMenuItem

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
                json.dumps({"poll_interval_sec": 0, "client_mode": "manual"}),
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
                self.assertIn("connect from any device", tray.item_client.label)
                self.assertTrue(tray.indicator.icon.endswith("linux-sidecar-inactive.svg"))
                self.assertEqual(tray.indicator.icon_theme_path, "")
                self.assertEqual(_FakeGLib.prgname, "linux-sidecar")
                self.assertEqual(_FakeGLib.app_name, "Linux Sidecar")
                self.assertFalse(tray.item_panel_toggle.sensitive)

                # While streaming and panel is on, tray locks panel off action.
                tray._apply_status({
                    "host_name": "h", "display_backend": "kde-wayland",
                    "virtual_output": "Virtual-1", "virtual_active": True,
                    "resolution": "1920x1080", "refresh_rate": 60,
                    "client_mode": "ssh-systemd", "client_name": "Client",
                    "client_host": "192.0.2.50", "client_online": True,
                    "service_state": "active (streaming, 3 sockets)",
                    "raw_service_state": "active", "moonlight_streaming": True,
                    "display_state": "ON", "panel_is_off": False,
                }, send_notification=False)
                self.assertFalse(tray.item_panel_toggle.sensitive)
                self.assertIn("On (Streaming)", tray.item_panel_toggle.label)

                # While streaming and panel is blanked, tray offers Wake Panel sending 'on'.
                tray._apply_status({
                    "host_name": "h", "display_backend": "kde-wayland",
                    "virtual_output": "Virtual-1", "virtual_active": True,
                    "resolution": "1920x1080", "refresh_rate": 60,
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

                tray._on_toggle_clicked(None)
                for _ in range(100):
                    if not tray.is_busy:
                        break
                    threading.Event().wait(0.01)
                self.assertFalse(tray.is_busy)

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
