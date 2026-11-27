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


if __name__ == "__main__":
    unittest.main()
