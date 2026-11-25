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
