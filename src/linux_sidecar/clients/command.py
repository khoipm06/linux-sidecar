"""Custom shell-command client adapter (non-systemd, ADB, Wake-on-LAN, etc.)."""

from __future__ import annotations

import subprocess
from typing import Any

from linux_sidecar.clients.base import ClientAdapter
from linux_sidecar.config import str_field


class CommandClientAdapter(ClientAdapter):
    mode = "command"

    def start(self) -> tuple[bool, str]:
        cmd = str_field(self.config, "client_start_cmd")
        if not cmd:
            return False, "client_start_cmd is required when client_mode is 'command'."
        try:
            res = subprocess.run(["sh", "-c", cmd], capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return False, f"Failed to execute client_start_cmd: {exc}"
        if res.returncode != 0:
            return False, res.stderr.strip() or f"client_start_cmd exited with status {res.returncode}."
        return True, "Custom client start command succeeded."

    def stop(self) -> tuple[bool, str]:
        cmd = str_field(self.config, "client_stop_cmd")
        if not cmd:
            return True, "No client_stop_cmd configured."
        try:
            res = subprocess.run(["sh", "-c", cmd], capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return False, f"Failed to execute client_stop_cmd: {exc}"
        if res.returncode != 0:
            return False, res.stderr.strip() or f"client_stop_cmd exited with status {res.returncode}."
        return True, "Custom client stop command succeeded."

    def status(self) -> dict[str, Any]:
        cmd = str_field(self.config, "client_status_cmd")
        name = str_field(self.config, "client_name", "Custom Client") or "Custom Client"
        if not cmd:
            return {
                "mode": self.mode,
                "client_name": name,
                "client_host": "",
                "client_service": "custom",
                "online": True,
                "service_state": "configured",
                "display_state": "Custom command mode",
            }
        try:
            res = subprocess.run(["sh", "-c", cmd], capture_output=True, text=True, timeout=15)
            online = res.returncode == 0
            detail = res.stdout.strip() or ("active" if online else "inactive")
        except (OSError, subprocess.TimeoutExpired) as exc:
            online = False
            detail = str(exc)
        return {
            "mode": self.mode,
            "client_name": name,
            "client_host": "",
            "client_service": "custom",
            "online": online,
            "service_state": "active" if online else "inactive",
            "display_state": detail,
        }
