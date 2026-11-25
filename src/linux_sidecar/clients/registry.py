"""Client adapter registry."""

from __future__ import annotations

from typing import Any

from linux_sidecar.clients.base import ClientAdapter
from linux_sidecar.clients.command import CommandClientAdapter
from linux_sidecar.clients.manual import ManualClientAdapter
from linux_sidecar.clients.ssh_systemd import SshSystemdClientAdapter
from linux_sidecar.config import str_field

CLIENT_CLASSES: dict[str, type[ClientAdapter]] = {
    "manual": ManualClientAdapter,
    "ssh-systemd": SshSystemdClientAdapter,
    "command": CommandClientAdapter,
}


def create_client_adapter(config: dict[str, Any]) -> ClientAdapter:
    mode = str_field(config, "client_mode", "manual")
    cls = CLIENT_CLASSES.get(mode, ManualClientAdapter)
    return cls(config)
