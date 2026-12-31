import io
import json
import os
import pathlib
import stat
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))

from linux_sidecar import cli
from linux_sidecar.clients.ssh_systemd import (
    format_display_state,
    format_service_state,
    parse_remote_status_output,
)
from linux_sidecar.controller import SidecarController
from linux_sidecar.sunshine import detect_sunshine_captured_output


def write_exec(directory: pathlib.Path, name: str, body: str) -> pathlib.Path:
    p = directory / name
    p.write_text("#!/usr/bin/env bash\nset -euo pipefail\n" + body + "\n", encoding="utf-8")
    p.chmod(p.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return p


class ClientsAndCliTests(unittest.TestCase):
    def _setup_fake_kde_host(self, root: pathlib.Path) -> tuple[pathlib.Path, pathlib.Path, pathlib.Path]:
        bin_dir = root / "bin"
        bin_dir.mkdir()
        state_dir = root / "state"
        state_dir.mkdir()
        log_file = root / "calls.log"

        kde_with_virt = (
            '{"outputs":[{"name":"DP-1","connected":true,"enabled":true,"pos":{"x":0,"y":0},'
            '"size":{"width":1920,"height":1080},"scale":1.0,"rotation":1,"priority":1},'
            '{"name":"Virtual-1","connected":true,"enabled":true,"pos":{"x":0,"y":0},'
            '"size":{"width":1920,"height":1080},"scale":1.0,"rotation":1,"priority":2}]}'
        )
        kde_no_virt = (
            '{"outputs":[{"name":"DP-1","connected":true,"enabled":true,"pos":{"x":0,"y":0},'
            '"size":{"width":1920,"height":1080},"scale":1.0,"rotation":1,"priority":1}]}'
        )
        write_exec(
            bin_dir,
            "kscreen-doctor",
            f"""
if [[ "${{1:-}}" == "-j" ]]; then
  if [[ -f "{state_dir}/virtual" ]]; then
    echo '{kde_with_virt}'
  else
    echo '{kde_no_virt}'
  fi
  exit 0
fi
if [[ "${{1:-}}" == "-o" ]]; then
  [[ -f "{state_dir}/virtual" ]] && echo "Output: 2 Virtual-1"
  exit 0
fi
echo "kscreen-doctor $*" >> "{log_file}"
""",
        )
        write_exec(bin_dir, "krfb-virtualmonitor", "exit 0")
        write_exec(
            bin_dir,
            "systemd-run",
            f'touch "{state_dir}/virtual"; echo "systemd-run $*" >> "{log_file}"',
        )
        write_exec(
            bin_dir,
            "systemctl",
            f"""
if [[ "$*" == *"is-active"* && "$*" == *"sunshine"* ]]; then
  exit 0
elif [[ "$*" == *"is-active"* && "$*" == *"krfb-virtualmonitor"* ]]; then
  [[ -f "{state_dir}/virtual" ]] && exit 0 || exit 3
elif [[ "$*" == *"stop krfb-virtualmonitor"* ]]; then
  rm -f "{state_dir}/virtual"
fi
echo "systemctl $*" >> "{log_file}"
""",
        )
        return bin_dir, state_dir, log_file

    def _run_cli(self, argv: list[str], extra_env: dict[str, str]) -> tuple[int, str, str]:
        out = io.StringIO()
        err = io.StringIO()
        with patch.dict(os.environ, extra_env):
            with redirect_stdout(out), redirect_stderr(err):
                rc = cli.main(argv)
        return rc, out.getvalue(), err.getvalue()

    def test_manual_client_lifecycle_and_hook_commands(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            bin_dir, state_dir, _ = self._setup_fake_kde_host(root)
            cfg_path = root / "config.json"
            env = {
                "PATH": f"{bin_dir}:{os.environ.get('PATH', '')}",
                "XDG_SESSION_TYPE": "wayland",
                "XDG_CURRENT_DESKTOP": "KDE",
            }
            rc, _, err = self._run_cli(
                ["--config", str(cfg_path), "init", "--display-backend", "kde-wayland"],
                env,
            )
            self.assertEqual(rc, 0, err)

            rc, out, _ = self._run_cli(["--config", str(cfg_path), "on"], env)
            self.assertEqual(rc, 0)
            self.assertIn("Connect from any Moonlight", out)
            self.assertTrue((state_dir / "virtual").exists())

            rc, out, _ = self._run_cli(["--config", str(cfg_path), "status", "--json"], env)
            self.assertEqual(rc, 0)
            st = json.loads(out)
            self.assertEqual(st["client_mode"], "manual")
            self.assertTrue(st["virtual_active"])

            rc, _, _ = self._run_cli(["--config", str(cfg_path), "off"], env)
            self.assertEqual(rc, 0)
            self.assertFalse((state_dir / "virtual").exists())

            rc, _, _ = self._run_cli(
                [
                    "--config", str(cfg_path),
                    "hook", "start", "--width", "1280", "--height", "800", "--fps", "60",
                ],
                env,
            )
            self.assertEqual(rc, 0)
            self.assertTrue((state_dir / "virtual").exists())

            rc, _, _ = self._run_cli(["--config", str(cfg_path), "hook", "stop"], env)
            self.assertEqual(rc, 0)
            self.assertFalse((state_dir / "virtual").exists())

    def test_ssh_systemd_rollback_on_ssh_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            bin_dir, state_dir, _ = self._setup_fake_kde_host(root)
            write_exec(bin_dir, "ssh", 'echo "ssh unreachable" >&2; exit 255')
            cfg_path = root / "config.json"
            cfg_path.write_text(
                json.dumps({
                    "display_backend": "kde-wayland",
                    "client_mode": "ssh-systemd",
                    "client_host": "192.0.2.10",
                    "client_user": "alice",
                }),
                encoding="utf-8",
            )
            env = {
                "PATH": f"{bin_dir}:{os.environ.get('PATH', '')}",
                "XDG_SESSION_TYPE": "wayland",
                "XDG_CURRENT_DESKTOP": "KDE",
            }
            rc, _, err = self._run_cli(["--config", str(cfg_path), "on"], env)
            self.assertEqual(rc, 1)
            self.assertIn("ssh unreachable", err)
            self.assertFalse((state_dir / "virtual").exists())

    def test_command_client_mode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            bin_dir, _, _ = self._setup_fake_kde_host(root)
            marker = root / "client_running"
            cfg_path = root / "config.json"
            cfg_path.write_text(
                json.dumps({
                    "display_backend": "kde-wayland",
                    "client_mode": "command",
                    "client_start_cmd": f'touch "{marker}"',
                    "client_stop_cmd": f'rm -f "{marker}"',
                    "client_status_cmd": f'test -f "{marker}"',
                }),
                encoding="utf-8",
            )
            env = {"PATH": f"{bin_dir}:{os.environ.get('PATH', '')}"}
            rc, _, _ = self._run_cli(["--config", str(cfg_path), "on"], env)
            self.assertEqual(rc, 0)
            self.assertTrue(marker.exists())

            rc, out, _ = self._run_cli(["--config", str(cfg_path), "status", "--json"], env)
            self.assertEqual(rc, 0)
            self.assertTrue(json.loads(out)["client_online"])

            rc, _, _ = self._run_cli(["--config", str(cfg_path), "off"], env)
            self.assertEqual(rc, 0)
            self.assertFalse(marker.exists())

    def test_doctor_command_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            bin_dir, _, _ = self._setup_fake_kde_host(root)
            cfg_path = root / "config.json"
            cfg_path.write_text(json.dumps({"display_backend": "kde-wayland"}), encoding="utf-8")
            env = {"PATH": f"{bin_dir}:{os.environ.get('PATH', '')}", "XDG_SESSION_TYPE": "wayland"}
            rc, out, _ = self._run_cli(["--config", str(cfg_path), "doctor", "--json"], env)
            self.assertEqual(rc, 0)
            report = json.loads(out)
            self.assertEqual(report["active_backend"], "kde-wayland")
            self.assertTrue(report["backend_available"])
            self.assertEqual(report["recommended_sunshine_capture"], "kwin")

    def test_parse_remote_status_output_and_service_state(self) -> None:
        parsed = parse_remote_status_output(
            "service_state=active\nbacklight_device=bl0\nbacklight_power=0\n"
            "drm_status=connected\ndrm_enabled=enabled\ndrm_dpms=On\nexec_target=192.0.2.99\n"
            "moonlight_sockets=0\nmoonlight_streaming=0\n"
            "moonlight_error=Failed to connect to 192.0.2.99\nsudo_ok=yes\n"
        )
        self.assertEqual(parsed["backlight_device"], "bl0")
        self.assertEqual(parsed["exec_target"], "192.0.2.99")
        self.assertEqual(format_display_state(parsed), "ON (bl0, DRM enabled)")
        self.assertEqual(
            format_service_state(parsed),
            "active (disconnected: Failed to connect to 192.0.2.99)",
        )
        parsed["moonlight_error"] = ""
        parsed["moonlight_sockets"] = "3"
        parsed["moonlight_streaming"] = "1"
        self.assertEqual(format_service_state(parsed), "active (streaming, 3 sockets)")

        # Historical connection error must not mask an active live stream.
        parsed["moonlight_error"] = "Connection timed out"
        self.assertEqual(format_service_state(parsed), "active (streaming, 3 sockets)")

        # Failed service reports error detail; DPMS off marks panel as off/blanked.
        parsed_fail = parse_remote_status_output(
            "service_state=failed\nbacklight_device=bl0\nbacklight_power=0\n"
            "drm_status=connected\ndrm_enabled=enabled\ndrm_dpms=Off\n"
            "moonlight_error=invalid ELF header\n"
        )
        self.assertEqual(format_service_state(parsed_fail), "failed (invalid ELF header)")
        from linux_sidecar.clients.ssh_systemd import infer_panel_is_off
        self.assertTrue(infer_panel_is_off(parsed_fail))

    def test_hook_start_reads_sunshine_env_vars_and_empty_flags(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            bin_dir, state_dir, log_file = self._setup_fake_kde_host(root)
            cfg_path = root / "config.json"
            cfg_path.write_text(json.dumps({"display_backend": "kde-wayland"}), encoding="utf-8")
            env = {
                "PATH": f"{bin_dir}:{os.environ.get('PATH', '')}",
                "XDG_SESSION_TYPE": "wayland",
                "XDG_CURRENT_DESKTOP": "KDE",
                "SUNSHINE_CLIENT_WIDTH": "1600",
                "SUNSHINE_CLIENT_HEIGHT": "900",
                "SUNSHINE_CLIENT_FPS": "60",
            }
            rc, _, err = self._run_cli(["--config", str(cfg_path), "hook", "start"], env)
            self.assertEqual(rc, 0, err)
            self.assertTrue((state_dir / "virtual").exists())
            self.assertIn("--resolution 1600x900", log_file.read_text(encoding="utf-8"))

            rc_stop, _, _ = self._run_cli(["--config", str(cfg_path), "hook", "stop"], env)
            self.assertEqual(rc_stop, 0)

            rc_empty, _, err_empty = self._run_cli(
                ["--config", str(cfg_path), "hook", "start", "--width", "", "--height", "", "--fps", ""],
                env,
            )
            self.assertEqual(rc_empty, 0, err_empty)

    def test_detect_sunshine_captured_output_follows_pipewire_links(self) -> None:
        mismatch_dump = [
            {
                "id": 73,
                "type": "PipeWire:Interface:Node",
                "info": {
                    "state": "running",
                    "props": {
                        "media.class": "Stream/Output/Video",
                        "node.name": "kwin_wayland",
                        "media.name": "kwin-screencast-Virtual-1",
                    },
                },
            },
            {
                "id": 162,
                "type": "PipeWire:Interface:Node",
                "info": {
                    "state": "running",
                    "props": {
                        "media.class": "Stream/Input/Video",
                        "node.name": "krfb-virtualmonitor",
                    },
                },
            },
            {
                "id": 147,
                "type": "PipeWire:Interface:Node",
                "info": {
                    "state": "running",
                    "props": {
                        "media.class": "Stream/Output/Video",
                        "node.name": "kwin_wayland",
                        "media.name": "kwin-screencast-org.kde.dolphin",
                    },
                },
            },
            {
                "id": 198,
                "type": "PipeWire:Interface:Node",
                "info": {
                    "state": "running",
                    "props": {
                        "media.class": "Stream/Output/Video",
                        "node.name": "kwin_wayland",
                        "media.name": "kwin-screencast-DP-1",
                    },
                },
            },
            {
                "id": 166,
                "type": "PipeWire:Interface:Node",
                "info": {
                    "state": "running",
                    "props": {
                        "media.class": "Stream/Input/Video",
                        "node.name": "sunshine",
                        "media.name": "Sunshine Video Capture",
                    },
                },
            },
            {
                "id": 300,
                "type": "PipeWire:Interface:Link",
                "info": {
                    "state": "active",
                    "props": {"link.output.node": 73, "link.input.node": 162},
                },
            },
            {
                "id": 301,
                "type": "PipeWire:Interface:Link",
                "info": {
                    "state": "active",
                    "props": {"link.output.node": 198, "link.input.node": 166},
                },
            },
        ]
        ok_res = type("Res", (), {"returncode": 0, "stdout": json.dumps(mismatch_dump)})()
        with (
            patch("linux_sidecar.sunshine.shutil.which", return_value="/usr/bin/pw-dump"),
            patch("linux_sidecar.sunshine.subprocess.run", return_value=ok_res),
        ):
            self.assertEqual(detect_sunshine_captured_output({"DP-1", "Virtual-1"}), "DP-1")

        # Point Sunshine link at Virtual-1 (node 73 -> 166) and verify Virtual-1 is returned.
        mismatch_dump[-1]["info"]["props"]["link.output.node"] = 73
        ok_virtual = type("Res", (), {"returncode": 0, "stdout": json.dumps(mismatch_dump)})()
        with (
            patch("linux_sidecar.sunshine.shutil.which", return_value="/usr/bin/pw-dump"),
            patch("linux_sidecar.sunshine.subprocess.run", return_value=ok_virtual),
        ):
            self.assertEqual(detect_sunshine_captured_output({"DP-1", "Virtual-1"}), "Virtual-1")

        # Missing pw-dump or paused Sunshine node returns None.
        with patch("linux_sidecar.sunshine.shutil.which", return_value=None):
            self.assertIsNone(detect_sunshine_captured_output({"DP-1", "Virtual-1"}))
        mismatch_dump[4]["info"]["state"] = "paused"
        paused_res = type("Res", (), {"returncode": 0, "stdout": json.dumps(mismatch_dump)})()
        with (
            patch("linux_sidecar.sunshine.shutil.which", return_value="/usr/bin/pw-dump"),
            patch("linux_sidecar.sunshine.subprocess.run", return_value=paused_res),
        ):
            self.assertIsNone(detect_sunshine_captured_output({"DP-1", "Virtual-1"}))

    def test_status_warns_and_start_bounces_client_on_capture_mismatch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            bin_dir, state_dir, _ = self._setup_fake_kde_host(root)
            (state_dir / "virtual").touch()
            cfg_path = root / "config.json"
            cfg_path.write_text(
                json.dumps({
                    "display_backend": "kde-wayland",
                    "client_mode": "command",
                    "client_start_cmd": "true",
                    "client_stop_cmd": "true",
                    "client_status_cmd": "true",
                }),
                encoding="utf-8",
            )
            env = {
                "PATH": f"{bin_dir}:{os.environ.get('PATH', '')}",
                "XDG_SESSION_TYPE": "wayland",
                "XDG_CURRENT_DESKTOP": "KDE",
            }
            events: list[str] = []

            class FakeAdapter:
                mode = "ssh-systemd"

                def status(self) -> dict[str, object]:
                    return {
                        "mode": "ssh-systemd",
                        "client_name": "client-a",
                        "client_host": "192.0.2.10",
                        "client_service": "moonlight.service",
                        "online": True,
                        "service_state": "active (streaming, 3 sockets)",
                        "moonlight_streaming": True,
                        "moonlight_sockets": "3",
                        "exec_target": "",
                        "sudo_ok": "yes",
                        "display_state": "ON",
                    }

                def start(self) -> tuple[bool, str]:
                    events.append("start")
                    return True, "started"

                def stop(self) -> tuple[bool, str]:
                    events.append("stop")
                    return True, "stopped"

            with (
                patch.dict(os.environ, env),
                patch("linux_sidecar.controller.detect_sunshine_captured_output", return_value="DP-1"),
                patch("linux_sidecar.controller.create_client_adapter", return_value=FakeAdapter()),
                patch("linux_sidecar.controller.ensure_sunshine_running", return_value=(True, "ok")),
            ):
                ctrl = SidecarController(cfg_path)
                st = ctrl.get_status()
                self.assertEqual(st["captured_output"], "DP-1")
                self.assertTrue(st["capture_mismatch"])
                rendered = ctrl.format_status_text(st)
                self.assertIn("MISMATCH: expected Virtual-1", rendered)
                self.assertIn("Warning         : Sunshine is capturing 'DP-1'", rendered)

                ok, _ = ctrl.start_screen(verbose=False)
                self.assertTrue(ok)
                self.assertEqual(events, ["stop", "start"])

    def test_independent_client_panel_cli_and_ssh_adapter(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            bin_dir, state_dir, log_file = self._setup_fake_kde_host(root)
            write_exec(
                bin_dir,
                "ssh",
                f"""
echo "ssh $*" >> "{log_file}"
if [[ "$*" == *"sidecar-screen status"* ]]; then
  echo "state=off"
  echo "connector=card1-eDP-1"
fi
exit 0
""",
            )
            cfg_path = root / "config.json"
            cfg_path.write_text(
                json.dumps({
                    "display_backend": "kde-wayland",
                    "client_mode": "ssh-systemd",
                    "client_host": "192.0.2.10",
                    "client_user": "alice",
                    "use_sudo": True,
                }),
                encoding="utf-8",
            )
            env = {
                "PATH": f"{bin_dir}:{os.environ.get('PATH', '')}",
                "XDG_SESSION_TYPE": "wayland",
                "XDG_CURRENT_DESKTOP": "KDE",
            }
            rc_on, out_on, err_on = self._run_cli(["--config", str(cfg_path), "panel", "on"], env)
            self.assertEqual(rc_on, 0, err_on)
            self.assertIn("completed", out_on)
            # Independent panel command must not create a virtual monitor or touch moonlight.service.
            self.assertFalse((state_dir / "virtual").exists())

            rc_st, out_st, err_st = self._run_cli(["--config", str(cfg_path), "panel", "status"], env)
            self.assertEqual(rc_st, 0, err_st)
            self.assertIn("connector=card1-eDP-1", out_st)

            logged = log_file.read_text(encoding="utf-8")
            self.assertIn("sudo -n /usr/local/bin/sidecar-screen on", logged)
            self.assertIn("/usr/local/bin/sidecar-screen status", logged)
            self.assertNotIn("moonlight.service", logged)

            # Default disable_client_panel_on_stop=True invokes sidecar-screen off on stop.
            from linux_sidecar.clients.ssh_systemd import SshSystemdClientAdapter

            log_file.write_text("", encoding="utf-8")
            with patch.dict(os.environ, env):
                ok_def, _ = SshSystemdClientAdapter({
                    "client_host": "192.0.2.10",
                    "client_user": "alice",
                    "use_sudo": True,
                    "disable_client_panel_on_stop": True,
                }).stop()
                self.assertTrue(ok_def)
                ok_keep, _ = SshSystemdClientAdapter({
                    "client_host": "192.0.2.10",
                    "client_user": "alice",
                    "use_sudo": True,
                    "disable_client_panel_on_stop": False,
                }).stop()
                self.assertTrue(ok_keep)
            stop_lines = log_file.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(stop_lines), 2)
            self.assertIn("sidecar-screen off", stop_lines[0])
            self.assertIn("sidecar-screen keep-next-stop", stop_lines[1])

    def test_ssh_adapter_rediscovers_changed_client_ip_and_resolves_host_ipv4(self) -> None:
        from types import SimpleNamespace

        from linux_sidecar.clients.ssh_systemd import (
            SshSystemdClientAdapter,
            _resolve_host_ipv4_for_target,
        )
        from linux_sidecar.discover import DiscoveredClient

        route_out = "192.0.2.50 dev eth0 src 192.0.2.10 uid 1000\n"
        with patch(
            "linux_sidecar.clients.ssh_systemd.subprocess.run",
            return_value=SimpleNamespace(returncode=0, stdout=route_out),
        ):
            self.assertEqual(_resolve_host_ipv4_for_target("192.0.2.50"), "192.0.2.10")

        adapter = SshSystemdClientAdapter({
            "client_host": "192.0.2.99",
            "client_name": "spare-client",
            "client_user": "alice",
            "use_sudo": True,
        })
        fallback_client = DiscoveredClient(
            ip="192.0.2.55",
            hostname="spare-client",
            ssh_user="alice",
            has_moonlight=True,
            has_client_conf=True,
            has_moonlight_unit=True,
            sudo_ok=True,
        )
        calls: list[list[str]] = []

        def fake_run(cmd, **_kwargs):
            calls.append(cmd)
            if "alice@192.0.2.99" in cmd:
                return SimpleNamespace(returncode=255, stdout="", stderr="No route to host")
            return SimpleNamespace(returncode=0, stdout="ok", stderr="")

        with (
            patch("linux_sidecar.clients.ssh_systemd.subprocess.run", side_effect=fake_run),
            patch("linux_sidecar.clients.ssh_systemd.discover_lan_clients", return_value=[fallback_client]),
        ):
            ok, msg = adapter.panel_action("on")
        self.assertTrue(ok)
        self.assertIn("192.0.2.55", msg)
        self.assertEqual(len(calls), 2)
        self.assertIn("alice@192.0.2.99", calls[0])
        self.assertIn("alice@192.0.2.55", calls[1])


if __name__ == "__main__":
    unittest.main()
