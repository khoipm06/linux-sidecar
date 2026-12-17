import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))

from linux_sidecar.config import (
    DEFAULT_CONFIG,
    default_config_path,
    load_config,
    normalize_config,
    validate_config,
)
from linux_sidecar.layout import (
    DisplayOutput,
    compute_layout,
    infer_position_from_offset,
    snap_virtual_position,
)


class LayoutMathTests(unittest.TestCase):
    def test_right_position_with_fractional_scale(self) -> None:
        outputs = [
            DisplayOutput(name="DP-1", x=0, y=0, width=2560, height=1600, scale=1.5, priority=1),
            DisplayOutput(name="Virtual-1", x=0, y=0, width=1920, height=1080, scale=1.0, priority=2),
        ]
        plan = compute_layout(outputs, "Virtual-1", position="right")
        self.assertEqual(plan.virtual_position, (1707, 0))
        self.assertEqual(plan.virtual_priority, 2)
        self.assertEqual(plan.physical_positions, {})

    def test_left_position_shifts_physical_non_negative(self) -> None:
        outputs = [
            DisplayOutput(name="DP-1", x=0, y=0, width=1920, height=1080, scale=1.0, priority=1),
            DisplayOutput(name="Virtual-1", x=0, y=0, width=1280, height=720, scale=1.0, priority=2),
        ]
        plan = compute_layout(outputs, "Virtual-1", position="left")
        self.assertEqual(plan.virtual_position, (0, 0))
        self.assertEqual(plan.physical_positions, {"DP-1": (1280, 0)})

    def test_above_and_below_with_rotated_physical_display(self) -> None:
        outputs = [
            DisplayOutput(name="DP-1", x=100, y=50, width=1920, height=1080, rotation=2, priority=2),
            DisplayOutput(name="Virtual-1", x=0, y=0, width=1920, height=1080, priority=3),
        ]
        above = compute_layout(outputs, "Virtual-1", position="above")
        self.assertEqual(above.virtual_position, (0, 0))
        self.assertEqual(above.physical_positions, {"DP-1": (0, 1080)})

        below = compute_layout(outputs, "Virtual-1", position="below")
        self.assertEqual(below.virtual_position, (0, 1920))
        self.assertEqual(below.physical_positions, {"DP-1": (0, 0)})

    def test_disabled_output_preserved_and_stop_renormalizes(self) -> None:
        outputs = [
            DisplayOutput(name="DP-1", x=1920, y=0, width=1920, height=1080, priority=1),
            DisplayOutput(name="HDMI-A-1", x=0, y=0, width=1920, height=1080, enabled=False, priority=2),
            DisplayOutput(name="Virtual-1", x=0, y=0, width=1920, height=1080, priority=3),
        ]
        plan_on = compute_layout(outputs, "Virtual-1", position="left", disabled_names=["HDMI-A-1"])
        self.assertEqual(plan_on.disable_outputs, ["HDMI-A-1"])
        self.assertEqual(plan_on.virtual_position, (0, 0))

        plan_off = compute_layout([o for o in outputs if o.name != "Virtual-1"], "Virtual-1")
        self.assertIsNone(plan_off.virtual_position)
        self.assertEqual(plan_off.physical_positions, {"DP-1": (0, 0)})

    def test_fallback_resolution_when_virtual_size_missing(self) -> None:
        outputs = [
            DisplayOutput(name="DP-1", x=0, y=0, width=1920, height=1080, priority=1),
            DisplayOutput(name="Virtual-1", x=0, y=0, width=0, height=0, priority=2),
        ]
        plan = compute_layout(outputs, "Virtual-1", position="left", fallback_resolution="1280x800")
        self.assertEqual(plan.virtual_size, (1280, 800))
        self.assertEqual(plan.physical_positions, {"DP-1": (1280, 0)})

    def test_no_active_physical_displays(self) -> None:
        outputs = [DisplayOutput(name="Virtual-1", width=1920, height=1080)]
        plan = compute_layout(outputs, "Virtual-1", position="right")
        self.assertEqual(plan.virtual_position, (0, 0))
        self.assertEqual(plan.virtual_priority, 1)

    def test_reclaims_physical_priorities_when_virtual_was_promoted(self) -> None:
        outputs = [
            DisplayOutput(name="Virtual-1", x=2560, y=0, width=1920, height=1080, priority=1),
            DisplayOutput(name="eDP-1", x=0, y=0, width=2560, height=1600, priority=2),
            DisplayOutput(name="HDMI-A-1", x=2560, y=1080, width=1920, height=1080, priority=4),
        ]
        plan = compute_layout(outputs, "Virtual-1", position="right")
        self.assertEqual(plan.physical_priorities, {"eDP-1": 1, "HDMI-A-1": 2})
        self.assertEqual(plan.virtual_priority, 3)

    def test_snap_virtual_position_and_custom_offset_no_overlap(self) -> None:
        # Multi-monitor asymmetric layout (small left display + large primary right display).
        outputs = [
            DisplayOutput(name="HDMI-A-1", x=0, y=0, width=1360, height=768, priority=2),
            DisplayOutput(name="eDP-1", x=1360, y=0, width=2560, height=1600, priority=1),
            DisplayOutput(name="Virtual-1", x=0, y=0, width=1920, height=1080, priority=3),
        ]
        # Preset 'above' with 2+ displays centers cleanly over primary eDP-1 (x=1360..3920).
        plan_above = compute_layout(outputs, "Virtual-1", position="above")
        self.assertEqual(plan_above.virtual_position, (1680, 0))
        self.assertEqual(plan_above.physical_positions, {"HDMI-A-1": (0, 1080), "eDP-1": (1360, 1080)})

        # Dragging onto an overlapping interior point snaps flush without overlapping either monitor.
        phys_rects = [(0, 0, 1360, 768), (1360, 0, 2560, 1600)]
        sx, sy = snap_virtual_position(1400, -900, 1920, 1080, phys_rects)
        self.assertEqual((sx, sy), (1360, -1080))
        self.assertEqual(infer_position_from_offset(sx, sy, 1920, 1080, phys_rects), "above")

        custom_plan = compute_layout(
            outputs, "Virtual-1", position="above", virtual_offset=(sx, sy)
        )
        self.assertEqual(custom_plan.virtual_position, (1360, 0))
        self.assertEqual(custom_plan.physical_positions, {"HDMI-A-1": (0, 1080), "eDP-1": (1360, 1080)})


