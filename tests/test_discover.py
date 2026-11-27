import json
import os
import pathlib
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))

from linux_sidecar import cli
from linux_sidecar.discover import (
    DiscoveredClient,
    configure_sunshine_conf,
    find_sunshine_config_dir,
    host_target_matches_local,
    read_sunshine_conf,
    read_sunshine_paired_devices,
)


class DiscoverAndSetupTests(unittest.TestCase):
    def test_configure_sunshine_conf_preserves_unrelated_entries(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            conf = pathlib.Path(tmp) / "sunshine.conf"
            conf.write_text(
                'sunshine_name = workstation\n'
                'global_prep_cmd = [{"do": "/usr/local/bin/other.sh", "undo": ""}]\n',
                encoding="utf-8",
            )
            configure_sunshine_conf(
                conf,
                capture_hint="kwin",
                start_cmd="linux-sidecar hook start",
                stop_cmd="linux-sidecar hook stop",
            )
            parsed = read_sunshine_conf(conf)
            self.assertEqual(parsed["sunshine_name"], "workstation")
            self.assertEqual(parsed["capture"], "kwin")
            prep = json.loads(parsed["global_prep_cmd"])
            self.assertEqual(len(prep), 2)
            self.assertEqual(prep[1]["do"], "linux-sidecar hook start")

    def test_find_sunshine_config_dir_detects_flatpak_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = pathlib.Path(tmp)
            fp_dir = home / ".var" / "app" / "dev.lizardbyte.app.Sunshine" / "config" / "sunshine"
            fp_dir.mkdir(parents=True)
            (fp_dir / "sunshine.conf").write_text("capture = kwin\n", encoding="utf-8")
            with (
                patch("pathlib.Path.home", return_value=home),
                patch.dict(os.environ, {"XDG_CONFIG_HOME": str(home / ".config")}),
            ):
                self.assertEqual(find_sunshine_config_dir(), fp_dir)

    def test_read_sunshine_paired_devices(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            d = pathlib.Path(tmp)
            (d / "sunshine_state.json").write_text(
                json.dumps({"root": {"named_devices": [{"name": "tablet", "uuid": "abc"}]}}),
                encoding="utf-8",
            )
            devs = read_sunshine_paired_devices(d)
            self.assertEqual(devs, [{"name": "tablet", "uuid": "abc"}])

    def test_host_target_matches_local(self) -> None:
        with (
            patch("socket.gethostname", return_value="workstation"),
            patch("linux_sidecar.discover.local_ipv4_addresses", return_value=["192.0.2.10"]),
        ):
            self.assertTrue(host_target_matches_local("workstation"))
            self.assertTrue(host_target_matches_local("workstation.local"))
            self.assertTrue(host_target_matches_local("192.0.2.10"))
            self.assertFalse(host_target_matches_local("192.0.2.99"))

    def test_setup_auto_picks_single_ready_client(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            cfg_path = root / "config.json"
            sun_dir = root / "sunshine"
            client = DiscoveredClient(
                ip="192.0.2.50",
                hostname="spare-client",
                ssh_user="alice",
                has_moonlight=True,
                has_client_conf=True,
                has_moonlight_unit=True,
                sudo_ok=True,
            )
            with (
                patch("linux_sidecar.cli.detect_backend_name", return_value="kde-wayland"),
                patch("linux_sidecar.cli.discover_lan_clients", return_value=[client]),
                patch("linux_sidecar.cli.find_sunshine_config_dir", return_value=sun_dir),
            ):
                import io
                from contextlib import redirect_stdout
                with redirect_stdout(io.StringIO()):
                    rc = cli.main(["--config", str(cfg_path), "setup", "--auto", "--configure-sunshine"])
            self.assertEqual(rc, 0)
            saved = json.loads(cfg_path.read_text(encoding="utf-8"))
            self.assertEqual(saved["client_mode"], "ssh-systemd")
            self.assertEqual(saved["client_host"], "192.0.2.50")
            self.assertEqual(saved["client_user"], "alice")
            self.assertTrue((sun_dir / "sunshine.conf").exists())


if __name__ == "__main__":
    unittest.main()
