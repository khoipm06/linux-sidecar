"""Display backend implementations for supported Linux compositors."""

from linux_sidecar.backends.base import DisplayBackend
from linux_sidecar.backends.registry import BACKEND_CLASSES, create_backend, detect_backend_name

__all__ = ["BACKEND_CLASSES", "DisplayBackend", "create_backend", "detect_backend_name"]
