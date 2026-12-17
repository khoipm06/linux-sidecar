"""Configuration loading, normalization, and validation."""

from __future__ import annotations

import getpass
import json
import math
import os
import pathlib
import re
import socket
import tempfile
from typing import Any

RESOLUTION_RE = re.compile(r"^\d{3,5}x\d{3,5}$")
VALID_BACKENDS = ("auto", "kde-wayland", "hyprland", "sway", "x11", "custom")
VALID_CLIENT_MODES = ("manual", "ssh-systemd", "command")
VALID_POSITIONS = ("right", "left", "above", "below")

DEFAULT_CONFIG: dict[str, Any] = {
    "host_name": "",
    "display_backend": "auto",
    "resolution": "1920x1080",
    "refresh_rate": 60,
    "scale": 1.0,
    "position": "right",
    "virtual_x": None,
    "virtual_y": None,
    "virtual_monitor_id": "1",
    "virtual_output_name": "",
    "virtual_unit_name": "krfb-virtualmonitor.service",
    "x11_output_name": "",
    "backend_create_cmd": "",
    "backend_destroy_cmd": "",
    "sunshine_service": "auto",
    "client_mode": "manual",
    "client_name": "Remote Display",
    "client_host": "",
    "client_user": "",
    "client_port": 22,
    "ssh_identity_file": "",
    "ssh_timeout_sec": 3,
    "use_sudo": True,
    "client_service": "moonlight.service",
    "client_backlight": "auto",
    "client_start_cmd": "",
    "client_stop_cmd": "",
    "client_status_cmd": "",
    "disable_client_input": False,
    "disable_client_panel_on_stop": True,
    "poll_interval_sec": 30,
}


def default_config_path() -> pathlib.Path:
    env_path = os.environ.get("LINUX_SIDECAR_CONFIG")
    if env_path:
        return pathlib.Path(env_path).expanduser()
    xdg_config = os.environ.get("XDG_CONFIG_HOME")
    base = pathlib.Path(xdg_config).expanduser() if xdg_config else pathlib.Path.home() / ".config"
    return base / "linux-sidecar" / "config.json"


def str_field(cfg: dict[str, Any], key: str, default: str = "") -> str:
    val = cfg.get(key)
    if val is None:
        return default
    return str(val).strip()


def has_unsafe_token(value: str, disallow_chars: str = "") -> bool:
    if value.startswith("-"):
        return True
    for ch in value:
        if ch.isspace() or ord(ch) < 32 or ord(ch) == 127 or ch in disallow_chars:
            return True
    return False


def has_control_chars(value: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in value)


def parse_resolution(resolution: str) -> tuple[int, int]:
    width_s, height_s = resolution.split("x", 1)
    return int(width_s), int(height_s)


def normalize_config(raw: dict[str, Any]) -> dict[str, Any]:
    cfg = DEFAULT_CONFIG.copy()
    for key, value in raw.items():
        if key in cfg and value is not None:
            cfg[key] = value
    return cfg


def _validate_int_field(
    cfg: dict[str, Any],
    key: str,
    minimum: int,
    maximum: int | None = None,
) -> str | None:
    raw = cfg.get(key, DEFAULT_CONFIG[key])
    try:
        if isinstance(raw, (bool, float)):
            raise ValueError("non-int")
        val = int(raw)
        if val < minimum or (maximum is not None and val > maximum):
            bounds = f"between {minimum} and {maximum}" if maximum is not None else f"at least {minimum}"
            return f"Invalid {key} '{val}'. Must be {bounds}."
    except (TypeError, ValueError):
        return f"Invalid {key} '{raw}'. Must be an integer."
    return None


