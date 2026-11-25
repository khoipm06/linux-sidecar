"""Manual Moonlight client mode (tablets, phones, handhelds, desktop OSes)."""

from __future__ import annotations

from typing import Any

from linux_sidecar.clients.base import ClientAdapter
from linux_sidecar.config import str_field


class ManualClientAdapter(ClientAdapter):
    mode = "manual"

    def start(self) -> tuple[bool, str]:
        return True, "Host display ready. Connect from any Moonlight client device."

    def stop(self) -> tuple[bool, str]:
        return True, "Host virtual display stopped."

    def status(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "client_name": str_field(self.config, "client_name", "Moonlight Client") or "Moonlight Client",
            "client_host": "",
            "client_service": "",
            "online": True,
            "service_state": "manual",
            "display_state": "Connect via Moonlight on any device",
        }
