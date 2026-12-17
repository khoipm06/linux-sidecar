"""KDE Plasma Wayland backend using krfb-virtualmonitor and kscreen-doctor."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import time
from dataclasses import replace

from linux_sidecar.backends.base import DisplayBackend
from linux_sidecar.config import str_field
from linux_sidecar.layout import DisplayOutput, compute_layout, config_virtual_offset

ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


class KdeWaylandBackend(DisplayBackend):
    name = "kde-wayland"

    def sunshine_capture_hint(self) -> str:
        return "kwin"

    def missing_requirements(self) -> list[str]:
        missing: list[str] = []
        for tool in ("kscreen-doctor", "krfb-virtualmonitor"):
            if not shutil.which(tool):
                missing.append(tool)
        return missing

    def virtual_output_name(self) -> str:
        explicit = str_field(self.config, "virtual_output_name")
        if explicit:
            return explicit
        monitor_id = str_field(self.config, "virtual_monitor_id", "1") or "1"
        return f"Virtual-{monitor_id}"

    @property
    def virtual_unit_name(self) -> str:
        return str_field(self.config, "virtual_unit_name", "krfb-virtualmonitor.service") or (
            "krfb-virtualmonitor.service"
        )

    def _run_kscreen_json(self) -> list[dict]:
        res = subprocess.run(["kscreen-doctor", "-j"], capture_output=True, text=True, timeout=5)
        if res.returncode != 0:
            return []
        data = json.loads(res.stdout)
        outputs = data.get("outputs", [])
        return outputs if isinstance(outputs, list) else []

    def list_outputs(self) -> list[DisplayOutput]:
        result: list[DisplayOutput] = []
        try:
            raw_outputs = self._run_kscreen_json()
        except Exception:
            return result
        for o in raw_outputs:
            name = o.get("name")
            if not name:
                continue
            pos = o.get("pos") or {}
            size = o.get("size") or {}
            result.append(
                DisplayOutput(
                    name=str(name),
                    x=int(pos.get("x", 0)),
                    y=int(pos.get("y", 0)),
                    width=int(size.get("width", 0)),
                    height=int(size.get("height", 0)),
                    scale=float(o.get("scale", 1.0) or 1.0),
                    rotation=int(o.get("rotation", 1) or 1),
                    connected=bool(o.get("connected")),
                    enabled=o.get("enabled") is not False,
                    priority=int(o.get("priority", 1) or 1),
                )
            )
        return result

    def is_virtual_present(self) -> bool:
        target = self.virtual_output_name()
        if any(o.name == target for o in self.list_outputs()):
            return True
        try:
            res = subprocess.run(["kscreen-doctor", "-o"], capture_output=True, text=True, timeout=5)
            if res.returncode != 0:
                return False
            plain = ANSI_ESCAPE_RE.sub("", res.stdout)
            return re.search(rf"(?<!\S){re.escape(target)}(?!\S)", plain) is not None
        except Exception:
            return False

    def is_active(self) -> bool:
        try:
            res = subprocess.run(
                ["systemctl", "--user", "is-active", "--quiet", self.virtual_unit_name],
                timeout=5,
            )
            if res.returncode == 0:
                return True
        except (OSError, subprocess.TimeoutExpired):
            pass
        return self.is_virtual_present()

    def create_virtual(self, resolution: str, refresh_rate: int, scale: float) -> tuple[bool, str]:
        del refresh_rate
        krfb_bin = shutil.which("krfb-virtualmonitor")
        if not krfb_bin:
            return False, "krfb-virtualmonitor not found in PATH."

        try:
            unit_active = subprocess.run(
                ["systemctl", "--user", "is-active", "--quiet", self.virtual_unit_name],
                timeout=5,
            ).returncode
        except (OSError, subprocess.TimeoutExpired):
            unit_active = 1

        if unit_active == 0 or self.is_virtual_present():
            return True, f"Virtual output '{self.virtual_output_name()}' already exists."

        try:
            subprocess.run(
                ["systemctl", "--user", "reset-failed", self.virtual_unit_name],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
            )
        except (OSError, subprocess.TimeoutExpired):
            pass

        monitor_id = str_field(self.config, "virtual_monitor_id", "1") or "1"
        unit_base = (
            self.virtual_unit_name[:-8]
            if self.virtual_unit_name.endswith(".service")
            else self.virtual_unit_name
        )
        run_cmd = [
            "systemd-run",
            "--user",
            f"--unit={unit_base}",
            krfb_bin,
            "--name",
            monitor_id,
            "--resolution",
            resolution,
        ]
        if abs(scale - 1.0) > 1e-6:
            run_cmd.extend(["--scale", str(scale)])

        try:
            res_run = subprocess.run(run_cmd, capture_output=True, text=True, timeout=10)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return False, f"Failed to execute systemd-run: {exc}"

        if res_run.returncode != 0:
            return False, res_run.stderr.strip() or "Failed to start krfb-virtualmonitor via systemd-run."

        for _ in range(30):
            if self.is_virtual_present():
                return True, f"Created virtual output '{self.virtual_output_name()}'."
            time.sleep(0.1)

        self.destroy_virtual()
        return False, f"Virtual output '{self.virtual_output_name()}' did not appear in kscreen-doctor."

    def destroy_virtual(self) -> tuple[bool, str]:
        try:
            subprocess.run(
                ["systemctl", "--user", "stop", self.virtual_unit_name],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=10,
            )
        except (OSError, subprocess.TimeoutExpired):
            pass

        for _ in range(15):
            if not self.is_virtual_present():
                return True, f"Removed virtual output '{self.virtual_output_name()}'."
            time.sleep(0.1)
        return (
            False,
            f"Virtual output '{self.virtual_output_name()}' is still present after stopping "
            f"{self.virtual_unit_name}.",
        )

    def arrange(self, disabled_names: list[str] | None = None) -> bool:
        try:
            outputs = self.list_outputs()
            virtual_name = self.virtual_output_name()
            disabled_req = set(disabled_names or [])
            has_virtual = any(o.name == virtual_name for o in outputs)
            physical_connected = [o for o in outputs if o.name != virtual_name and o.connected]
            re_enable_names: list[str] = []
            # Recover physical displays if the virtual screen exited while all physical outputs were off.
            if (
                not has_virtual
                and physical_connected
                and not disabled_req
                and all(not o.enabled for o in physical_connected)
            ):
                re_enable_names = [o.name for o in physical_connected]
                outputs = [
                    replace(o, enabled=True) if o.name in re_enable_names else o for o in outputs
                ]

            plan = compute_layout(
                outputs=outputs,
                virtual_name=virtual_name,
                position=str_field(self.config, "position", "right"),
                disabled_names=disabled_names,
                fallback_resolution=str_field(self.config, "resolution", "1920x1080"),
                virtual_offset=config_virtual_offset(self.config),
            )
            args: list[str] = []
            for name in re_enable_names:
                args.append(f"output.{name}.enable")
            for name in plan.disable_outputs:
                args.append(f"output.{name}.disable")
            for name, priority in plan.physical_priorities.items():
                args.append(f"output.{name}.mirror.none")
                args.append(f"output.{name}.priority.{priority}")
            for name, (px, py) in plan.physical_positions.items():
                args.append(f"output.{name}.position.{px},{py}")
            if plan.virtual_position is not None:
                vx, vy = plan.virtual_position
                args.append(f"output.{virtual_name}.mirror.none")
                args.append(f"output.{virtual_name}.position.{vx},{vy}")
                args.append(f"output.{virtual_name}.priority.{plan.virtual_priority}")
            if not args:
                return True
            res = subprocess.run(
                ["kscreen-doctor", *args],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
            )
            return res.returncode == 0
        except Exception:
            return False
