"""Sway / wlroots backend using swaymsg headless outputs."""

from __future__ import annotations

import json
import shutil
import subprocess
import time

from linux_sidecar.backends.base import DisplayBackend
from linux_sidecar.config import parse_resolution, str_field
from linux_sidecar.layout import DisplayOutput, compute_layout, config_virtual_offset


class SwayBackend(DisplayBackend):
    name = "sway"

    def sunshine_capture_hint(self) -> str:
        return "wlr"

    def missing_requirements(self) -> list[str]:
        return [] if shutil.which("swaymsg") else ["swaymsg"]

    def virtual_output_name(self) -> str:
        explicit = str_field(self.config, "virtual_output_name")
        if explicit:
            return explicit
        monitor_id = str_field(self.config, "virtual_monitor_id", "1") or "1"
        return f"HEADLESS-{monitor_id}"

    def _query_outputs(self) -> list[dict]:
        res = subprocess.run(["swaymsg", "-t", "get_outputs"], capture_output=True, text=True, timeout=5)
        if res.returncode != 0:
            return []
        data = json.loads(res.stdout)
        return data if isinstance(data, list) else []

    def _parse_outputs(self, raw: list[dict]) -> list[DisplayOutput]:
        outputs: list[DisplayOutput] = []
        for idx, o in enumerate(raw, start=1):
            name = o.get("name")
            if not name:
                continue
            rect = o.get("rect") or {}
            mode = o.get("current_mode") or {}
            transform = str(o.get("transform", "normal"))
            rotation = 2 if transform in ("90", "270", "flipped-90", "flipped-270") else 1
            scale = float(o.get("scale", 1.0) or 1.0)
            width = int(mode.get("width") or round(int(rect.get("width", 0)) * scale))
            height = int(mode.get("height") or round(int(rect.get("height", 0)) * scale))
            outputs.append(
                DisplayOutput(
                    name=str(name),
                    x=int(rect.get("x", 0)),
                    y=int(rect.get("y", 0)),
                    width=width,
                    height=height,
                    scale=scale,
                    rotation=rotation,
                    connected=True,
                    enabled=bool(o.get("active", True)),
                    priority=idx,
                )
            )
        return outputs

    def list_outputs(self) -> list[DisplayOutput]:
        try:
            raw = self._query_outputs()
        except Exception:
            return []
        return self._parse_outputs(raw)

    def is_virtual_present(self) -> bool:
        target = self.virtual_output_name()
        return any(o.name == target and o.enabled for o in self.list_outputs())

    def create_virtual(self, resolution: str, refresh_rate: int, scale: float) -> tuple[bool, str]:
        target = self.virtual_output_name()
        existing = {o.name: o for o in self.list_outputs()}
        if target in existing and existing[target].enabled:
            return True, f"Virtual output '{target}' already exists."

        if target in existing and not existing[target].enabled:
            subprocess.run(
                ["swaymsg", "output", target, "enable"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
            )
        else:
            try:
                res = subprocess.run(
                    ["swaymsg", "create_output", target],
                    capture_output=True,
                    text=True,
                    timeout=5,
                )
                if res.returncode != 0:
                    res = subprocess.run(
                        ["swaymsg", "create_output"],
                        capture_output=True,
                        text=True,
                        timeout=5,
                    )
                    if res.returncode != 0:
                        return False, res.stderr.strip() or "swaymsg create_output failed."
            except (OSError, subprocess.TimeoutExpired) as exc:
                return False, f"Failed to run swaymsg: {exc}"

        width, height = parse_resolution(resolution)
        for _ in range(20):
            outputs = self.list_outputs()
            matched = next(
                (o.name for o in outputs if o.name == target or o.name.startswith("HEADLESS-")),
                None,
            )
            if matched:
                subprocess.run(
                    [
                        "swaymsg",
                        "output",
                        matched,
                        "mode",
                        f"{width}x{height}@{refresh_rate}Hz",
                        "scale",
                        str(scale),
                        "enable",
                    ],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=5,
                )
                return True, f"Created Sway headless output '{matched}'."
            time.sleep(0.1)

        return False, f"Headless output '{target}' did not appear in swaymsg -t get_outputs."

    def destroy_virtual(self) -> tuple[bool, str]:
        target = self.virtual_output_name()
        outputs = self.list_outputs()
        if not any(o.name == target for o in outputs):
            fallback = next((o.name for o in outputs if o.name.startswith("HEADLESS-")), None)
            if not fallback:
                return True, f"Virtual output '{target}' already removed."
            target = fallback

        try:
            res = subprocess.run(
                ["swaymsg", "output", target, "unplug"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
            )
            if res.returncode != 0:
                subprocess.run(
                    ["swaymsg", "output", target, "disable"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=5,
                )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return False, f"Failed to remove Sway output '{target}': {exc}"
        return True, f"Removed Sway output '{target}'."

    def arrange(self, disabled_names: list[str] | None = None) -> bool:
        try:
            raw = self._query_outputs()
            raw_by_name = {str(o.get("name")): o for o in raw if o.get("name")}
            outputs = self._parse_outputs(raw)
            target = self.virtual_output_name()
            if not any(o.name == target for o in outputs):
                fallback = next((o.name for o in outputs if o.name.startswith("HEADLESS-")), None)
                if fallback:
                    target = fallback

            res_str = str_field(self.config, "resolution", "1920x1080")
            fps = int(self.config.get("refresh_rate", 60))
            v_scale = float(self.config.get("scale", 1.0))

            plan = compute_layout(
                outputs=outputs,
                virtual_name=target,
                position=str_field(self.config, "position", "right"),
                disabled_names=disabled_names,
                fallback_resolution=res_str,
                virtual_offset=config_virtual_offset(self.config),
            )
            for name in plan.disable_outputs:
                subprocess.run(
                    ["swaymsg", "output", name, "disable"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=5,
                )
            for name, (px, py) in plan.physical_positions.items():
                subprocess.run(
                    ["swaymsg", "output", name, "pos", str(px), str(py)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=5,
                )
            if plan.virtual_position is not None:
                vx, vy = plan.virtual_position
                virt_raw = raw_by_name.get(target, {})
                virt_mode = virt_raw.get("current_mode") or {}
                if virt_mode.get("width") and virt_mode.get("height"):
                    width = int(virt_mode["width"])
                    height = int(virt_mode["height"])
                else:
                    width, height = parse_resolution(res_str)
                raw_refresh_mhz = virt_mode.get("refresh")
                if (
                    isinstance(raw_refresh_mhz, (int, float))
                    and not isinstance(raw_refresh_mhz, bool)
                    and raw_refresh_mhz > 0
                ):
                    eff_fps = max(1, round(raw_refresh_mhz / 1000))
                else:
                    eff_fps = fps
                eff_scale = float(virt_raw.get("scale", v_scale) or v_scale)
                res = subprocess.run(
                    [
                        "swaymsg",
                        "output",
                        target,
                        "mode",
                        f"{width}x{height}@{eff_fps}Hz",
                        "pos",
                        str(vx),
                        str(vy),
                        "scale",
                        str(eff_scale),
                        "enable",
                    ],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=5,
                )
                return res.returncode == 0
            return True
        except Exception:
            return False
