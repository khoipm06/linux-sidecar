"""Sunshine streaming server detection and lifecycle management."""

from __future__ import annotations

import json
import shutil
import subprocess
import time
from collections.abc import Collection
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


def _coerce_pw_id(raw: Any) -> int | None:
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return raw
    if isinstance(raw, str):
        try:
            return int(raw.strip())
        except ValueError:
            return None
    return None


def detect_sunshine_captured_output(known_outputs: Collection[str] | None = None) -> str | None:
    """Return the compositor output linked into Sunshine's PipeWire video stream, if detectable."""
    if not shutil.which("pw-dump"):
        return None
    try:
        res = subprocess.run(["pw-dump"], capture_output=True, text=True, timeout=3)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if res.returncode != 0 or not res.stdout.strip():
        return None
    try:
        objects = json.loads(res.stdout)
    except ValueError:
        return None
    if not isinstance(objects, list):
        return None

    nodes_by_id: dict[int, dict[str, Any]] = {}
    sunshine_video_ids: set[int] = set()
    for obj in objects:
        if not isinstance(obj, dict):
            continue
        obj_id = _coerce_pw_id(obj.get("id"))
        if obj_id is None:
            continue
        info = obj.get("info") or {}
        if not isinstance(info, dict):
            continue
        props = info.get("props") or {}
        if not isinstance(props, dict):
            continue
        obj_type = obj.get("type")
        if obj_type != "PipeWire:Interface:Node" and (obj_type is not None or "media.class" not in props):
            continue
        nodes_by_id[obj_id] = obj
        if info.get("state") == "running" and props.get("media.class") == "Stream/Input/Video":
            identity = f"{props.get('node.name', '')} {props.get('application.name', '')}".lower()
            if "sunshine" in identity:
                sunshine_video_ids.add(obj_id)

    if not sunshine_video_ids:
        return None

    allowed = {name for name in (known_outputs or ()) if name}
    for obj in objects:
        if not isinstance(obj, dict) or obj.get("type") != "PipeWire:Interface:Link":
            continue
        info = obj.get("info") or {}
        if not isinstance(info, dict):
            continue
        if info.get("state") not in ("active", None):
            continue
        props = info.get("props") or {}
        if not isinstance(props, dict):
            continue
        in_node = _coerce_pw_id(props.get("link.input.node"))
        out_node = _coerce_pw_id(props.get("link.output.node"))
        if in_node is None or out_node is None or in_node not in sunshine_video_ids:
            continue
        src = nodes_by_id.get(out_node)
        if not src:
            continue
        src_info = src.get("info") or {}
        if src_info.get("state") != "running":
            continue
        src_props = src_info.get("props") or {}
        if src_props.get("media.class") != "Stream/Output/Video":
            continue
        media_name = str(src_props.get("media.name") or "")
        if not media_name.startswith("kwin-screencast-"):
            continue
        target = media_name[len("kwin-screencast-") :]
        if not target or (allowed and target not in allowed):
            continue
        return target
    return None