def validate_config(cfg: dict[str, Any], require_client: bool = False) -> list[str]:
    errors: list[str] = []

    backend = str_field(cfg, "display_backend", "auto")
    if backend not in VALID_BACKENDS:
        errors.append(
            f"Invalid display_backend '{backend}'. Expected one of: {', '.join(VALID_BACKENDS)}."
        )

    client_mode = str_field(cfg, "client_mode", "manual")
    if client_mode not in VALID_CLIENT_MODES:
        errors.append(
            f"Invalid client_mode '{client_mode}'. Expected one of: {', '.join(VALID_CLIENT_MODES)}."
        )

    client_host = str_field(cfg, "client_host")
    if require_client and client_mode == "ssh-systemd" and not client_host:
        errors.append("client_host is required when client_mode is 'ssh-systemd'.")
    elif client_host and has_unsafe_token(client_host, disallow_chars="@"):
        errors.append(
            f"Invalid client_host '{client_host}'. Must not start with '-' or contain whitespace or '@'."
        )

    client_user = str_field(cfg, "client_user")
    if client_user and has_unsafe_token(client_user, disallow_chars="@"):
        errors.append(
            f"Invalid client_user '{client_user}'. Must not start with '-' or contain whitespace or '@'."
        )

    ssh_identity = str_field(cfg, "ssh_identity_file")
    if ssh_identity and has_control_chars(ssh_identity):
        errors.append("Invalid ssh_identity_file. Must not contain control characters.")

    client_service = str_field(cfg, "client_service", "moonlight.service")
    if not client_service or has_unsafe_token(client_service, disallow_chars="/"):
        errors.append(f"Invalid client_service '{client_service}'.")

    client_backlight = str_field(cfg, "client_backlight", "auto")
    if not client_backlight or client_backlight in (".", "..") or has_unsafe_token(
        client_backlight, disallow_chars="/"
    ):
        errors.append(f"Invalid client_backlight '{client_backlight}'.")

    sunshine_service = str_field(cfg, "sunshine_service", "auto")
    if not sunshine_service or has_unsafe_token(sunshine_service, disallow_chars="/"):
        errors.append(f"Invalid sunshine_service '{sunshine_service}'.")

    virtual_monitor_id = str_field(cfg, "virtual_monitor_id", "1")
    if not virtual_monitor_id or has_unsafe_token(virtual_monitor_id):
        errors.append(f"Invalid virtual_monitor_id '{virtual_monitor_id}'.")

    virtual_output_name = str_field(cfg, "virtual_output_name")
    if virtual_output_name and has_unsafe_token(virtual_output_name):
        errors.append(f"Invalid virtual_output_name '{virtual_output_name}'.")

    virtual_unit_name = str_field(cfg, "virtual_unit_name", "krfb-virtualmonitor.service")
    if not virtual_unit_name or has_unsafe_token(virtual_unit_name, disallow_chars="/"):
        errors.append(f"Invalid virtual_unit_name '{virtual_unit_name}'.")

    x11_output_name = str_field(cfg, "x11_output_name")
    if x11_output_name and has_unsafe_token(x11_output_name):
        errors.append(f"Invalid x11_output_name '{x11_output_name}'.")

    if backend == "custom" and not str_field(cfg, "backend_create_cmd"):
        errors.append("backend_create_cmd is required when display_backend is 'custom'.")

    if require_client and client_mode == "command" and not str_field(cfg, "client_start_cmd"):
        errors.append("client_start_cmd is required when client_mode is 'command'.")

    if not isinstance(cfg.get("use_sudo", True), bool):
        errors.append("use_sudo must be a boolean (true or false).")

    if not isinstance(cfg.get("disable_client_input", False), bool):
        errors.append("disable_client_input must be a boolean (true or false).")

    if not isinstance(cfg.get("disable_client_panel_on_stop", True), bool):
        errors.append("disable_client_panel_on_stop must be a boolean (true or false).")

    for coord_key in ("virtual_x", "virtual_y"):
        raw_coord = cfg.get(coord_key)
        if raw_coord is not None:
            err = _validate_int_field(cfg, coord_key, -16384, 16384)
            if err:
                errors.append(err)

    res = str_field(cfg, "resolution")
    if not RESOLUTION_RE.match(res):
        errors.append(f"Invalid resolution '{res}'. Expected WIDTHxHEIGHT (e.g. 1920x1080).")
    else:
        width, height = parse_resolution(res)
        if width <= 0 or height <= 0:
            errors.append(f"Invalid resolution '{res}'. Width and height must be positive.")

    pos = str_field(cfg, "position")
    if pos not in VALID_POSITIONS:
        errors.append(f"Invalid position '{pos}'. Expected one of: {', '.join(VALID_POSITIONS)}.")

    raw_scale = cfg.get("scale", 1.0)
    try:
        if isinstance(raw_scale, bool):
            raise ValueError("bool")
        scale = float(raw_scale)
        if not math.isfinite(scale) or scale <= 0:
            errors.append(f"Invalid scale '{raw_scale}'. Must be a finite number greater than 0.")
    except (TypeError, ValueError):
        errors.append(f"Invalid scale '{raw_scale}'. Must be a number.")

    for key, low, high in (
        ("refresh_rate", 1, 480),
        ("client_port", 1, 65535),
        ("ssh_timeout_sec", 1, None),
        ("poll_interval_sec", 0, None),
    ):
        err = _validate_int_field(cfg, key, low, high)
        if err:
            errors.append(err)

    return errors


def load_config(config_path: pathlib.Path) -> dict[str, Any]:
    if not config_path.exists():
        return DEFAULT_CONFIG.copy()
    try:
        with open(config_path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        if not isinstance(data, dict):
            return DEFAULT_CONFIG.copy()
        return normalize_config(data)
    except (OSError, json.JSONDecodeError):
        return DEFAULT_CONFIG.copy()


def save_config(config_path: pathlib.Path, cfg: dict[str, Any]) -> None:
    config_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{config_path.name}.",
        suffix=".tmp",
        dir=str(config_path.parent),
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(normalize_config(cfg), handle, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, config_path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def effective_host_name(cfg: dict[str, Any]) -> str:
    return str_field(cfg, "host_name") or socket.gethostname()


def effective_client_user(cfg: dict[str, Any]) -> str:
    return str_field(cfg, "client_user") or getpass.getuser()
