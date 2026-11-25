"""Custom command-based display backend for unsupported compositors, VKMS, or dummy plugs."""

from __future__ import annotations

import os
import pathlib
import subprocess

from linux_sidecar.backends.base import DisplayBackend
from linux_sidecar.config import parse_resolution, str_field
from linux_sidecar.layout import DisplayOutput


class CustomBackend(DisplayBackend):
    name = "custom"

    def sunshine_capture_hint(self) -> str:
        return "automatic"

    def missing_requirements(self) -> list[str]:
        return [] if str_field(self.config, "backend_create_cmd") else ["backend_create_cmd"]

    def virtual_output_name(self) -> str:
        return str_field(self.config, "virtual_output_name") or "CustomVirtual-1"

    def _state_file(self) -> pathlib.Path:
        runtime = os.environ.get("XDG_RUNTIME_DIR")
        if runtime:
            return pathlib.Path(runtime) / "linux-sidecar-custom-active"
        return pathlib.Path.home() / ".config" / "linux-sidecar" / "custom-active"

    def _env_for_hook(self, resolution: str, refresh_rate: int, scale: float) -> dict[str, str]:
        width, height = parse_resolution(resolution)
        env = os.environ.copy()
        env["LINUX_SIDECAR_WIDTH"] = str(width)
        env["LINUX_SIDECAR_HEIGHT"] = str(height)
        env["LINUX_SIDECAR_REFRESH_RATE"] = str(refresh_rate)
        env["LINUX_SIDECAR_SCALE"] = str(scale)
        env["LINUX_SIDECAR_POSITION"] = str_field(self.config, "position", "right")
        env["LINUX_SIDECAR_OUTPUT_NAME"] = self.virtual_output_name()
        return env

    def list_outputs(self) -> list[DisplayOutput]:
        if not self.is_active():
            return []
        w, h = parse_resolution(str_field(self.config, "resolution", "1920x1080"))
        return [
            DisplayOutput(
                name=self.virtual_output_name(),
                width=w,
                height=h,
                scale=float(self.config.get("scale", 1.0)),
                connected=True,
                enabled=True,
            )
        ]

    def is_active(self) -> bool:
        return self._state_file().exists()

    def create_virtual(self, resolution: str, refresh_rate: int, scale: float) -> tuple[bool, str]:
        cmd = str_field(self.config, "backend_create_cmd")
        if not cmd:
            return False, "backend_create_cmd is not configured for custom backend."
        res = subprocess.run(
            ["sh", "-c", cmd],
            capture_output=True,
            text=True,
            env=self._env_for_hook(resolution, refresh_rate, scale),
            timeout=20,
        )
        if res.returncode != 0:
            return False, res.stderr.strip() or f"backend_create_cmd exited with status {res.returncode}."
        state_file = self._state_file()
        state_file.parent.mkdir(parents=True, exist_ok=True)
        state_file.write_text(self.virtual_output_name(), encoding="utf-8")
        return True, f"Created virtual display via custom backend ({self.virtual_output_name()})."

    def destroy_virtual(self) -> tuple[bool, str]:
        cmd = str_field(self.config, "backend_destroy_cmd")
        if cmd:
            res = subprocess.run(
                ["sh", "-c", cmd],
                capture_output=True,
                text=True,
                env=self._env_for_hook(
                    str_field(self.config, "resolution", "1920x1080"),
                    int(self.config.get("refresh_rate", 60)),
                    float(self.config.get("scale", 1.0)),
                ),
                timeout=20,
            )
            if res.returncode != 0:
                err = res.stderr.strip()
                return False, err or f"backend_destroy_cmd exited with status {res.returncode}."
        try:
            self._state_file().unlink(missing_ok=True)
        except OSError:
            pass
        return True, "Custom virtual display stopped."

    def arrange(self, disabled_names: list[str] | None = None) -> bool:
        del disabled_names
        return True
