"""LAN client/host discovery and Sunshine configuration helpers."""

from __future__ import annotations

import concurrent.futures
import json
import os
import pathlib
import re
import shlex
import shutil
import socket
import stat
import subprocess
import tempfile
from dataclasses import asdict, dataclass
from typing import Any

IPV4_RE = re.compile(r"^(\d{1,3}(?:\.\d{1,3}){3})\b")


@dataclass(frozen=True)
class DiscoveredClient:
    ip: str
    hostname: str
    ssh_user: str
    has_moonlight: bool
    has_client_conf: bool
    has_moonlight_unit: bool
    sudo_ok: bool

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def local_ipv4_addresses() -> list[str]:
    ips: list[str] = []
    if shutil.which("ip"):
        try:
            res = subprocess.run(
                ["ip", "-4", "-o", "addr", "show", "scope", "global"],
                capture_output=True,
                text=True,
                timeout=3,
            )
            if res.returncode == 0:
                for line in res.stdout.splitlines():
                    match = re.search(r"\binet\s+(\d+\.\d+\.\d+\.\d+)/", line)
                    if match and match.group(1) not in ips:
                        ips.append(match.group(1))
        except (OSError, subprocess.TimeoutExpired):
            pass
    return ips


def preferred_client_address(client: DiscoveredClient, port: int = 22) -> str:
    """Prefer a stable .local mDNS hostname over a volatile IP when locally resolvable."""
    host = client.hostname.strip().rstrip(".")
    if host:
        mdns_name = host if host.endswith(".local") else f"{host}.local"
        try:
            infos = socket.getaddrinfo(mdns_name, port, type=socket.SOCK_STREAM)
            resolved_ips = {info[4][0].split("%", 1)[0] for info in infos if info[4]}
            if resolved_ips and (not client.ip or client.ip in resolved_ips):
                return mdns_name
        except OSError:
            pass
    return client.ip


def host_target_matches_local(target: str) -> bool:
    clean = target.strip().rstrip(".")
    if not clean:
        return False
    if clean.lower() == "auto":
        return True
    local_name = socket.gethostname().strip()
    local_names = {
        local_name.lower(),
        f"{local_name.lower()}.local",
        "localhost",
        "127.0.0.1",
        *(ip.lower() for ip in local_ipv4_addresses()),
    }
    return clean.lower() in local_names


