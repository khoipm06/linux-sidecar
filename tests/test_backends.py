import os
import pathlib
import stat
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))

from linux_sidecar.backends import create_backend, detect_backend_name
from linux_sidecar.config import DEFAULT_CONFIG
from linux_sidecar.layout import DisplayOutput


def write_exec(directory: pathlib.Path, name: str, body: str) -> pathlib.Path:
    p = directory / name
    p.write_text("#!/usr/bin/env bash\nset -euo pipefail\n" + body + "\n", encoding="utf-8")
    p.chmod(p.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return p


class BackendTests(unittest.TestCase):
    def test_detect_backend_name_across_compositors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bin_dir = pathlib.Path(tmp)
            for tool in ("hyprctl", "swaymsg", "kscreen-doctor", "xrandr"):
                write_exec(bin_dir, tool, "exit 0")
            with patch.dict(os.environ, {"PATH": f"{bin_dir}:{os.environ.get('PATH', '')}"}):
                self.assertEqual(detect_backend_name({"HYPRLAND_INSTANCE_SIGNATURE": "abc"}), "hyprland")
                self.assertEqual(detect_backend_name({"SWAYSOCK": "/tmp/sway.sock"}), "sway")
                self.assertEqual(
                    detect_backend_name({"XDG_SESSION_TYPE": "wayland", "XDG_CURRENT_DESKTOP": "KDE"}),
                    "kde-wayland",
                )
                self.assertEqual(detect_backend_name({"XDG_SESSION_TYPE": "x11", "DISPLAY": ":0"}), "x11")
                self.assertIsNone(
                    detect_backend_name({"XDG_SESSION_TYPE": "wayland", "XDG_CURRENT_DESKTOP": "GNOME"})
                )

    def test_kde_wayland_backend_create_arrange_destroy(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = pathlib.Path(tmp)
            bin_dir = tmp_path / "bin"
            bin_dir.mkdir()
            state = tmp_path / "state"
            state.mkdir()
            log = tmp_path / "calls.log"

            kde_with_virt = (
                '{"outputs":[{"name":"DP-1","connected":true,"enabled":true,"pos":{"x":0,"y":0},'
                '"size":{"width":1920,"height":1080},"scale":1.0,"rotation":1,"priority":1},'
                '{"name":"Virtual-1","connected":true,"enabled":true,"pos":{"x":0,"y":0},'
                '"size":{"width":1280,"height":720},"scale":1.0,"rotation":1,"priority":2}]}'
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
  if [[ -f "{state}/virtual" ]]; then
    echo '{kde_with_virt}'
  else
    echo '{kde_no_virt}'
  fi
  exit 0
fi
if [[ "${{1:-}}" == "-o" ]]; then
  [[ -f "{state}/virtual" ]] && printf '\\x1b[32mVirtual-1\\x1b[0m\\n'
  exit 0
fi
echo "kscreen-doctor $*" >> "{log}"
""",
            )
            write_exec(bin_dir, "krfb-virtualmonitor", "exit 0")
            write_exec(
                bin_dir,
                "systemd-run",
                f'touch "{state}/virtual"; echo "systemd-run $*" >> "{log}"',
            )
            write_exec(
                bin_dir,
                "systemctl",
                f"""
if [[ "$*" == *"is-active"* ]]; then
  [[ -f "{state}/virtual" ]] && exit 0 || exit 3
fi
if [[ "$*" == *"stop krfb-virtualmonitor.service"* ]]; then
  rm -f "{state}/virtual"
fi
echo "systemctl $*" >> "{log}"
""",
            )

            cfg = DEFAULT_CONFIG.copy()
            cfg.update({"display_backend": "kde-wayland", "resolution": "1280x720", "position": "right"})
            with patch.dict(os.environ, {"PATH": f"{bin_dir}:{os.environ.get('PATH', '')}"}):
                backend = create_backend(cfg)
                self.assertIsNotNone(backend)
                self.assertEqual(backend.sunshine_capture_hint(), "kwin")
                ok, _ = backend.create_virtual("1280x720", 60, 1.0)
                self.assertTrue(ok)
                self.assertTrue(backend.arrange([]))
                ok_d, _ = backend.destroy_virtual()
                self.assertTrue(ok_d)
                self.assertFalse(backend.is_active())

            logged = log.read_text(encoding="utf-8")
            self.assertIn("output.Virtual-1.position.1920,0", logged)
            self.assertIn("output.Virtual-1.priority.2", logged)

    def test_hyprland_backend_create_arrange_destroy(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = pathlib.Path(tmp)
            bin_dir = tmp_path / "bin"
            bin_dir.mkdir()
            state = tmp_path / "state"
            state.mkdir()
            log = tmp_path / "calls.log"

            hypr_with_hl = (
                '[{"name":"DP-1","x":0,"y":0,"width":1920,"height":1080,"scale":1.0,'
                '"transform":0,"disabled":false},'
                '{"name":"HEADLESS-1","x":0,"y":0,"width":1280,"height":720,"scale":1.0,'
                '"transform":0,"disabled":false}]'
            )
            hypr_no_hl = (
                '[{"name":"DP-1","x":0,"y":0,"width":1920,"height":1080,"scale":1.0,'
                '"transform":0,"disabled":false}]'
            )
            write_exec(
                bin_dir,
                "hyprctl",
                f"""
echo "hyprctl $*" >> "{log}"
if [[ "${{1:-}}" == "-j" && "${{2:-}}" == "monitors" ]]; then
  if [[ -f "{state}/headless" ]]; then
    echo '{hypr_with_hl}'
  else
    echo '{hypr_no_hl}'
  fi
  exit 0
fi
if [[ "${{1:-}}" == "output" && "${{2:-}}" == "create" ]]; then
  touch "{state}/headless"
elif [[ "${{1:-}}" == "output" && "${{2:-}}" == "remove" ]]; then
  rm -f "{state}/headless"
fi
""",
            )
            cfg = DEFAULT_CONFIG.copy()
            cfg.update({
                "display_backend": "hyprland",
                "resolution": "1280x720",
                "refresh_rate": 60,
                "position": "left",
            })
            with patch.dict(os.environ, {"PATH": f"{bin_dir}:{os.environ.get('PATH', '')}"}):
                backend = create_backend(cfg)
                self.assertEqual(backend.sunshine_capture_hint(), "wlr")
                ok, _ = backend.create_virtual("1280x720", 60, 1.0)
                self.assertTrue(ok)
                self.assertTrue(backend.arrange([]))
                ok_d, _ = backend.destroy_virtual()
                self.assertTrue(ok_d)

            logged = log.read_text(encoding="utf-8")
            self.assertIn("output create headless HEADLESS-1", logged)
            self.assertIn("keyword monitor DP-1,1920x1080,1280x0,1.0", logged)
            self.assertIn("keyword monitor HEADLESS-1,1280x720@60,0x0,1.0", logged)
            self.assertIn("output remove HEADLESS-1", logged)

    def test_hyprland_arrange_preserves_refresh_rate_and_transform(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = pathlib.Path(tmp)
            bin_dir = tmp_path / "bin"
            bin_dir.mkdir()
            log = tmp_path / "calls.log"
            monitors_json = (
                '[{"name":"DP-1","x":0,"y":0,"width":2560,"height":1440,"refreshRate":144.0,'
                '"scale":1.0,"transform":1,"disabled":false},'
                '{"name":"HEADLESS-1","x":0,"y":0,"width":1920,"height":1080,"refreshRate":60.0,'
                '"scale":1.0,"transform":0,"disabled":false}]'
            )
            write_exec(
                bin_dir,
                "hyprctl",
                f"""
echo "hyprctl $*" >> "{log}"
if [[ "${{1:-}}" == "-j" && "${{2:-}}" == "monitors" ]]; then
  echo '{monitors_json}'
  exit 0
fi
""",
            )
            cfg = DEFAULT_CONFIG.copy()
            cfg.update({
                "display_backend": "hyprland",
                "resolution": "1920x1080",
                "refresh_rate": 60,
                "position": "left",
            })
            with patch.dict(os.environ, {"PATH": f"{bin_dir}:{os.environ.get('PATH', '')}"}):
                backend = create_backend(cfg)
                self.assertTrue(backend.arrange([]))
            logged = log.read_text(encoding="utf-8")
            self.assertIn("keyword monitor DP-1,2560x1440@144.00,1920x0,1.0,transform,1", logged)
            # arrange() should query monitors only once.
            self.assertEqual(logged.count("hyprctl -j monitors"), 1)

    def test_hyprland_and_sway_arrange_preserve_active_virtual_mode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = pathlib.Path(tmp)
            bin_dir = tmp_path / "bin"
            bin_dir.mkdir()
            hypr_log = tmp_path / "hypr.log"
            sway_log = tmp_path / "sway.log"

            hypr_json = (
                '[{"name":"DP-1","x":0,"y":0,"width":1920,"height":1080,"refreshRate":60.0,'
                '"scale":1.0,"transform":0,"disabled":false},'
                '{"name":"HEADLESS-1","x":0,"y":0,"width":2560,"height":1600,"refreshRate":120.0,'
                '"scale":1.5,"transform":0,"disabled":false}]'
            )
            write_exec(
                bin_dir,
                "hyprctl",
                f"""
echo "hyprctl $*" >> "{hypr_log}"
if [[ "${{1:-}}" == "-j" && "${{2:-}}" == "monitors" ]]; then
  echo '{hypr_json}'
  exit 0
fi
""",
            )

            sway_json = (
                '[{"name":"DP-1","active":true,"scale":1.0,"transform":"normal",'
                '"rect":{"x":0,"y":0,"width":1920,"height":1080},'
                '"current_mode":{"width":1920,"height":1080,"refresh":60000}},'
                '{"name":"HEADLESS-1","active":true,"scale":1.5,"transform":"normal",'
                '"rect":{"x":0,"y":0,"width":1707,"height":1067},'
                '"current_mode":{"width":2560,"height":1600,"refresh":120000}}]'
            )
            write_exec(
                bin_dir,
                "swaymsg",
                f"""
echo "swaymsg $*" >> "{sway_log}"
if [[ "${{1:-}}" == "-t" && "${{2:-}}" == "get_outputs" ]]; then
  echo '{sway_json}'
  exit 0
fi
""",
            )

            with patch.dict(os.environ, {"PATH": f"{bin_dir}:{os.environ.get('PATH', '')}"}):
                cfg_h = DEFAULT_CONFIG.copy()
                cfg_h.update({
                    "display_backend": "hyprland",
                    "resolution": "1920x1080",
                    "refresh_rate": 60,
                    "position": "right",
                })
                self.assertTrue(create_backend(cfg_h).arrange([]))

                cfg_s = DEFAULT_CONFIG.copy()
                cfg_s.update({
                    "display_backend": "sway",
                    "resolution": "1920x1080",
                    "refresh_rate": 60,
                    "position": "right",
                })
                self.assertTrue(create_backend(cfg_s).arrange([]))

            self.assertIn(
                "keyword monitor HEADLESS-1,2560x1600@120,1920x0,1.5",
                hypr_log.read_text(encoding="utf-8"),
            )
            self.assertIn(
                "swaymsg output HEADLESS-1 mode 2560x1600@120Hz pos 1920 0 scale 1.5 enable",
                sway_log.read_text(encoding="utf-8"),
            )

    def test_kde_destroy_virtual_reports_failure_when_output_persists(self) -> None:
        cfg = DEFAULT_CONFIG.copy()
        cfg["display_backend"] = "kde-wayland"
        backend = create_backend(cfg)
        with (
            patch("subprocess.run"),
            patch("time.sleep"),
            patch.object(backend, "is_virtual_present", return_value=True),
        ):
            ok, msg = backend.destroy_virtual()
        self.assertFalse(ok)
        self.assertIn("still present", msg)

    def test_kde_arrange_restores_physical_priority_and_clears_mirror(self) -> None:
        cfg = DEFAULT_CONFIG.copy()
        cfg["display_backend"] = "kde-wayland"
        cfg["position"] = "right"
        backend = create_backend(cfg)
        outputs = [
            DisplayOutput(name="Virtual-1", x=1920, y=0, width=1920, height=1080, priority=1),
            DisplayOutput(name="DP-1", x=0, y=0, width=1920, height=1080, priority=2),
        ]
        fake_res = type("Res", (), {"returncode": 0})()
        with (
            patch.object(backend, "list_outputs", return_value=outputs),
            patch("subprocess.run", return_value=fake_res) as run_mock,
        ):
            self.assertTrue(backend.arrange([]))
        cmd = run_mock.call_args[0][0]
        self.assertEqual(cmd[0], "kscreen-doctor")
        self.assertIn("output.DP-1.mirror.none", cmd)
        self.assertIn("output.DP-1.priority.1", cmd)
        self.assertIn("output.Virtual-1.mirror.none", cmd)
        self.assertIn("output.Virtual-1.priority.2", cmd)

    def test_kde_arrange_recovers_disabled_physical_outputs_when_virtual_absent(self) -> None:
        cfg = DEFAULT_CONFIG.copy()
        cfg["display_backend"] = "kde-wayland"
        backend = create_backend(cfg)
        outputs = [
            DisplayOutput(
                name="DP-1", x=1920, y=0, width=1920, height=1080, connected=True, enabled=False, priority=2
            ),
        ]
        fake_res = type("Res", (), {"returncode": 0})()
        with (
            patch.object(backend, "list_outputs", return_value=outputs),
            patch("subprocess.run", return_value=fake_res) as run_mock,
        ):
            self.assertTrue(backend.arrange([]))
        cmd = run_mock.call_args[0][0]
        self.assertIn("output.DP-1.enable", cmd)
        self.assertIn("output.DP-1.mirror.none", cmd)
        self.assertIn("output.DP-1.priority.1", cmd)
        self.assertIn("output.DP-1.position.0,0", cmd)

    def test_sway_backend_create_arrange_destroy(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = pathlib.Path(tmp)
            bin_dir = tmp_path / "bin"
            bin_dir.mkdir()
            state = tmp_path / "state"
            state.mkdir()
            log = tmp_path / "calls.log"

            sway_with_hl = (
                '[{"name":"DP-1","active":true,"scale":1.0,"transform":"normal",'
                '"rect":{"x":0,"y":0,"width":1920,"height":1080},'
                '"current_mode":{"width":1920,"height":1080}},'
                '{"name":"HEADLESS-1","active":true,"scale":1.0,"transform":"normal",'
                '"rect":{"x":0,"y":0,"width":1280,"height":720},'
                '"current_mode":{"width":1280,"height":720}}]'
            )
            sway_no_hl = (
                '[{"name":"DP-1","active":true,"scale":1.0,"transform":"normal",'
                '"rect":{"x":0,"y":0,"width":1920,"height":1080},'
                '"current_mode":{"width":1920,"height":1080}}]'
            )
            write_exec(
                bin_dir,
                "swaymsg",
                f"""
echo "swaymsg $*" >> "{log}"
if [[ "${{1:-}}" == "-t" && "${{2:-}}" == "get_outputs" ]]; then
  if [[ -f "{state}/headless" ]]; then
    echo '{sway_with_hl}'
  else
    echo '{sway_no_hl}'
  fi
  exit 0
fi
if [[ "${{1:-}}" == "create_output" ]]; then
  touch "{state}/headless"
elif [[ "$*" == *"unplug"* ]]; then
  rm -f "{state}/headless"
fi
""",
            )
            cfg = DEFAULT_CONFIG.copy()
            cfg.update({
                "display_backend": "sway",
                "resolution": "1280x720",
                "refresh_rate": 60,
                "position": "right",
            })
            with patch.dict(os.environ, {"PATH": f"{bin_dir}:{os.environ.get('PATH', '')}"}):
                backend = create_backend(cfg)
                self.assertEqual(backend.sunshine_capture_hint(), "wlr")
                ok, _ = backend.create_virtual("1280x720", 60, 1.0)
                self.assertTrue(ok)
                self.assertTrue(backend.arrange([]))
                ok_d, _ = backend.destroy_virtual()
                self.assertTrue(ok_d)

            logged = log.read_text(encoding="utf-8")
            self.assertIn("swaymsg create_output HEADLESS-1", logged)
            self.assertIn("swaymsg output HEADLESS-1 mode 1280x720@60Hz pos 1920 0 scale 1.0 enable", logged)
            self.assertIn("swaymsg output HEADLESS-1 unplug", logged)

    def test_x11_backend_create_arrange_destroy(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = pathlib.Path(tmp)
            bin_dir = tmp_path / "bin"
            bin_dir.mkdir()
            state = tmp_path / "state"
            state.mkdir()
            log = tmp_path / "calls.log"

            write_exec(
                bin_dir,
                "cvt",
                (
                    'echo "# 1280x720 59.86 Hz (CVT)"\n'
                    'echo \'Modeline "1280x720_60.00"  74.50  1280 1344 1472 1664  '
                    '720 723 728 748 -hsync +vsync\''
                ),
            )
            write_exec(
                bin_dir,
                "xrandr",
                f"""
if [[ "${{1:-}}" == "--query" ]]; then
  echo "Screen 0: minimum 320 x 200, current 3200 x 1080, maximum 8192 x 8192"
  echo "DP-1 connected primary 1920x1080+0+0 (normal left inverted right x axis y axis) 500mm x 300mm"
  echo "   1920x1080     60.00*+"
  if [[ -f "{state}/virtual" ]]; then
    echo "VIRTUAL1 connected 1280x720+0+0 (normal left inverted right x axis y axis)"
    echo "   1280x720_60.00  59.86*"
  else
    echo "VIRTUAL1 disconnected (normal left inverted right x axis y axis)"
  fi
  exit 0
fi
echo "xrandr $*" >> "{log}"
if [[ "$*" == *"--mode 1280x720_60.00"* ]]; then
  touch "{state}/virtual"
elif [[ "$*" == *"--off"* ]]; then
  rm -f "{state}/virtual"
fi
""",
            )
            cfg = DEFAULT_CONFIG.copy()
            cfg.update({
                "display_backend": "x11",
                "resolution": "1280x720",
                "refresh_rate": 60,
                "position": "right",
            })
            with patch.dict(os.environ, {"PATH": f"{bin_dir}:{os.environ.get('PATH', '')}"}):
                backend = create_backend(cfg)
                self.assertEqual(backend.sunshine_capture_hint(), "x11")
                ok, _ = backend.create_virtual("1280x720", 60, 1.0)
                self.assertTrue(ok)
                self.assertTrue(backend.arrange([]))
                ok_d, _ = backend.destroy_virtual()
                self.assertTrue(ok_d)

            logged = log.read_text(encoding="utf-8")
            self.assertIn("--newmode 1280x720_60.00", logged)
            self.assertIn("--addmode VIRTUAL1 1280x720_60.00", logged)
            self.assertIn("--output VIRTUAL1 --pos 1920x0", logged)
            self.assertIn("--output VIRTUAL1 --off", logged)

    def test_custom_backend_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = pathlib.Path(tmp)
            marker = tmp_path / "created"
            cfg = DEFAULT_CONFIG.copy()
            cfg.update({
                "display_backend": "custom",
                "backend_create_cmd": f'printf "%s" "$LINUX_SIDECAR_WIDTH" > "{marker}"',
                "backend_destroy_cmd": f'rm -f "{marker}"',
            })
            with patch.dict(os.environ, {"XDG_RUNTIME_DIR": str(tmp_path)}):
                backend = create_backend(cfg)
                ok, _ = backend.create_virtual("1920x1080", 60, 1.0)
                self.assertTrue(ok)
                self.assertEqual(marker.read_text(encoding="utf-8"), "1920")
                self.assertTrue(backend.is_active())
                ok_d, _ = backend.destroy_virtual()
                self.assertTrue(ok_d)
                self.assertFalse(marker.exists())
                self.assertFalse(backend.is_active())


if __name__ == "__main__":
    unittest.main()
