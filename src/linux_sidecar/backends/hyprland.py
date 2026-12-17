"""Hyprland backend using hyprctl headless outputs."""

from __future__ import annotations

import json
import shutil
import subprocess
import time

from linux_sidecar.backends.base import DisplayBackend
from linux_sidecar.config import parse_resolution, str_field
from linux_sidecar.layout import DisplayOutput, compute_layout, config_virtual_offset


def _hypr_rotation(transform: int) -> int:
    # Hyprland transform 1/3/5/7 correspond to 90/270-degree orientations.
    return 2 if transform in (1, 3, 5, 7) else 1


class HyprlandBackend(DisplayBackend):
    name = "hyprland"

    def sunshine_capture_hint(self) -> str:
        return "wlr"

    def missing_requirements(self) -> list[str]:
        return [] if shutil.which("hyprctl") else ["hyprctl"]

    def virtual_output_name(self) -> str:
        explicit = str_field(self.config, "virtual_output_name")
        if explicit:
            return explicit
        monitor_id = str_field(self.config, "virtual_monitor_id", "1") or "1"
        return f"HEADLESS-{monitor_id}"

    def _query_monitors(self) -> list[dict]:
        res = subprocess.run(["hyprctl", "-j", "monitors", "all"], capture_output=True, text=True, timeout=5)
        if res.returncode != 0:
            res = subprocess.run(["hyprctl", "-j", "monitors"], capture_output=True, text=True, timeout=5)
            if res.returncode != 0:
                return []
        data = json.loads(res.stdout)
        return data if isinstance(data, list) else []

    def _parse_monitors(self, monitors: list[dict]) -> list[DisplayOutput]:
        outputs: list[DisplayOutput] = []
        for idx, mon in enumerate(monitors, start=1):
            name = mon.get("name")
            if not name:
                continue
            outputs.append(
                DisplayOutput(
                    name=str(name),
                    x=int(mon.get("x", 0)),
                    y=int(mon.get("y", 0)),
                    width=int(mon.get("width", 0)),
                    height=int(mon.get("height", 0)),
                    scale=float(mon.get("scale", 1.0) or 1.0),
                    rotation=_hypr_rotation(int(mon.get("transform", 0) or 0)),
                    connected=True,
                    enabled=not bool(mon.get("disabled", False)),
                    priority=idx,
                )
            )
        return outputs

    def list_outputs(self) -> list[DisplayOutput]:
        try:
            monitors = self._query_monitors()
        except Exception:
            return []
        return self._parse_monitors(monitors)

    def is_virtual_present(self) -> bool:
        target = self.virtual_output_name()
        return any(o.name == target for o in self.list_outputs())

    def create_virtual(self, resolution: str, refresh_rate: int, scale: float) -> tuple[bool, str]:
        target = self.virtual_output_name()
        if self.is_virtual_present():
            return True, f"Virtual output '{target}' already exists."

        try:
            res = subprocess.run(
                ["hyprctl", "output", "create", "headless", target],
                capture_output=True,
                text=True,
                timeout=5,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return False, f"Failed to run hyprctl: {exc}"

        if res.returncode != 0:
            return False, res.stderr.strip() or res.stdout.strip() or "hyprctl output create failed."

        for _ in range(20):
            if self.is_virtual_present():
                width, height = parse_resolution(resolution)
                subprocess.run(
                    [
                        "hyprctl",
                        "keyword",
                        "monitor",
                        f"{target},{width}x{height}@{refresh_rate},auto,{scale}",
                    ],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=5,
                )
                return True, f"Created headless output '{target}'."
            time.sleep(0.1)

        return False, f"Headless output '{target}' did not appear in hyprctl monitors."

    def destroy_virtual(self) -> tuple[bool, str]:
        target = self.virtual_output_name()
        if not self.is_virtual_present():
            return True, f"Virtual output '{target}' already removed."
        try:
            subprocess.run(
                ["hyprctl", "output", "remove", target],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return False, f"Failed to remove headless output '{target}': {exc}"
        return True, f"Removed headless output '{target}'."

    def arrange(self, disabled_names: list[str] | None = None) -> bool:
        try:
            raw_monitors = self._query_monitors()
            raw_by_name = {str(m.get("name")): m for m in raw_monitors if m.get("name")}
            outputs = self._parse_monitors(raw_monitors)
            target = self.virtual_output_name()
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

            by_name = {o.name: o for o in outputs}
            for name in plan.disable_outputs:
                subprocess.run(
                    ["hyprctl", "keyword", "monitor", f"{name},disable"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=5,
                )
            for name, (px, py) in plan.physical_positions.items():
                out = by_name[name]
                raw = raw_by_name.get(name, {})
                mode_spec = f"{out.width}x{out.height}"
                raw_rate = raw.get("refreshRate")
                if isinstance(raw_rate, (int, float)) and not isinstance(raw_rate, bool) and raw_rate > 0:
                    mode_spec = f"{mode_spec}@{raw_rate:.2f}"
                mon_spec = f"{name},{mode_spec},{px}x{py},{out.scale}"
                raw_transform = int(raw.get("transform", 0) or 0)
                if raw_transform:
                    mon_spec = f"{mon_spec},transform,{raw_transform}"
                subprocess.run(
                    [
                        "hyprctl",
                        "keyword",
                        "monitor",
                        mon_spec,
                    ],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=5,
                )
            if plan.virtual_position is not None:
                vx, vy = plan.virtual_position
                virt_out = by_name.get(target)
                virt_raw = raw_by_name.get(target, {})
                if virt_out is not None and virt_out.width > 0 and virt_out.height > 0:
                    width, height = virt_out.width, virt_out.height
                else:
                    width, height = parse_resolution(res_str)
                virt_rate = virt_raw.get("refreshRate")
                if isinstance(virt_rate, (int, float)) and not isinstance(virt_rate, bool) and virt_rate > 0:
                    rate_str = (
                        str(int(round(virt_rate)))
                        if abs(virt_rate - round(virt_rate)) < 1e-3
                        else f"{virt_rate:.2f}"
                    )
                else:
                    rate_str = str(fps)
                eff_scale = virt_out.scale if virt_out is not None and virt_out.scale > 0 else v_scale
                res = subprocess.run(
                    [
                        "hyprctl",
                        "keyword",
                        "monitor",
                        f"{target},{width}x{height}@{rate_str},{vx}x{vy},{eff_scale}",
                    ],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=5,
                )
                return res.returncode == 0
            return True
        except Exception:
            return False
