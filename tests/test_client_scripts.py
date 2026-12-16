import importlib.machinery
import importlib.util
import os
import pathlib
import stat
import subprocess
import tempfile
import unittest
from unittest.mock import patch

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
SIDECAR_SCREEN = REPO_ROOT / "client" / "sidecar-screen"


def _load_sidecar_screen_module():
    loader = importlib.machinery.SourceFileLoader("sidecar_screen_mod", str(SIDECAR_SCREEN))
    spec = importlib.util.spec_from_loader("sidecar_screen_mod", loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


class ClientScreenTests(unittest.TestCase):
    def _create_fake_sysfs(
        self,
        root: pathlib.Path,
        connector: str = "card1-eDP-1",
        with_enabled: bool = False,
        with_fb0: bool = False,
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
        if with_enabled:
            (drm / "enabled").write_text("enabled\n", encoding="utf-8")
        (bl / "bl_power").write_text("0\n", encoding="utf-8")
        (bl / "brightness").write_text("420\n", encoding="utf-8")
        (bl / "max_brightness").write_text("1000\n", encoding="utf-8")

        result = {"sysfs": sysfs, "state": state, "bin": bin_dir, "drm": drm, "bl": bl}
        if with_fb0:
            fb0 = sysfs / "class" / "graphics" / "fb0"
            fb0.mkdir(parents=True)
            (fb0 / "blank").write_text("0\n", encoding="utf-8")
            result["fb0"] = fb0
        return result

    def _run_screen(
        self,
        args: list[str],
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
            "FB_BLANK_DELAY": "0",
        })
        if extra_env:
            env.update(extra_env)
        return subprocess.run(
            [str(SIDECAR_SCREEN), *args],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )

    def test_drm_mode_forces_connector_off_and_restores_saved_brightness(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            paths = self._create_fake_sysfs(pathlib.Path(tmp))
            res_off = self._run_screen(["off"], paths, {"SCREEN_OFF_MODE": "drm"})
            self.assertEqual(res_off.returncode, 0, res_off.stderr)
            self.assertEqual((paths["drm"] / "status").read_text(encoding="utf-8").strip(), "off")
            self.assertEqual((paths["bl"] / "bl_power").read_text(encoding="utf-8").strip(), "4")

            (paths["bl"] / "brightness").write_text("0\n", encoding="utf-8")
            res_on = self._run_screen(["on"], paths)
            self.assertEqual(res_on.returncode, 0, res_on.stderr)
            self.assertEqual((paths["drm"] / "status").read_text(encoding="utf-8").strip(), "detect")
            self.assertEqual((paths["bl"] / "bl_power").read_text(encoding="utf-8").strip(), "0")
            self.assertEqual((paths["bl"] / "brightness").read_text(encoding="utf-8").strip(), "420")

    def test_none_mode_leaves_sysfs_untouched(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            paths = self._create_fake_sysfs(pathlib.Path(tmp))
            res_off = self._run_screen(["off"], paths, {"SCREEN_OFF_MODE": "none"})
            self.assertEqual(res_off.returncode, 0, res_off.stderr)
            self.assertEqual((paths["drm"] / "status").read_text(encoding="utf-8").strip(), "connected")
            self.assertEqual((paths["bl"] / "bl_power").read_text(encoding="utf-8").strip(), "0")

            (paths["bl"] / "bl_power").write_text("4\n", encoding="utf-8")
            res_on = self._run_screen(["on"], paths, {"SCREEN_OFF_MODE": "none"})
            self.assertEqual(res_on.returncode, 0, res_on.stderr)
            self.assertEqual((paths["bl"] / "bl_power").read_text(encoding="utf-8").strip(), "4")

            res_toggle = self._run_screen(["toggle"], paths, {"SCREEN_OFF_MODE": "none"})
            self.assertEqual(res_toggle.returncode, 0, res_toggle.stderr)
            self.assertEqual((paths["bl"] / "bl_power").read_text(encoding="utf-8").strip(), "4")

    def test_external_connector_roundtrip_and_idempotent_screen_off(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            paths = self._create_fake_sysfs(root, connector="card0-HDMI-A-1")
            unplugged = paths["sysfs"] / "class" / "drm" / "card0-DP-1"
            unplugged.mkdir(parents=True)
            (unplugged / "status").write_text("disconnected\n", encoding="utf-8")

            res_off = self._run_screen(["off"], paths, {"SCREEN_OFF_MODE": "drm"})
            self.assertEqual(res_off.returncode, 0, res_off.stderr)
            (paths["drm"] / "status").write_text("disconnected\n", encoding="utf-8")

            res_off_again = self._run_screen(["off"], paths, {"SCREEN_OFF_MODE": "drm"})
            self.assertEqual(res_off_again.returncode, 0, res_off_again.stderr)
            self.assertEqual((paths["drm"] / "status").read_text(encoding="utf-8").strip(), "off")

            (paths["drm"] / "status").write_text("disconnected\n", encoding="utf-8")
            res_on = self._run_screen(["on"], paths)
            self.assertEqual(res_on.returncode, 0, res_on.stderr)
            self.assertEqual((paths["drm"] / "status").read_text(encoding="utf-8").strip(), "detect")
            self.assertEqual((unplugged / "status").read_text(encoding="utf-8").strip(), "disconnected")

    def test_leading_zero_brightness_treated_as_decimal(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            paths = self._create_fake_sysfs(pathlib.Path(tmp))
            res = self._run_screen(["on"], paths, {"RESTORE_BRIGHTNESS": "08%"})
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual((paths["bl"] / "brightness").read_text(encoding="utf-8").strip(), "80")

    def test_restore_getty_only_runs_with_restore_tty_flag(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            paths = self._create_fake_sysfs(root)
            calls = root / "systemctl.log"
            fake_ctl = paths["bin"] / "systemctl"
            fake_ctl.write_text(f'#!/usr/bin/env bash\necho "$*" >> "{calls}"\n', encoding="utf-8")
            fake_ctl.chmod(fake_ctl.stat().st_mode | stat.S_IXUSR)

            # Local off and toggle must not invoke systemctl or start getty (which conflicts with moonlight).
            res_local = self._run_screen(["off"], paths, {"RESTORE_GETTY": "true", "TTY_DEVICE": "/dev/tty2"})
            self.assertEqual(res_local.returncode, 0, res_local.stderr)
            self.assertFalse(calls.exists())

            res_toggle = self._run_screen(
                ["toggle"], paths, {"RESTORE_GETTY": "true", "TTY_DEVICE": "/dev/tty2"}
            )
            self.assertEqual(res_toggle.returncode, 0, res_toggle.stderr)
            self.assertFalse(calls.exists())

            # moonlight.service ExecStopPost passes --restore-tty.
            res_tty = self._run_screen(
                ["off", "--restore-tty"], paths, {"RESTORE_GETTY": "true", "TTY_DEVICE": "/dev/tty2"}
            )
            self.assertEqual(res_tty.returncode, 0, res_tty.stderr)
            self.assertEqual(calls.read_text(encoding="utf-8").strip(), "start --no-block getty@tty2.service")

    def test_toggle_off_on_off_and_fb0_blank_cycle_when_drm_stays_disabled(self) -> None:
        mod = _load_sidecar_screen_module()
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            paths = self._create_fake_sysfs(root, with_enabled=True, with_fb0=True)
            cfg = mod.ClientConfig(
                sysfs_root=paths["sysfs"],
                state_dir=paths["state"],
                screen_off_mode="drm",
                wait_for_connect=False,
                restore_getty=False,
                tty_device="/dev/null",
                fb_blank_delay=0.0,
            )

            # Start OFF: drm/enabled is disabled and fb0/blank is already 0.
            (paths["drm"] / "status").write_text("disconnected\n", encoding="utf-8")
            (paths["drm"] / "enabled").write_text("disabled\n", encoding="utf-8")
            (paths["bl"] / "bl_power").write_text("4\n", encoding="utf-8")
            (paths["fb0"] / "blank").write_text("0\n", encoding="utf-8")
            self.assertTrue(mod.is_screen_off(cfg))

            writes: list[tuple[str, str]] = []
            orig_write = mod._write_text

            def record_write(path: pathlib.Path, content: str) -> bool:
                writes.append((path.name, content.strip()))
                if path == paths["fb0"] / "blank" and content.strip() == "0":
                    # Simulate kernel fbcon modeset re-enabling CRTC after 4 -> 0 cycle.
                    (paths["drm"] / "status").write_text("connected\n", encoding="utf-8")
                    (paths["drm"] / "enabled").write_text("enabled\n", encoding="utf-8")
                return orig_write(path, content)

            with patch.object(mod, "_write_text", side_effect=record_write):
                self.assertEqual(mod.toggle_screen(cfg), "on")

            self.assertFalse(mod.is_screen_off(cfg))
            self.assertEqual(
                writes[:4],
                [("status", "detect"), ("blank", "4"), ("blank", "0"), ("bl_power", "0")],
            )

            # Next toggle switches ON -> OFF.
            self.assertEqual(mod.toggle_screen(cfg), "off")
            self.assertEqual((paths["drm"] / "status").read_text(encoding="utf-8").strip(), "off")
            self.assertEqual((paths["bl"] / "bl_power").read_text(encoding="utf-8").strip(), "4")
            self.assertTrue(mod.is_screen_off(cfg))

    def test_status_and_config_file_loading(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            paths = self._create_fake_sysfs(root, connector="card0-DSI-1", with_enabled=True)
            conf = root / "client.conf"
            conf.write_text(
                'DRM_CONNECTOR="card0-DSI-1"\n'
                'BACKLIGHT_DEVICE="backlight0"\n'
                'SCREEN_OFF_MODE="backlight"\n',
                encoding="utf-8",
            )
            env = {
                "SYSFS_ROOT": str(paths["sysfs"]),
                "STATE_DIR": str(paths["state"]),
                "LINUX_SIDECAR_CLIENT_CONF": str(conf),
                "WAIT_FOR_CONNECT": "false",
            }
            res_st = subprocess.run(
                [str(SIDECAR_SCREEN), "status"],
                env={**os.environ, **env},
                capture_output=True,
                text=True,
            )
            self.assertEqual(res_st.returncode, 0, res_st.stderr)
            self.assertIn("state=on", res_st.stdout)
            self.assertIn("connector=card0-DSI-1", res_st.stdout)

            # In backlight mode, off changes bl_power only and leaves DRM status alone.
            res_off = subprocess.run(
                [str(SIDECAR_SCREEN), "off"],
                env={**os.environ, **env},
                capture_output=True,
                text=True,
            )
            self.assertEqual(res_off.returncode, 0, res_off.stderr)
            self.assertEqual((paths["drm"] / "status").read_text(encoding="utf-8").strip(), "connected")
            self.assertEqual((paths["bl"] / "bl_power").read_text(encoding="utf-8").strip(), "4")

            res_st2 = subprocess.run(
                [str(SIDECAR_SCREEN), "status"],
                env={**os.environ, **env},
                capture_output=True,
                text=True,
            )
            self.assertIn("state=off", res_st2.stdout)


if __name__ == "__main__":
    unittest.main()
