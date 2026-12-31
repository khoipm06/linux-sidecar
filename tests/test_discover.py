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
    preferred_client_address,
    read_sunshine_conf,
    read_sunshine_paired_devices,
    sunshine_input_state,
    sync_sunshine_input_conf,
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

            # Calling configure_sunshine_conf again must not duplicate linux-sidecar hook start.
            configure_sunshine_conf(
                conf,
                capture_hint="kwin",
                start_cmd="/usr/local/bin/linux-sidecar hook start",
                stop_cmd="/usr/local/bin/linux-sidecar hook stop",
                disable_input=True,
            )
            parsed2 = read_sunshine_conf(conf)
            prep2 = json.loads(parsed2["global_prep_cmd"])
            self.assertEqual(len(prep2), 2)
            self.assertEqual(prep2[1]["do"], "/usr/local/bin/linux-sidecar hook start")
            self.assertEqual(parsed2["keyboard"], "disabled")
            self.assertEqual(parsed2["mouse"], "disabled")
            self.assertEqual(parsed2["controller"], "disabled")
            self.assertEqual(sunshine_input_state(parsed2), "disabled (display-only)")

            sync_sunshine_input_conf(conf, disable_input=False)
            parsed3 = read_sunshine_conf(conf)
            self.assertEqual(sunshine_input_state(parsed3), "enabled")
            self.assertEqual(parsed3["capture"], "kwin")
            # Atomic write leaves no stray temporary files.
            self.assertEqual([p.name for p in pathlib.Path(tmp).iterdir()], ["sunshine.conf"])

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
            self.assertTrue(host_target_matches_local("auto"))
            self.assertTrue(host_target_matches_local("192.0.2.10"))
            self.assertFalse(host_target_matches_local("192.0.2.99"))

    def test_preferred_client_address_uses_mdns_when_resolvable(self) -> None:
        client = DiscoveredClient(
            ip="192.0.2.50",
            hostname="spare-client",
            ssh_user="alice",
            has_moonlight=True,
            has_client_conf=True,
            has_moonlight_unit=True,
            sudo_ok=True,
        )
        with patch("socket.getaddrinfo", return_value=[(2, 1, 6, "", ("192.0.2.50", 22))]):
            self.assertEqual(preferred_client_address(client), "spare-client.local")
        with patch("socket.getaddrinfo", side_effect=OSError("no mDNS")):
            self.assertEqual(preferred_client_address(client), "192.0.2.50")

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
            sun_cfg = read_sunshine_conf(sun_dir / "sunshine.conf")
            self.assertNotIn("${SUNSHINE_CLIENT_WIDTH}", sun_cfg["global_prep_cmd"])

    def test_setup_rejects_invalid_port_and_supports_disable_client_input(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            cfg_path = root / "config.json"
            sun_dir = root / "sunshine"
            with (
                patch("linux_sidecar.cli.detect_backend_name", return_value="kde-wayland"),
                patch("linux_sidecar.cli.discover_lan_clients", return_value=[]),
                patch("linux_sidecar.cli.find_sunshine_config_dir", return_value=sun_dir),
            ):
                import io
                from contextlib import redirect_stderr, redirect_stdout

                with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                    rc_bad = cli.main(["--config", str(cfg_path), "setup", "--auto", "--port", "99999"])
                self.assertEqual(rc_bad, 1)
                self.assertFalse(cfg_path.exists())

                with redirect_stdout(io.StringIO()):
                    rc_ok = cli.main([
                        "--config", str(cfg_path),
                        "setup", "--auto", "--configure-sunshine", "--disable-client-input",
                    ])
                self.assertEqual(rc_ok, 0)
            saved = json.loads(cfg_path.read_text(encoding="utf-8"))
            self.assertTrue(saved["disable_client_input"])
            sun_cfg = read_sunshine_conf(sun_dir / "sunshine.conf")
            self.assertEqual(sun_cfg["keyboard"], "disabled")
            self.assertEqual(sun_cfg["mouse"], "disabled")
            self.assertEqual(sun_cfg["controller"], "disabled")

    def test_init_with_custom_config_does_not_mutate_host_sunshine_conf(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            cfg_path = root / "isolated.json"
            sun_dir = root / "sunshine"
            sun_dir.mkdir()
            sun_conf = sun_dir / "sunshine.conf"
            sun_conf.write_text("capture = kwin\n", encoding="utf-8")
            import io
            from contextlib import redirect_stdout

            with (
                patch("linux_sidecar.cli.find_sunshine_config_dir", return_value=sun_dir),
                redirect_stdout(io.StringIO()),
            ):
                rc = cli.main(["--config", str(cfg_path), "init", "--disable-client-input"])
            self.assertEqual(rc, 0)
            self.assertEqual(sun_conf.read_text(encoding="utf-8"), "capture = kwin\n")

    def test_restart_sunshine_service_detects_unmanaged_process(self) -> None:
        from linux_sidecar.sunshine import restart_sunshine_service

        class _Res:
            def __init__(self, rc: int) -> None:
                self.returncode = rc
                self.stderr = ""

        with (
            patch("linux_sidecar.sunshine.detect_sunshine_service", return_value="sunshine.service"),
            patch("subprocess.run", return_value=_Res(3)),
            patch("linux_sidecar.sunshine._is_sunshine_process_running", return_value=True),
        ):
            ok, msg = restart_sunshine_service({"sunshine_service": "auto"})
        self.assertFalse(ok)
        self.assertIn("outside systemd unit", msg)


if __name__ == "__main__":
    unittest.main()