def _avahi_browse_hosts(service_type: str) -> list[dict[str, str]]:
    if not shutil.which("avahi-browse"):
        return []
    try:
        res = subprocess.run(
            ["avahi-browse", "-r", "-t", "-p", service_type],
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    if res.returncode != 0:
        return []

    results: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for line in res.stdout.splitlines():
        if not line.startswith("="):
            continue
        parts = line.split(";")
        if len(parts) < 9:
            continue
        name, host, addr, port = parts[3], parts[6], parts[7], parts[8]
        if ":" in addr:
            continue
        key = (addr, port)
        if key in seen:
            continue
        seen.add(key)
        results.append({"name": name, "hostname": host, "address": addr, "port": port})
    return results


def discover_sunshine_hosts() -> list[dict[str, str]]:
    return _avahi_browse_hosts("_nvstream._tcp")


def _neighbor_ips() -> list[str]:
    ips: list[str] = []
    if not shutil.which("ip"):
        return ips
    try:
        res = subprocess.run(
            ["ip", "-4", "neigh", "show"],
            capture_output=True,
            text=True,
            timeout=3,
        )
        if res.returncode != 0:
            return ips
        for line in res.stdout.splitlines():
            upper = line.upper()
            if "FAILED" in upper or "INCOMPLETE" in upper:
                continue
            match = IPV4_RE.match(line.strip())
            if match:
                ip = match.group(1)
                if ip not in ips and not ip.startswith("127."):
                    ips.append(ip)
    except (OSError, subprocess.TimeoutExpired):
        pass
    return ips


def _probe_ssh_candidate(ip: str, user: str, port: int, timeout: int) -> DiscoveredClient | None:
    probe = (
        'h=$(hostname 2>/dev/null || uname -n); '
        'u=$(id -un 2>/dev/null || echo ""); '
        'ml=0; (command -v moonlight >/dev/null 2>&1 || command -v moonlight-qt >/dev/null 2>&1) && ml=1; '
        'cf=0; [ -f /etc/linux-sidecar-client.conf ] && cf=1; '
        'un=0; systemctl list-unit-files moonlight.service 2>/dev/null | grep -q moonlight.service && un=1; '
        'su=0; sudo -n true 2>/dev/null && su=1; '
        'printf "%s\\n%s\\n%s\\n%s\\n%s\\n%s\\n" "$h" "$u" "$ml" "$cf" "$un" "$su"'
    )
    target = f"{user}@{ip}" if user else ip
    cmd = [
        "ssh",
        "-o", f"ConnectTimeout={timeout}",
        "-o", "BatchMode=yes",
        "-o", "StrictHostKeyChecking=accept-new",
        "-p", str(port),
        "--",
        target,
        f"sh -c {shlex.quote(probe)}",
    ]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout + 2)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if res.returncode != 0:
        return None
    lines = res.stdout.strip().splitlines()
    if len(lines) < 6:
        return None
    return DiscoveredClient(
        ip=ip,
        hostname=lines[0].strip(),
        ssh_user=lines[1].strip(),
        has_moonlight=lines[2].strip() == "1",
        has_client_conf=lines[3].strip() == "1",
        has_moonlight_unit=lines[4].strip() == "1",
        sudo_ok=lines[5].strip() == "1",
    )


def discover_lan_clients(
    ssh_user: str = "",
    port: int = 22,
    timeout: int = 1,
    extra_ips: list[str] | None = None,
) -> list[DiscoveredClient]:
    candidates: list[str] = []
    for entry in _avahi_browse_hosts("_ssh._tcp"):
        addr = entry.get("address", "")
        if addr and addr not in candidates:
            candidates.append(addr)
    for ip in _neighbor_ips():
        if ip not in candidates:
            candidates.append(ip)
    for ip in extra_ips or []:
        if ip and ip not in candidates:
            candidates.append(ip)

    local_ips = set(local_ipv4_addresses())
    candidates = [ip for ip in candidates if ip not in local_ips]
    if not candidates or not shutil.which("ssh"):
        return []

    found: list[DiscoveredClient] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(8, len(candidates))) as pool:
        futures = {
            pool.submit(_probe_ssh_candidate, ip, ssh_user, port, timeout): ip
            for ip in candidates
        }
        for fut in concurrent.futures.as_completed(futures):
            item = fut.result()
            if item is not None:
                found.append(item)

    found.sort(key=lambda c: (not c.has_moonlight_unit, not c.has_moonlight, c.ip))
    return found


def find_sunshine_config_dir() -> pathlib.Path:
    xdg = os.environ.get("XDG_CONFIG_HOME")
    native = (pathlib.Path(xdg).expanduser() if xdg else pathlib.Path.home() / ".config") / "sunshine"
    flatpak = pathlib.Path.home() / ".var" / "app" / "dev.lizardbyte.app.Sunshine" / "config" / "sunshine"
    if (native / "sunshine.conf").exists() or (native / "sunshine_state.json").exists():
        return native
    if (flatpak / "sunshine.conf").exists() or (flatpak / "sunshine_state.json").exists():
        return flatpak
    return native


