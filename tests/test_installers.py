import json
import os
import pathlib
import stat
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))

from linux_sidecar import __version__

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
INSTALL_HOST = REPO_ROOT / "scripts" / "install-host.sh"
INSTALL_CLIENT = REPO_ROOT / "scripts" / "install-client.sh"


class InstallerTests(unittest.TestCase):
    def test_all_shell_scripts_pass_bash_syntax_check(self) -> None:
        scripts = [
            INSTALL_HOST,
            INSTALL_CLIENT,
            REPO_ROOT / "host" / "sunshine" / "start-virtual.sh",
            REPO_ROOT / "host" / "sunshine" / "stop-virtual.sh",
        ]
        for script in scripts:
            res = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, f"{script}: {res.stderr}")

        py_check = subprocess.run(
            [sys.executable, "-m", "py_compile", str(REPO_ROOT / "client" / "sidecar-screen")],
            capture_output=True,
            text=True,
        )
        self.assertEqual(py_check.returncode, 0, py_check.stderr)

    def test_install_host_installs_package_launchers_and_runs_cli(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            bin_dir = root / "bin"
            lib_dir = root / "lib"
            cfg_dir = root / "cfg"
            app_dir = root / "apps"
            auto_dir = root / "autostart"
            icons_dir = root / "icons"
            sun_dir = root / "sunshine"

            fake_home = root / "home"
            fake_home.mkdir()
            env = {
                **os.environ,
                "HOME": str(fake_home),
                "XDG_CONFIG_HOME": str(root / "xdg_config"),
                "XDG_DATA_HOME": str(root / "xdg_data"),
            }
            res = subprocess.run(
                [
                    str(INSTALL_HOST),
                    "--bin-dir", str(bin_dir),
                    "--lib-dir", str(lib_dir),
                    "--config-dir", str(cfg_dir),
                    "--applications-dir", str(app_dir),
                    "--autostart-dir", str(auto_dir),
                    "--icons-dir", str(icons_dir),
                    "--sunshine-dir", str(sun_dir),
                    "--display-backend", "hyprland",
                    "--client-mode", "manual",
                    "--resolution", "1600x900",
                    "--refresh-rate", "60",
                    "--disable-client-input",
                    "--install-sunshine-scripts",
                    "--non-interactive",
                ],
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertIn("capture = wlr", res.stdout)
            self.assertTrue((bin_dir / "linux-sidecar").exists())
            self.assertTrue((bin_dir / "linux-sidecar-tray").exists())
            self.assertTrue((app_dir / "linux-sidecar.desktop").exists())
            self.assertTrue((auto_dir / "linux-sidecar-tray.desktop").exists())
            desktop_text = (app_dir / "linux-sidecar.desktop").read_text(encoding="utf-8")
            self.assertIn("Icon=linux-sidecar", desktop_text)
            self.assertIn("StartupWMClass=linux-sidecar", desktop_text)
            self.assertTrue((icons_dir / "hicolor" / "scalable" / "apps" / "linux-sidecar.svg").exists())
            self.assertTrue(
                (icons_dir / "hicolor" / "scalable" / "apps" / "linux-sidecar-inactive.svg").exists()
            )

            cfg = json.loads((cfg_dir / "config.json").read_text(encoding="utf-8"))
            self.assertEqual(cfg["display_backend"], "hyprland")
            self.assertEqual(cfg["client_mode"], "manual")
            self.assertEqual(cfg["resolution"], "1600x900")
            self.assertTrue(cfg["disable_client_input"])

            ver = subprocess.run(
                [str(bin_dir / "linux-sidecar"), "--version"],
                capture_output=True,
                text=True,
            )
            self.assertEqual(ver.returncode, 0, ver.stderr)
            self.assertIn(__version__, ver.stdout)

    def test_install_client_staged_root_and_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp) / "stage"
            res = subprocess.run(
                [
                    str(INSTALL_CLIENT),
                    "--root", str(root),
                    "--host-address", "192.168.1.10",
                    "--user", "alice",
                    "--group", "alice",
                    "--uid", "1001",
                    "--home", "/home/alice",
                    "--tty", "/dev/tty2",
                    "--screen-off-mode", "none",
                    "--enable-boot-screen-off",
                    "--install-sudoers",
                    "--non-interactive",
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertTrue((root / "usr" / "local" / "bin" / "sidecar-screen").is_file())
            self.assertFalse((root / "usr" / "local" / "bin" / "screen-on").exists())
            self.assertFalse((root / "usr" / "local" / "bin" / "screen-off").exists())
            conf = (root / "etc" / "linux-sidecar-client.conf").read_text(encoding="utf-8")
            self.assertIn('SCREEN_OFF_MODE="none"', conf)
            self.assertIn('TTY_DEVICE="/dev/tty2"', conf)
            self.assertIn('BOOT_SCREEN_OFF="true"', conf)
            self.assertIn('SCREEN_TOGGLE_ENABLED="true"', conf)
            self.assertIn('SCREEN_TOGGLE_KEY="ctrl+alt+enter"', conf)
            unit = (root / "etc" / "systemd" / "system" / "moonlight.service").read_text(encoding="utf-8")
            self.assertIn("Conflicts=getty@tty2.service", unit)
            self.assertIn("ExecStartPre=+/usr/local/bin/sidecar-screen on", unit)
            self.assertIn("ExecStopPost=+/usr/local/bin/sidecar-screen off --restore-tty", unit)
            self.assertIn("SupplementaryGroups=video render input", unit)
            self.assertNotIn("InaccessiblePaths=/dev/input", unit)
            screen_unit = (
                root / "etc" / "systemd" / "system" / "sidecar-screen.service"
            ).read_text(encoding="utf-8")
            self.assertIn("ExecStart=/usr/local/bin/sidecar-screen watch", screen_unit)
            self.assertFalse((root / "etc" / "systemd" / "system" / "headless-screen-off.service").exists())
            sudoers_text = (
                root / "etc" / "sudoers.d" / "linux-sidecar-moonlight"
            ).read_text(encoding="utf-8")
            self.assertIn("/usr/local/bin/sidecar-screen on", sudoers_text)
            self.assertIn("/usr/local/bin/sidecar-screen toggle", sudoers_text)

            # Verify --disable-input isolates /dev/input and --no-screen-toggle skips sidecar-screen.service.
            root_no_input = pathlib.Path(tmp) / "stage_no_input"
            res_ni = subprocess.run(
                [
                    str(INSTALL_CLIENT),
                    "--root", str(root_no_input),
                    "--host-address", "192.168.1.10",
                    "--user", "alice",
                    "--group", "alice",
                    "--uid", "1001",
                    "--home", "/home/alice",
                    "--disable-input",
                    "--no-screen-toggle",
                    "--non-interactive",
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(res_ni.returncode, 0, res_ni.stderr)
            unit_ni = (
                root_no_input / "etc" / "systemd" / "system" / "moonlight.service"
            ).read_text(encoding="utf-8")
            self.assertIn("SupplementaryGroups=video render\n", unit_ni)
            self.assertIn("Environment=QT_QPA_EGLFS_DISABLE_INPUT=1", unit_ni)
            self.assertIn("InaccessiblePaths=-/dev/input", unit_ni)
            self.assertFalse(
                (root_no_input / "etc" / "systemd" / "system" / "sidecar-screen.service").exists()
            )
            conf_ni = (root_no_input / "etc" / "linux-sidecar-client.conf").read_text(encoding="utf-8")
            self.assertIn('SCREEN_TOGGLE_ENABLED="false"', conf_ni)

            # Verify custom toggle key validation rejects bare single keys without modifiers.
            bad_key = subprocess.run(
                [
                    str(INSTALL_CLIENT),
                    "--root", str(root),
                    "--host-address", "192.168.1.10",
                    "--screen-toggle-key", "enter",
                    "--non-interactive",
                ],
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(bad_key.returncode, 0)

            bad = subprocess.run(
                [
                    str(INSTALL_CLIENT),
                    "--root", str(root),
                    "--host-address", "192.168.1.10",
                    "--app-name", "Desktop\\",
                    "--non-interactive",
                ],
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(bad.returncode, 0)

            bad_visudo_dir = pathlib.Path(tmp) / "visudo_fail"
            bad_visudo_dir.mkdir()
            fake_visudo = bad_visudo_dir / "visudo"
            fake_visudo.write_text("#!/usr/bin/env bash\nexit 1\n", encoding="utf-8")
            fake_visudo.chmod(fake_visudo.stat().st_mode | stat.S_IXUSR)

            sudo_fail = subprocess.run(
                [
                    str(INSTALL_CLIENT),
                    "--root", str(pathlib.Path(tmp) / "stage2"),
                    "--host-address", "192.168.1.10",
                    "--user", "alice",
                    "--group", "alice",
                    "--uid", "1001",
                    "--install-sudoers",
                    "--non-interactive",
                ],
                env={**os.environ, "PATH": f"{bad_visudo_dir}:{os.environ.get('PATH', '')}"},
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(sudo_fail.returncode, 0)
            sudoers_dst = pathlib.Path(tmp) / "stage2" / "etc" / "sudoers.d" / "linux-sidecar-moonlight"
            self.assertFalse(sudoers_dst.exists())

    def test_install_client_auto_discovers_host_from_moonlight_conf(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp) / "stage"
            fake_home = pathlib.Path(tmp) / "home" / "alice"
            ml_dir = fake_home / ".config" / "Moonlight Game Streaming Project"
            ml_dir.mkdir(parents=True)
            (ml_dir / "Moonlight.conf").write_text("1\\hostname=my-host\n", encoding="utf-8")

            fake_bin = pathlib.Path(tmp) / "fake_bin"
            fake_bin.mkdir()
            avahi = fake_bin / "avahi-browse"
            avahi.write_text("#!/usr/bin/env bash\nexit 1\n", encoding="utf-8")
            avahi.chmod(avahi.stat().st_mode | stat.S_IXUSR)

            res = subprocess.run(
                [
                    str(INSTALL_CLIENT),
                    "--root", str(root),
                    "--user", "alice",
                    "--group", "alice",
                    "--uid", "1001",
                    "--home", str(fake_home),
                    "--non-interactive",
                ],
                env={**os.environ, "PATH": f"{fake_bin}:{os.environ.get('PATH', '')}"},
                capture_output=True,
                text=True,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            unit = (root / "etc" / "systemd" / "system" / "moonlight.service").read_text(encoding="utf-8")
            self.assertIn("Environment=SIDECAR_HOST_ADDRESS=my-host", unit)
            self.assertIn("EnvironmentFile=-/run/linux-sidecar/stream.env", unit)
            self.assertIn('"Desktop"', unit)

            # Without --host-address, mDNS, or Moonlight.conf, install-client defaults to 'auto'.
            root_auto = pathlib.Path(tmp) / "stage_auto"
            res_auto = subprocess.run(
                [
                    str(INSTALL_CLIENT),
                    "--root", str(root_auto),
                    "--user", "alice",
                    "--group", "alice",
                    "--uid", "1001",
                    "--home", str(root / "empty_home"),
                    "--non-interactive",
                ],
                env={**os.environ, "PATH": f"{fake_bin}:{os.environ.get('PATH', '')}"},
                capture_output=True,
                text=True,
            )
            self.assertEqual(res_auto.returncode, 0, res_auto.stderr)
            unit_auto = (
                root_auto / "etc" / "systemd" / "system" / "moonlight.service"
            ).read_text(encoding="utf-8")
            self.assertIn("Environment=SIDECAR_HOST_ADDRESS=auto", unit_auto)


if __name__ == "__main__":
    unittest.main()
