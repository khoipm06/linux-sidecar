import os
import pathlib
import stat
import subprocess
import tempfile
import unittest

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
SCREEN_ON = REPO_ROOT / "client" / "screen-on"
SCREEN_OFF = REPO_ROOT / "client" / "screen-off"


class ClientScreenScriptsTests(unittest.TestCase):
    def _create_fake_sysfs(
        self,
        root: pathlib.Path,
        connector: str = "card1-eDP-1",
    ) -> dict[str, pathlib.Path]:
        sysfs = root / "sys"
        state = root / "state"
        bin_dir = root / "bin"
        drm = sysfs / "class" / "drm" / connector
        bl = sysfs / "class" / "backlight" / "backlight0"
        drm.mkdir(parents=True)
        bl.mkdir(parents=True)
        state.mkdir(parents=True)
        bin_dir.mkdir(parents=True)

        (drm / "status").write_text("connected\n", encoding="utf-8")
        (drm / "dpms").write_text("On\n", encoding="utf-8")
        (bl / "bl_power").write_text("0\n", encoding="utf-8")
        (bl / "brightness").write_text("420\n", encoding="utf-8")
        (bl / "max_brightness").write_text("1000\n", encoding="utf-8")

        return {"sysfs": sysfs, "state": state, "bin": bin_dir, "drm": drm, "bl": bl}

    def _run_script(
        self,
        script: pathlib.Path,
        paths: dict[str, pathlib.Path],
        extra_env: dict[str, str] | None = None,
    ):
        env = os.environ.copy()
        env.update({
            "PATH": f"{paths['bin']}:{env.get('PATH', '')}",
            "SYSFS_ROOT": str(paths["sysfs"]),
            "STATE_DIR": str(paths["state"]),
            "LINUX_SIDECAR_CLIENT_CONF": str(paths["state"] / "nonexistent.conf"),
            "WAIT_FOR_CONNECT": "false",
            "RESTORE_GETTY": "false",
            "TTY_DEVICE": "/dev/null",
        })
        if extra_env:
            env.update(extra_env)
        return subprocess.run([str(script)], env=env, capture_output=True, text=True, check=False)

    def test_drm_mode_forces_connector_off_and_restores_saved_brightness(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            paths = self._create_fake_sysfs(pathlib.Path(tmp))
            res_off = self._run_script(SCREEN_OFF, paths, {"SCREEN_OFF_MODE": "drm"})
            self.assertEqual(res_off.returncode, 0, res_off.stderr)
            self.assertEqual((paths["drm"] / "status").read_text(encoding="utf-8").strip(), "off")
            self.assertEqual((paths["bl"] / "bl_power").read_text(encoding="utf-8").strip(), "4")

            (paths["bl"] / "brightness").write_text("0\n", encoding="utf-8")
            res_on = self._run_script(SCREEN_ON, paths)
            self.assertEqual(res_on.returncode, 0, res_on.stderr)
            self.assertEqual((paths["drm"] / "status").read_text(encoding="utf-8").strip(), "detect")
            self.assertEqual((paths["bl"] / "bl_power").read_text(encoding="utf-8").strip(), "0")
            self.assertEqual((paths["bl"] / "brightness").read_text(encoding="utf-8").strip(), "420")

    def test_none_mode_leaves_sysfs_untouched(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            paths = self._create_fake_sysfs(pathlib.Path(tmp))
            res_off = self._run_script(SCREEN_OFF, paths, {"SCREEN_OFF_MODE": "none"})
            self.assertEqual(res_off.returncode, 0, res_off.stderr)
            self.assertEqual((paths["drm"] / "status").read_text(encoding="utf-8").strip(), "connected")
            self.assertEqual((paths["bl"] / "bl_power").read_text(encoding="utf-8").strip(), "0")

            (paths["bl"] / "bl_power").write_text("4\n", encoding="utf-8")
            res_on = self._run_script(SCREEN_ON, paths, {"SCREEN_OFF_MODE": "none"})
            self.assertEqual(res_on.returncode, 0, res_on.stderr)
            self.assertEqual((paths["bl"] / "bl_power").read_text(encoding="utf-8").strip(), "4")

    def test_external_connector_roundtrip_and_idempotent_screen_off(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            paths = self._create_fake_sysfs(root, connector="card0-HDMI-A-1")
            unplugged = paths["sysfs"] / "class" / "drm" / "card0-DP-1"
            unplugged.mkdir(parents=True)
            (unplugged / "status").write_text("disconnected\n", encoding="utf-8")

            res_off = self._run_script(SCREEN_OFF, paths, {"SCREEN_OFF_MODE": "drm"})
            self.assertEqual(res_off.returncode, 0, res_off.stderr)
            (paths["drm"] / "status").write_text("disconnected\n", encoding="utf-8")

            res_off_again = self._run_script(SCREEN_OFF, paths, {"SCREEN_OFF_MODE": "drm"})
            self.assertEqual(res_off_again.returncode, 0, res_off_again.stderr)
            self.assertEqual((paths["drm"] / "status").read_text(encoding="utf-8").strip(), "off")

            (paths["drm"] / "status").write_text("disconnected\n", encoding="utf-8")
            res_on = self._run_script(SCREEN_ON, paths)
            self.assertEqual(res_on.returncode, 0, res_on.stderr)
            self.assertEqual((paths["drm"] / "status").read_text(encoding="utf-8").strip(), "detect")
            self.assertEqual((unplugged / "status").read_text(encoding="utf-8").strip(), "disconnected")

    def test_leading_zero_brightness_treated_as_decimal(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            paths = self._create_fake_sysfs(pathlib.Path(tmp))
            res = self._run_script(SCREEN_ON, paths, {"RESTORE_BRIGHTNESS": "08%"})
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual((paths["bl"] / "brightness").read_text(encoding="utf-8").strip(), "80")

    def test_restore_getty_uses_nonblocking_systemctl(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            paths = self._create_fake_sysfs(root)
            calls = root / "systemctl.log"
            fake_ctl = paths["bin"] / "systemctl"
            fake_ctl.write_text(f'#!/usr/bin/env bash\necho "$*" >> "{calls}"\n', encoding="utf-8")
            fake_ctl.chmod(fake_ctl.stat().st_mode | stat.S_IXUSR)

            res = self._run_script(SCREEN_OFF, paths, {"RESTORE_GETTY": "true", "TTY_DEVICE": "/dev/tty2"})
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual(calls.read_text(encoding="utf-8").strip(), "start --no-block getty@tty2.service")


if __name__ == "__main__":
    unittest.main()
