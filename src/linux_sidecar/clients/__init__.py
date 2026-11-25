"""Client adapters for manual, SSH-systemd, and command-based targets."""

from linux_sidecar.clients.base import ClientAdapter
from linux_sidecar.clients.registry import CLIENT_CLASSES, create_client_adapter

__all__ = ["CLIENT_CLASSES", "ClientAdapter", "create_client_adapter"]
