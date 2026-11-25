"""Display backend abstraction for Linux desktop environments and compositors."""

from __future__ import annotations

import abc
from typing import Any

from linux_sidecar.layout import DisplayOutput


class DisplayBackend(abc.ABC):
    name: str = "base"

    def __init__(self, config: dict[str, Any]):
        self.config = config

    @abc.abstractmethod
    def sunshine_capture_hint(self) -> str:
        """Recommended Sunshine capture setting for this display server."""

    @abc.abstractmethod
    def missing_requirements(self) -> list[str]:
        """Return CLI tools required by this backend that are missing from PATH."""

    def is_available(self) -> bool:
        return not self.missing_requirements()

    @abc.abstractmethod
    def virtual_output_name(self) -> str:
        """Expected connector/output name for the virtual monitor."""

    @abc.abstractmethod
    def list_outputs(self) -> list[DisplayOutput]:
        """Return current physical and virtual display outputs."""

    def is_virtual_present(self) -> bool:
        target = self.virtual_output_name()
        return any(o.name == target and o.enabled for o in self.list_outputs())

    def is_active(self) -> bool:
        return self.is_virtual_present()

    @abc.abstractmethod
    def create_virtual(self, resolution: str, refresh_rate: int, scale: float) -> tuple[bool, str]:
        """Create the virtual monitor if not already active."""

    @abc.abstractmethod
    def destroy_virtual(self) -> tuple[bool, str]:
        """Remove or disable the virtual monitor."""

    @abc.abstractmethod
    def arrange(self, disabled_names: list[str] | None = None) -> bool:
        """Position virtual and physical outputs according to layout config."""