class ConfigValidationTests(unittest.TestCase):
    def test_null_config_fields_use_defaults(self) -> None:
        cfg = normalize_config({"client_host": "192.168.1.50", "client_user": None, "use_sudo": True})
        self.assertEqual(cfg["client_mode"], "manual")
        self.assertEqual(cfg["client_user"], "")

        manual_cfg = normalize_config({"client_host": None, "client_mode": None})
        self.assertEqual(manual_cfg["client_mode"], "manual")
        self.assertEqual(validate_config(manual_cfg, require_client=True), [])

    def test_validate_rejects_invalid_fields(self) -> None:
        bad = DEFAULT_CONFIG.copy()
        bad.update({
            "display_backend": "unknown-wm",
            "client_mode": "ssh-systemd",
            "client_host": "-oProxyCommand=evil",
            "client_user": "alice@evil",
            "client_port": True,
            "refresh_rate": 60.5,
            "scale": float("nan"),
            "resolution": "000x000",
            "position": "diagonal",
            "ssh_timeout_sec": 0,
            "poll_interval_sec": -1,
            "use_sudo": "yes",
            "disable_client_input": "no",
        })
        errors = validate_config(bad, require_client=True)
        self.assertGreaterEqual(len(errors), 11)

    def test_corrupt_json_falls_back_to_defaults(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            p = pathlib.Path(tmp) / "config.json"
            p.write_text("{broken", encoding="utf-8")
            self.assertEqual(load_config(p), DEFAULT_CONFIG)

    def test_save_config_writes_atomically_without_leftover_tmp_files(self) -> None:
        import tempfile

        from linux_sidecar.config import save_config

        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            p = root / "config.json"
            cfg = DEFAULT_CONFIG.copy()
            cfg["disable_client_input"] = True
            save_config(p, cfg)
            loaded = load_config(p)
            self.assertTrue(loaded["disable_client_input"])
            self.assertEqual([f.name for f in root.iterdir()], ["config.json"])

    def test_default_config_path_respects_xdg_and_env(self) -> None:
        import os
        import tempfile
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as tmp:
            xdg = pathlib.Path(tmp)
            env = {k: v for k, v in os.environ.items() if k != "LINUX_SIDECAR_CONFIG"}
            env["XDG_CONFIG_HOME"] = str(xdg)
            with patch.dict(os.environ, env, clear=True):
                self.assertEqual(default_config_path(), xdg / "linux-sidecar" / "config.json")
                override = xdg / "custom.json"
                with patch.dict(os.environ, {"LINUX_SIDECAR_CONFIG": str(override)}):
                    self.assertEqual(default_config_path(), override)


if __name__ == "__main__":
    unittest.main()
