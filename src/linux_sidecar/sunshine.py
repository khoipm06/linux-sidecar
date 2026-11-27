"""Sunshine streaming server detection and lifecycle management."""

from __future__ import annotations

import shutil
import subprocess
import time
from typing import Any

from linux_sidecar.config import str_field

SUNSHINE_CANDIDATE_UNITS = (
    "sunshine.service",
    "app-dev.lizardbyte.app.Sunshine.service",
    "dev.lizardbyte.app.Sunshine.service",
)


def detect_sunshine_service(cfg: dict[str, Any]) -> str | None:
    configured = str_field(cfg, "sunshine_service", "auto")
    if configured.lower() == "none":
        return None
    if configured and configured.lower() != "auto":
        return configured

    for candidate in SUNSHINE_CANDIDATE_UNITS:
        try:
            res = subprocess.run(
                ["systemctl", "--user", "cat", candidate],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
            )
            if res.returncode == 0:
                return candidate
        except (OSError, subprocess.TimeoutExpired):
            continue
    return None


def _is_sunshine_process_running() -> bool:
    if not shutil.which("pgrep"):
        return False
    try:
        proc = subprocess.run(
            ["pgrep", "-x", "sunshine"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
        )
        return proc.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def is_sunshine_running(cfg: dict[str, Any]) -> bool:
    unit = detect_sunshine_service(cfg)
    if unit:
        try:
            res = subprocess.run(["systemctl", "--user", "is-active", "--quiet", unit], timeout=5)
            if res.returncode == 0:
                return True
        except (OSError, subprocess.TimeoutExpired):
            pass
    return _is_sunshine_process_running()


def ensure_sunshine_running(cfg: dict[str, Any]) -> tuple[bool, str]:
    configured = str_field(cfg, "sunshine_service", "auto")
    if configured.lower() == "none":
        return True, "Sunshine management skipped (sunshine_service=none)."

    unit = detect_sunshine_service(cfg)
    if unit:
        try:
            active = subprocess.run(
                ["systemctl", "--user", "is-active", "--quiet", unit],
                timeout=5,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return False, f"Failed to query Sunshine service '{unit}': {exc}"

        if active.returncode == 0:
            return True, f"Sunshine service '{unit}' is active."

        try:
            start = subprocess.run(
                ["systemctl", "--user", "start", unit],
                capture_output=True,
                text=True,
                timeout=15,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return False, f"Failed to start Sunshine service '{unit}': {exc}"

        if start.returncode != 0:
            return False, start.stderr.strip() or f"Failed to start {unit}."
        time.sleep(1)
        return True, f"Started Sunshine service '{unit}'."

    if shutil.which("pgrep"):
        try:
            proc = subprocess.run(
                ["pgrep", "-x", "sunshine"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
            )
            if proc.returncode == 0:
                return True, "Sunshine process is running."
        except (OSError, subprocess.TimeoutExpired):
            pass

    return (
        False,
        "No Sunshine systemd user service found and no running 'sunshine' process detected. "
        "Start Sunshine manually or set sunshine_service='none'.",
    )


def restart_sunshine_service(cfg: dict[str, Any]) -> tuple[bool, str]:
    unit = detect_sunshine_service(cfg)
    if not unit:
        return False, "Sunshine is not managed by a systemd user unit; restart it manually."
    try:
        active = subprocess.run(["systemctl", "--user", "is-active", "--quiet", unit], timeout=5)
        if active.returncode != 0:
            if _is_sunshine_process_running():
                return (
                    False,
                    f"Sunshine is running outside systemd unit '{unit}'; restart it manually.",
                )
            return True, f"Sunshine service '{unit}' is stopped; new settings will apply on next start."
        res = subprocess.run(
            ["systemctl", "--user", "restart", unit],
            capture_output=True,
            text=True,
            timeout=20,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, f"Failed to restart Sunshine service '{unit}': {exc}"
    if res.returncode != 0:
        return False, res.stderr.strip() or f"Failed to restart {unit}."
    return True, f"Restarted Sunshine service '{unit}'."
