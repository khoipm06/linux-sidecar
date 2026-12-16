"""Client adapter abstraction."""

from __future__ import annotations

import abc
from typing import Any


class ClientAdapter(abc.ABC):
    mode: str = "base"

    def __init__(self, config: dict[str, Any]):
        self.config = config

    @abc.abstractmethod
    def start(self) -> tuple[bool, str]:
        """Bring up the remote/local client display session."""

    @abc.abstractmethod
    def stop(self) -> tuple[bool, str]:
        """Tear down the client display session."""

    @abc.abstractmethod
    def status(self) -> dict[str, Any]:
        """Return structured client status information."""

    def panel_action(self, action: str) -> tuple[bool, str]:
        """Control the client's local DRM/backlight panel independently of streaming."""
        del action
        return False, f"Independent client panel control is not supported in '{self.mode}' mode."
