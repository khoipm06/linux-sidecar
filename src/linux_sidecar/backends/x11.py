"""X11 backend using xrandr and cvt."""

from __future__ import annotations

import re
import shlex
import shutil
import subprocess

from linux_sidecar.backends.base import DisplayBackend
from linux_sidecar.config import parse_resolution, str_field
from linux_sidecar.layout import DisplayOutput, compute_layout, config_virtual_offset

XRANDR_HEADER_RE = re.compile(
    r"^(\S+)\s+(connected|disconnected)\s*(primary\s+)?(?:(\d+)x(\d+)\+(-?\d+)\+(-?\d+))?"
)
MODELINE_RE = re.compile(r'Modeline\s+"([^"]+)"\s+(.*)$')


class X11Backend(DisplayBackend):
    name = "x11"

    def sunshine_capture_hint(self) -> str:
        return "x11"

    def missing_requirements(self) -> list[str]:
        return [] if shutil.which("xrandr") else ["xrandr"]

    def _query_xrandr(self) -> str:
        res = subprocess.run(["xrandr", "--query"], capture_output=True, text=True, timeout=5)
        return res.stdout if res.returncode == 0 else ""

    def list_outputs(self) -> list[DisplayOutput]:
        raw = self._query_xrandr()
        outputs: list[DisplayOutput] = []
        prio = 1
        for line in raw.splitlines():
            match = XRANDR_HEADER_RE.match(line)
            if not match:
                continue
            name, state, primary, w_s, h_s, x_s, y_s = match.groups()
            enabled = w_s is not None and h_s is not None
            outputs.append(
                DisplayOutput(
                    name=name,
                    x=int(x_s) if x_s is not None else 0,
                    y=int(y_s) if y_s is not None else 0,
                    width=int(w_s) if w_s is not None else 0,
                    height=int(h_s) if h_s is not None else 0,
                    scale=1.0,
                    rotation=1,
                    connected=(state == "connected" or enabled),
                    enabled=enabled,
                    priority=1 if primary else (prio + 1),
                )
            )
            prio += 1
        return outputs

    def virtual_output_name(self) -> str:
        for key in ("x11_output_name", "virtual_output_name"):
            explicit = str_field(self.config, key)
            if explicit:
                return explicit
        outputs = self.list_outputs()
        for candidate in outputs:
            if candidate.name.upper().startswith("VIRTUAL"):
                return candidate.name
        return "VIRTUAL1"

    def is_virtual_present(self) -> bool:
        target = self.virtual_output_name()
        return any(o.name == target and o.enabled for o in self.list_outputs())

    def _ensure_mode(self, output_name: str, width: int, height: int, refresh_rate: int) -> str | None:
        raw = self._query_xrandr()
        simple_mode = f"{width}x{height}"
        in_block = False
        for line in raw.splitlines():
            header = XRANDR_HEADER_RE.match(line)
            if header:
                in_block = header.group(1) == output_name
                continue
            if in_block and line.startswith("   "):
                mode_token = line.strip().split()[0]
                if mode_token == simple_mode or mode_token.startswith(f"{simple_mode}_"):
                    return mode_token

        if not shutil.which("cvt"):
            return None
        cvt_res = subprocess.run(
            ["cvt", str(width), str(height), str(refresh_rate)],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if cvt_res.returncode != 0:
            return None
        for line in cvt_res.stdout.splitlines():
            match = MODELINE_RE.search(line)
            if match:
                mode_name, timing = match.groups()
                subprocess.run(
                    ["xrandr", "--newmode", mode_name, *shlex.split(timing)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=5,
                )
                add_res = subprocess.run(
                    ["xrandr", "--addmode", output_name, mode_name],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=5,
                )
                return mode_name if add_res.returncode == 0 else None
        return None

    def create_virtual(self, resolution: str, refresh_rate: int, scale: float) -> tuple[bool, str]:
        del scale
        target = self.virtual_output_name()
        outputs = self.list_outputs()
        if not any(o.name == target for o in outputs):
            return (
                False,
                f"X11 output '{target}' not found. Load a virtual/dummy output driver (e.g. VKMS or dummy) "
                "or set x11_output_name to an available disconnected connector.",
            )

        width, height = parse_resolution(resolution)
        mode_name = self._ensure_mode(target, width, height, refresh_rate)
        if not mode_name:
            return False, f"Failed to create or locate mode {resolution}@{refresh_rate} for '{target}'."

        res = subprocess.run(
            ["xrandr", "--output", target, "--mode", mode_name],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if res.returncode != 0:
            return False, res.stderr.strip() or f"xrandr failed to enable '{target}'."
        return True, f"Enabled X11 output '{target}' ({mode_name})."

    def destroy_virtual(self) -> tuple[bool, str]:
        target = self.virtual_output_name()
        res = subprocess.run(
            ["xrandr", "--output", target, "--off"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if res.returncode != 0:
            return False, res.stderr.strip() or f"xrandr failed to disable '{target}'."
        return True, f"Disabled X11 output '{target}'."

    def arrange(self, disabled_names: list[str] | None = None) -> bool:
        try:
            outputs = self.list_outputs()
            target = self.virtual_output_name()
            res_str = str_field(self.config, "resolution", "1920x1080")
            plan = compute_layout(
                outputs=outputs,
                virtual_name=target,
                position=str_field(self.config, "position", "right"),
                disabled_names=disabled_names,
                fallback_resolution=res_str,
                virtual_offset=config_virtual_offset(self.config),
            )
            cmd = ["xrandr"]
            for name in plan.disable_outputs:
                cmd.extend(["--output", name, "--off"])
            for name, (px, py) in plan.physical_positions.items():
                cmd.extend(["--output", name, "--pos", f"{px}x{py}"])
            if plan.virtual_position is not None:
                vx, vy = plan.virtual_position
                cmd.extend(["--output", target, "--pos", f"{vx}x{vy}"])
            if len(cmd) == 1:
                return True
            res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
            return res.returncode == 0
        except Exception:
            return False