def read_sunshine_conf(conf_path: pathlib.Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not conf_path.exists():
        return values
    try:
        for raw_line in conf_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            values[key.strip()] = val.strip()
    except OSError:
        pass
    return values


def _is_sidecar_prep_entry(entry: dict[str, Any], start_cmd: str) -> bool:
    do_val = str(entry.get("do", "")).strip()
    if not do_val:
        return False
    if do_val == start_cmd.strip():
        return True
    if "start-virtual.sh" in do_val:
        return True
    if "linux-sidecar" in do_val and "hook start" in do_val:
        return True
    return False


def _update_sunshine_conf_keys(conf_path: pathlib.Path, desired: dict[str, str]) -> None:
    conf_path.parent.mkdir(parents=True, exist_ok=True)
    existing_mode: int | None = None
    if conf_path.exists():
        existing_mode = stat.S_IMODE(conf_path.stat().st_mode)
        existing_lines = conf_path.read_text(encoding="utf-8").splitlines()
    else:
        existing_lines = []

    seen: set[str] = set()
    new_lines: list[str] = []
    for line in existing_lines:
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            key = stripped.split("=", 1)[0].strip()
            if key in desired:
                if key not in seen:
                    new_lines.append(f"{key} = {desired[key]}")
                    seen.add(key)
                continue
        new_lines.append(line)

    for key, val in desired.items():
        if key not in seen:
            new_lines.append(f"{key} = {val}")

    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{conf_path.name}.",
        suffix=".tmp",
        dir=str(conf_path.parent),
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write("\n".join(new_lines) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp_name, existing_mode if existing_mode is not None else 0o644)
        os.replace(tmp_name, conf_path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def configure_sunshine_conf(
    conf_path: pathlib.Path,
    capture_hint: str,
    start_cmd: str,
    stop_cmd: str,
    output_name: str | None = None,
    disable_input: bool | None = None,
) -> None:
    existing_map = read_sunshine_conf(conf_path)

    prep_entries: list[dict[str, str]] = []
    raw_prep = existing_map.get("global_prep_cmd")
    if raw_prep:
        try:
            parsed = json.loads(raw_prep)
            if isinstance(parsed, list):
                prep_entries = [
                    e for e in parsed
                    if isinstance(e, dict) and not _is_sidecar_prep_entry(e, start_cmd)
                ]
        except json.JSONDecodeError:
            prep_entries = []
    prep_entries.append({"do": start_cmd, "undo": stop_cmd})

    desired: dict[str, str] = {
        "capture": capture_hint,
        "global_prep_cmd": json.dumps(prep_entries),
    }
    if output_name:
        desired["output_name"] = output_name
    if disable_input is not None:
        state = "disabled" if disable_input else "enabled"
        desired["keyboard"] = state
        desired["mouse"] = state
        desired["controller"] = state

    _update_sunshine_conf_keys(conf_path, desired)


def sync_sunshine_input_conf(conf_path: pathlib.Path, disable_input: bool) -> None:
    state = "disabled" if disable_input else "enabled"
    _update_sunshine_conf_keys(
        conf_path,
        {
            "keyboard": state,
            "mouse": state,
            "controller": state,
        },
    )


def sunshine_input_state(sunshine_conf: dict[str, str]) -> str:
    kb = sunshine_conf.get("keyboard", "enabled").strip().lower()
    ms = sunshine_conf.get("mouse", "enabled").strip().lower()
    ct = sunshine_conf.get("controller", "enabled").strip().lower()
    if kb == "disabled" and ms == "disabled" and ct == "disabled":
        return "disabled (display-only)"
    if kb == "enabled" and ms == "enabled" and ct == "enabled":
        return "enabled"
    return f"keyboard={kb}, mouse={ms}, controller={ct}"


def read_sunshine_paired_devices(sunshine_dir: pathlib.Path) -> list[dict[str, str]]:
    state_path = sunshine_dir / "sunshine_state.json"
    if not state_path.exists():
        return []
    try:
        data = json.loads(state_path.read_text(encoding="utf-8"))
        root = data.get("root") or {}
        devices = root.get("named_devices") or []
        if not isinstance(devices, list):
            return []
        return [
            {"name": str(d.get("name", "")), "uuid": str(d.get("uuid", ""))}
            for d in devices
            if isinstance(d, dict)
        ]
    except (OSError, json.JSONDecodeError):
        return []
