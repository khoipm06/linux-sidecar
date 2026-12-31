import importlib.machinery
import importlib.util
import os
import pathlib
import stat
import subprocess
import sys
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
    sys.modules[spec.name] = mod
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

    def test_screen_on_reprobe_pulse_recovers_missed_hotplug_after_runtime_suspend(self) -> None:
        mod = _load_sidecar_screen_module()
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            paths = self._create_fake_sysfs(root, with_enabled=True, with_fb0=True)
            cfg = mod.ClientConfig(
                sysfs_root=paths["sysfs"],
                state_dir=paths["state"],
                screen_off_mode="drm",
                wait_for_connect=True,
                restore_getty=False,
                tty_device="/dev/null",
                fb_blank_delay=0.0,
            )
            (paths["drm"] / "status").write_text("disconnected\n", encoding="utf-8")
            (paths["drm"] / "enabled").write_text("disabled\n", encoding="utf-8")
            (paths["bl"] / "bl_power").write_text("4\n", encoding="utf-8")

            writes: list[tuple[str, str]] = []
            orig_write = mod._write_text
            detect_count = 0

            def sim_kernel_write(path: pathlib.Path, content: str) -> bool:
                nonlocal detect_count
                val = content.strip()
                writes.append((path.name, val))
                ok = orig_write(path, content)
                if path == paths["drm"] / "status":
                    if val == "detect":
                        detect_count += 1
                        (paths["drm"] / "status").write_text("connected\n", encoding="utf-8")
                        if detect_count >= 2:
                            # Second detect (while GPU is awake) triggers hotplug modeset.
                            (paths["drm"] / "enabled").write_text("enabled\n", encoding="utf-8")
                    elif val == "off":
                        (paths["drm"] / "status").write_text("disconnected\n", encoding="utf-8")
                return ok

            with (
                patch.object(mod, "_write_text", side_effect=sim_kernel_write),
                patch.object(mod.time, "sleep", return_value=None),
            ):
                rc = mod.screen_on(cfg)

            self.assertEqual(rc, 0)
            self.assertFalse(mod.is_screen_off(cfg))
            self.assertEqual(
                writes[:4],
                [("status", "detect"), ("status", "off"), ("status", "detect"), ("bl_power", "0")],
            )

    def test_stream_live_enforces_panel_on_and_non_destructive_wake(self) -> None:
        mod = _load_sidecar_screen_module()
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            paths = self._create_fake_sysfs(root, with_enabled=True, with_fb0=True)
            cfg = mod.ClientConfig(
                sysfs_root=paths["sysfs"],
                state_dir=paths["state"],
                screen_off_mode="drm",
                wait_for_connect=True,
                restore_getty=False,
                tty_device="/dev/null",
                fb_blank_delay=0.0,
                boot_screen_off=True,
            )
            # While stream is live, off / toggle-off / boot-off must be refused without touching sysfs.
            with patch.object(mod, "_get_stream_phase", return_value="live"):
                self.assertEqual(mod.screen_off(cfg, restore_tty=False), 1)
                self.assertEqual(mod.toggle_screen(cfg), "locked")
                self.assertFalse(mod.run_boot_screen_off_once(cfg))
                self.assertEqual((paths["drm"] / "status").read_text(encoding="utf-8").strip(), "connected")
                self.assertEqual((paths["bl"] / "bl_power").read_text(encoding="utf-8").strip(), "0")

                # If backlight was somehow blanked mid-stream, screen_on wakes backlight ONLY
                # and never writes status=off or cycles fb0/blank.
                (paths["drm"] / "enabled").write_text("disabled\n", encoding="utf-8")
                (paths["bl"] / "bl_power").write_text("4\n", encoding="utf-8")
                writes: list[tuple[str, str]] = []
                orig_write = mod._write_text

                def rec(path: pathlib.Path, content: str) -> bool:
                    writes.append((path.name, content.strip()))
                    return orig_write(path, content)

                with patch.object(mod, "_write_text", side_effect=rec):
                    self.assertEqual(mod.screen_on(cfg), 0)
                self.assertNotIn(("status", "off"), writes)
                self.assertNotIn(("blank", "4"), writes)
                self.assertIn(("bl_power", "0"), writes)

    def test_prepare_stream_and_crash_safe_exec_stop_post(self) -> None:
        mod = _load_sidecar_screen_module()
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            paths = self._create_fake_sysfs(root, with_enabled=True, with_fb0=True)
            (paths["drm"] / "status").write_text("disconnected\n", encoding="utf-8")
            (paths["drm"] / "enabled").write_text("disabled\n", encoding="utf-8")
            (paths["bl"] / "bl_power").write_text("4\n", encoding="utf-8")
            (paths["fb0"] / "blank").write_text("4\n", encoding="utf-8")
            cfg = mod.ClientConfig(
                sysfs_root=paths["sysfs"],
                state_dir=paths["state"],
                screen_off_mode="drm",
                wait_for_connect=False,
                restore_getty=False,
                tty_device="/dev/null",
                fb_blank_delay=0.0,
                stream_stop_panel="restore",
            )
            writes: list[tuple[str, str]] = []
            orig_write = mod._write_text

            def rec(path: pathlib.Path, content: str) -> bool:
                writes.append((path.name, content.strip()))
                return orig_write(path, content)

            with patch.object(mod, "_write_text", side_effect=rec):
                self.assertEqual(mod.screen_on(cfg, prepare_stream=True), 0)
            # --prepare-stream must not cycle blank=4->0; only unblank 0 if non-zero.
            self.assertNotIn(("blank", "4"), writes)
            self.assertIn(("blank", "0"), writes)
            self.assertIn(("bl_power", "0"), writes)
            self.assertEqual((paths["state"] / "pre_stream_panel").read_text(encoding="utf-8").strip(), "off")

            # Crash (SERVICE_RESULT=exit-code) must NOT blank panel during ExecStopPost.
            (paths["drm"] / "status").write_text("connected\n", encoding="utf-8")
            (paths["drm"] / "enabled").write_text("enabled\n", encoding="utf-8")
            (paths["bl"] / "bl_power").write_text("0\n", encoding="utf-8")
            with patch.dict(os.environ, {"SERVICE_RESULT": "exit-code"}):
                self.assertEqual(mod.screen_off(cfg, restore_tty=True), 0)
            self.assertEqual((paths["drm"] / "status").read_text(encoding="utf-8").strip(), "connected")
            self.assertEqual((paths["bl"] / "bl_power").read_text(encoding="utf-8").strip(), "0")

            # DPMS off must be detected by is_screen_off.
            (paths["drm"] / "dpms").write_text("Off\n", encoding="utf-8")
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

    def test_combo_tracker_filtering_debounce_syn_dropped_and_disconnect(self) -> None:
        mod = _load_sidecar_screen_module()
        now = [10.0]
        mods, trigs = mod.parse_key_combo("ctrl+alt+enter")
        tracker = mod.ComboTracker(mods, trigs, debounce_sec=2.0, clock=lambda: now[0])

        # Single trigger key without modifiers must not fire.
        self.assertFalse(tracker.process_event("kbd0", mod.EV_KEY, 28, 1))
        self.assertFalse(tracker.process_event("kbd0", mod.EV_KEY, 28, 0))

        # Missing one modifier (only LeftCtrl held) must not fire.
        self.assertFalse(tracker.process_event("kbd0", mod.EV_KEY, 29, 1))
        self.assertFalse(tracker.process_event("kbd0", mod.EV_KEY, 28, 1))
        self.assertFalse(tracker.process_event("kbd0", mod.EV_KEY, 28, 0))

        # Both modifiers held (LeftCtrl + RightAlt), wrong trigger key (Space=57) must not fire.
        self.assertFalse(tracker.process_event("kbd0", mod.EV_KEY, 100, 1))
        self.assertFalse(tracker.process_event("kbd0", mod.EV_KEY, 57, 1))
        self.assertFalse(tracker.process_event("kbd0", mod.EV_KEY, 57, 0))

        # Correct trigger (Enter=28) while modifiers held fires once.
        self.assertTrue(tracker.process_event("kbd0", mod.EV_KEY, 28, 1))
        # Auto-repeat (value=2) is ignored.
        self.assertFalse(tracker.process_event("kbd0", mod.EV_KEY, 28, 2))
        self.assertFalse(tracker.process_event("kbd0", mod.EV_KEY, 28, 0))

        # Re-pressing within 2.0s debounce window is suppressed.
        now[0] = 11.5
        self.assertFalse(tracker.process_event("kbd0", mod.EV_KEY, 28, 1))
        self.assertFalse(tracker.process_event("kbd0", mod.EV_KEY, 28, 0))

        # After debounce expires, releasing Alt before pressing Enter must not fire.
        now[0] = 12.5
        self.assertFalse(tracker.process_event("kbd0", mod.EV_KEY, 100, 0))
        self.assertFalse(tracker.process_event("kbd0", mod.EV_KEY, 28, 1))
        self.assertFalse(tracker.process_event("kbd0", mod.EV_KEY, 28, 0))

        # RightCtrl (97) + LeftAlt (56) + Enter fires after debounce.
        self.assertFalse(tracker.process_event("kbd0", mod.EV_KEY, 29, 0))
        self.assertFalse(tracker.process_event("kbd0", mod.EV_KEY, 97, 1))
        self.assertFalse(tracker.process_event("kbd0", mod.EV_KEY, 56, 1))
        self.assertTrue(tracker.process_event("kbd0", mod.EV_KEY, 28, 1))
        self.assertFalse(tracker.process_event("kbd0", mod.EV_KEY, 28, 0))

        # SYN_DROPPED clears held modifiers so stale state cannot trigger later.
        now[0] = 15.0
        self.assertFalse(tracker.process_event("kbd0", mod.EV_SYN, mod.SYN_DROPPED, 0))
        self.assertFalse(tracker.process_event("kbd0", mod.EV_KEY, 28, 1))

        # Disconnect clears device state cleanly.
        self.assertFalse(tracker.process_event("kbd0", mod.EV_KEY, 29, 1))
        self.assertFalse(tracker.process_event("kbd0", mod.EV_KEY, 56, 1))
        tracker.drop_device("kbd0")
        self.assertFalse(tracker.process_event("kbd0", mod.EV_KEY, 28, 1))

    def test_parse_key_combo_custom_and_invalid_fallback(self) -> None:
        mod = _load_sidecar_screen_module()
        mods, trig = mod.parse_key_combo("Super+Shift+F12")
        self.assertEqual(mods, (mod.MODIFIER_KEYCODES["super"], mod.MODIFIER_KEYCODES["shift"]))
        self.assertEqual(trig, mod.TRIGGER_KEYCODES["f12"])

        # Bare trigger without modifiers falls back to default ctrl+alt+enter.
        self.assertEqual(mod.parse_key_combo("enter"), mod.DEFAULT_COMBO)
        self.assertEqual(mod.parse_key_combo("ctrl+nonexistent"), mod.DEFAULT_COMBO)

    def test_discover_keyboard_devices_dedup_and_sysfs_fallback(self) -> None:
        mod = _load_sidecar_screen_module()
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            input_dir = root / "dev" / "input"
            by_path = input_dir / "by-path"
            by_id = input_dir / "by-id"
            by_path.mkdir(parents=True)
            by_id.mkdir(parents=True)
            ev0 = input_dir / "event0"
            ev0.write_bytes(b"")
            (by_path / "platform-i8042-event-kbd").symlink_to(ev0)
            (by_id / "usb-kbd-event-kbd").symlink_to(ev0)

            found = mod.discover_keyboard_devices(input_dir, root / "sys")
            self.assertEqual(found, [os.path.realpath(str(ev0))])

            # Without by-path/by-id symlinks, fall back to sysfs capabilities.
            (by_path / "platform-i8042-event-kbd").unlink()
            (by_id / "usb-kbd-event-kbd").unlink()
            caps = root / "sys" / "class" / "input" / "event0" / "device" / "capabilities"
            caps.mkdir(parents=True)
            (caps / "ev").write_text("120013\n", encoding="utf-8")
            (caps / "key").write_text("0 30000000\n", encoding="utf-8")
            found_fb = mod.discover_keyboard_devices(input_dir, root / "sys")
            self.assertEqual(found_fb, [os.path.realpath(str(ev0))])

    def test_drain_fd_events_decodes_packed_input_events_and_watch_once_boot_off(self) -> None:
        mod = _load_sidecar_screen_module()
        r_fd, w_fd = os.pipe()
        os.set_blocking(r_fd, False)
        triggered = []
        mods, trigs = mod.parse_key_combo("ctrl+alt+enter")
        tracker = mod.ComboTracker(mods, trigs, debounce_sec=2.0, clock=lambda: 100.0)
        try:
            payload = b"".join([
                mod.INPUT_EVENT_STRUCT.pack(0, 0, mod.EV_KEY, 29, 1),
                mod.INPUT_EVENT_STRUCT.pack(0, 0, mod.EV_KEY, 56, 1),
                mod.INPUT_EVENT_STRUCT.pack(0, 0, mod.EV_KEY, 28, 1),
                mod.INPUT_EVENT_STRUCT.pack(0, 0, mod.EV_KEY, 28, 0),
            ])
            os.write(w_fd, payload)
            alive = mod.drain_fd_events(r_fd, "pipe0", tracker, lambda: triggered.append(1))
            self.assertTrue(alive)
            self.assertEqual(triggered, [1])

            os.close(w_fd)
            w_fd = -1
            self.assertFalse(mod.drain_fd_events(r_fd, "pipe0", tracker, lambda: triggered.append(2)))
        finally:
            os.close(r_fd)
            if w_fd >= 0:
                os.close(w_fd)

        # Verify boot-off sentinel runs once per boot and watch --once toggles state.
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            paths = self._create_fake_sysfs(root, with_enabled=True, with_fb0=True)
            res = self._run_screen(
                ["watch", "--once"],
                paths,
                {"BOOT_SCREEN_OFF": "true", "SCREEN_TOGGLE_ENABLED": "true"},
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertTrue((paths["state"] / "boot_screen_off_done").is_file())
            # Boot-off powered panel off, then --once toggled it back on (status=detect, bl_power=0).
            self.assertEqual((paths["drm"] / "status").read_text(encoding="utf-8").strip(), "detect")
            self.assertEqual((paths["bl"] / "bl_power").read_text(encoding="utf-8").strip(), "0")

            # Subsequent watch with SCREEN_TOGGLE_ENABLED=false must not re-blank because sentinel exists.
            (paths["drm"] / "status").write_text("connected\n", encoding="utf-8")
            (paths["drm"] / "enabled").write_text("enabled\n", encoding="utf-8")
            res2 = self._run_screen(
                ["watch"],
                paths,
                {"BOOT_SCREEN_OFF": "true", "SCREEN_TOGGLE_ENABLED": "false"},
            )
            self.assertEqual(res2.returncode, 0, res2.stderr)
            self.assertEqual((paths["drm"] / "status").read_text(encoding="utf-8").strip(), "connected")
            self.assertEqual((paths["bl"] / "bl_power").read_text(encoding="utf-8").strip(), "0")

    def test_keep_next_stop_skips_drm_off_once(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            paths = self._create_fake_sysfs(pathlib.Path(tmp), with_enabled=True, with_fb0=True)
            res_mark = self._run_screen(["keep-next-stop"], paths)
            self.assertEqual(res_mark.returncode, 0, res_mark.stderr)
            self.assertTrue((paths["state"] / "keep_panel_once").is_file())

            # ExecStopPost with SERVICE_RESULT=success honors keep_panel_once and leaves panel ON.
            res_stop1 = self._run_screen(
                ["off", "--restore-tty"],
                paths,
                {"SERVICE_RESULT": "success", "STREAM_STOP_PANEL": "off"},
            )
            self.assertEqual(res_stop1.returncode, 0, res_stop1.stderr)
            self.assertFalse((paths["state"] / "keep_panel_once").exists())
            self.assertEqual((paths["drm"] / "status").read_text(encoding="utf-8").strip(), "connected")
            self.assertEqual((paths["bl"] / "bl_power").read_text(encoding="utf-8").strip(), "0")

            # Subsequent normal stop powers off DRM and backlight as configured.
            res_stop2 = self._run_screen(
                ["off", "--restore-tty"],
                paths,
                {"SERVICE_RESULT": "success", "STREAM_STOP_PANEL": "off"},
            )
            self.assertEqual(res_stop2.returncode, 0, res_stop2.stderr)
            self.assertEqual((paths["drm"] / "status").read_text(encoding="utf-8").strip(), "off")
            self.assertEqual((paths["bl"] / "bl_power").read_text(encoding="utf-8").strip(), "4")

    def test_set_host_writes_stream_env_and_rejects_unsafe_input(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            paths = self._create_fake_sysfs(pathlib.Path(tmp))
            res_ok = self._run_screen(["set-host", "192.0.2.10"], paths)
            self.assertEqual(res_ok.returncode, 0, res_ok.stderr)
            env_file = paths["state"] / "stream.env"
            self.assertTrue(env_file.is_file())
            self.assertEqual(env_file.read_text(encoding="utf-8"), "SIDECAR_HOST_ADDRESS=192.0.2.10\n")

            res_bad = self._run_screen(["set-host", "bad\nhost"], paths)
            self.assertEqual(res_bad.returncode, 1)

            # Reset via set-host auto removes stream.env, and prepare-stream + ExecStopPost stays ephemeral.
            res_auto = self._run_screen(["set-host", "auto"], paths)
            self.assertEqual(res_auto.returncode, 0, res_auto.stderr)
            self.assertFalse(env_file.exists())

            mod = _load_sidecar_screen_module()
            cfg = mod.ClientConfig(
                drm_connector="auto",
                backlight_device="auto",
                screen_off_mode="drm",
                restore_brightness="auto",
                tty_device="/dev/tty1",
                restore_getty=False,
                boot_screen_off=False,
                screen_toggle_enabled=False,
                screen_toggle_key="ctrl+alt+enter",
                screen_toggle_debounce=2.0,
                stream_service="moonlight.service",
                stream_stop_panel="off",
                sysfs_root=paths["sysfs"],
                state_dir=paths["state"],
                wait_for_connect=False,
            )
            with (
                patch.dict(os.environ, {"SIDECAR_HOST_ADDRESS": "auto"}, clear=False),
                patch.object(mod, "_discover_sunshine_ipv4", return_value="192.0.2.44"),
            ):
                self.assertEqual(mod.screen_on(cfg, prepare_stream=True), 0)
            self.assertEqual(env_file.read_text(encoding="utf-8"), "SIDECAR_HOST_ADDRESS=192.0.2.44\n")

            with patch.dict(os.environ, {"SERVICE_RESULT": "success"}, clear=False):
                self.assertEqual(mod.screen_off(cfg, restore_tty=True), 0)
            self.assertFalse(env_file.exists())


if __name__ == "__main__":
    unittest.main()
