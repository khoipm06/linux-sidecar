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
            REPO_ROOT / "client" / "screen-on",
            REPO_ROOT / "client" / "screen-off",
            REPO_ROOT / "host" / "sunshine" / "start-virtual.sh",
            REPO_ROOT / "host" / "sunshine" / "stop-virtual.sh",
        ]
        for script in scripts:
            res = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, f"{script}: {res.stderr}")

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
            self.assertIn(
                "Icon=linux-sidecar",
                (app_dir / "linux-sidecar.desktop").read_text(encoding="utf-8"),
            )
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
            conf = (root / "etc" / "linux-sidecar-client.conf").read_text(encoding="utf-8")
            self.assertIn('SCREEN_OFF_MODE="none"', conf)
            self.assertIn('TTY_DEVICE="/dev/tty2"', conf)
            unit = (root / "etc" / "systemd" / "system" / "moonlight.service").read_text(encoding="utf-8")
            self.assertIn("Conflicts=getty@tty2.service", unit)
            self.assertIn("SupplementaryGroups=video render input", unit)
            self.assertNotIn("InaccessiblePaths=/dev/input", unit)

            # Verify --disable-input isolates /dev/input and disables Qt EGLFS input.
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
            self.assertIn('stream my-host "Desktop"', unit)


if __name__ == "__main__":
    unittest.main()
