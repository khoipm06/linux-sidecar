"""High-level orchestration for host display backends, Sunshine, and client adapters."""

from __future__ import annotations

import contextlib
import fcntl
import os
import pathlib
import platform
import shutil
import subprocess
import sys
import threading
from typing import Any, Iterator

from linux_sidecar.backends import DisplayBackend, create_backend, detect_backend_name
from linux_sidecar.clients import create_client_adapter
from linux_sidecar.config import (
    VALID_POSITIONS,
    effective_host_name,
    load_config,
    save_config,
    str_field,
    validate_config,
)
from linux_sidecar.discover import (
    find_sunshine_config_dir,
    host_target_matches_local,
    local_ipv4_addresses,
    read_sunshine_conf,
    read_sunshine_paired_devices,
    sunshine_input_state,
    sync_sunshine_input_conf,
)
from linux_sidecar.icons import notification_icon
from linux_sidecar.layout import logical_size
from linux_sidecar.sunshine import (
    detect_sunshine_captured_output,
    detect_sunshine_service,
    ensure_sunshine_running,
    is_sunshine_running,
    restart_sunshine_service,
)


def _parse_pos_int(raw: str | None) -> int | None:
    if not raw:
        return None
    try:
        val = int(raw.strip())
        return val if val > 0 else None
    except ValueError:
        return None


class SidecarController:
    def __init__(self, config_path: pathlib.Path, config: dict[str, Any] | None = None):
        self.config_path = config_path
        self._lock = threading.RLock()
        self._lifecycle_depth = 0
        self.config = config if config is not None else load_config(config_path)

    @contextlib.contextmanager
    def _lifecycle_lock(self) -> Iterator[None]:
        with self._lock:
            self._lifecycle_depth += 1
            fd: int | None = None
            if self._lifecycle_depth == 1:
                runtime_dir = os.environ.get("XDG_RUNTIME_DIR")
                lock_dir = pathlib.Path(runtime_dir) if runtime_dir else self.config_path.parent
                try:
                    lock_dir.mkdir(parents=True, exist_ok=True)
                    fd = os.open(lock_dir / "linux-sidecar.lock", os.O_CREAT | os.O_RDWR, 0o600)
                    fcntl.flock(fd, fcntl.LOCK_EX)
                except OSError:
                    if fd is not None:
                        os.close(fd)
                        fd = None
            try:
                yield
            finally:
                if fd is not None:
                    try:
                        fcntl.flock(fd, fcntl.LOCK_UN)
                    except OSError:
                        pass
                    os.close(fd)
                self._lifecycle_depth -= 1

    def reload_config(self) -> dict[str, Any]:
        with self._lock:
            self.config = load_config(self.config_path)
            return self.config

    def get_backend(self) -> DisplayBackend | None:
        return create_backend(self.config)

    def notify(
        self,
        title: str,
        message: str,
        icon: str | None = None,
        urgency: str = "normal",
    ) -> None:
        if not shutil.which("notify-send"):
            return
        resolved_icon = icon or notification_icon(active=True)
        try:
            subprocess.run(
                ["notify-send", "-a", "Linux Sidecar", "-i", resolved_icon, "-u", urgency, title, message],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=3,
            )
        except Exception:
            pass

    def is_active(self) -> bool:
        backend = self.get_backend()
        if not backend or not backend.is_available():
            return False
        return backend.is_active()

    def _backend_error_message(self, backend: DisplayBackend | None) -> str:
        configured = str_field(self.config, "display_backend", "auto")
        if backend is None:
            return (
                f"No supported display backend detected (display_backend='{configured}', "
                f"XDG_SESSION_TYPE={os.environ.get('XDG_SESSION_TYPE', 'unset')}, "
                f"XDG_CURRENT_DESKTOP={os.environ.get('XDG_CURRENT_DESKTOP', 'unset')}). "
                "Supported backends: kde-wayland, hyprland, sway, x11, custom. Run 'linux-sidecar doctor'."
            )
        missing = backend.missing_requirements()
        return f"Backend '{backend.name}' is missing required dependencies: {', '.join(missing)}."

    def start_screen(self, verbose: bool = True) -> tuple[bool, str]:
        with self._lifecycle_lock():
            return self._start_screen_locked(verbose=verbose)

    def _start_screen_locked(self, verbose: bool = True) -> tuple[bool, str]:
        errors = validate_config(self.config, require_client=True)
        if errors:
            msg = "; ".join(errors)
            if verbose:
                print(f"Error: {msg}", file=sys.stderr)
            return False, msg

        backend = self.get_backend()
        if backend is None or not backend.is_available():
            msg = self._backend_error_message(backend)
            if verbose:
                print(f"Error: {msg}", file=sys.stderr)
            return False, msg

        if verbose:
            print("[1/3] Checking Sunshine streaming server...")
        sunshine_ok, sunshine_msg = ensure_sunshine_running(self.config)
        if not sunshine_ok:
            if verbose:
                print(f"Error: {sunshine_msg}", file=sys.stderr)
            return False, sunshine_msg

        previously_disabled = [
            o.name
            for o in backend.list_outputs()
            if o.name != backend.virtual_output_name() and not o.enabled
        ]

        was_active = backend.is_active()
        resolution = str_field(self.config, "resolution", "1920x1080")
        refresh_rate = int(self.config.get("refresh_rate", 60))
        scale = float(self.config.get("scale", 1.0))

        if not was_active:
            if verbose:
                print(
                    f"[2/3] Creating virtual monitor ({backend.virtual_output_name()} @ "
                    f"{resolution} via {backend.name})..."
                )
            created_ok, created_msg = backend.create_virtual(resolution, refresh_rate, scale)
            if not created_ok:
                if verbose:
                    print(f"Error: {created_msg}", file=sys.stderr)
                return False, created_msg
        backend.arrange(previously_disabled)

        adapter = create_client_adapter(self.config)
        virtual_name = backend.virtual_output_name()
        if was_active and adapter.mode != "manual":
            known_outputs = {o.name for o in backend.list_outputs()} | {virtual_name}
            captured = detect_sunshine_captured_output(known_outputs)
            bounced = False
            if captured and captured != virtual_name:
                if verbose:
                    print(
                        f"Sunshine is capturing '{captured}' instead of '{virtual_name}'; "
                        "reconnecting client..."
                    )
                adapter.stop()
                bounced = True
            if not bounced and adapter.mode == "ssh-systemd":
                cst = adapter.status()
                raw_svc = cst.get("raw_service_state", "")
                if raw_svc == "active" and cst.get("moonlight_error") and not cst.get("moonlight_streaming"):
                    adapter.stop()
                elif raw_svc == "active" and cst.get("panel_is_off") is True:
                    adapter.panel_action("on")

        if verbose:
            print(f"[3/3] Preparing client ({adapter.mode})...")
        client_ok, client_msg = adapter.start()
        if client_ok:
            msg = (
                f"Extended display active ({backend.virtual_output_name()} @ "
                f"{resolution}@{refresh_rate}Hz, {backend.name})."
            )
            if adapter.mode == "manual":
                msg = f"Extended display ready ({backend.virtual_output_name()} @ {resolution}). {client_msg}"
            if verbose:
                print(msg)
            return True, msg

        if not was_active:
            backend.destroy_virtual()
            backend.arrange(previously_disabled)

        if verbose:
            print(f"Error: {client_msg}", file=sys.stderr)
        return False, client_msg

    def stop_screen(self, verbose: bool = True) -> tuple[bool, str]:
        with self._lifecycle_lock():
            return self._stop_screen_locked(verbose=verbose)

    def _stop_screen_locked(self, verbose: bool = True) -> tuple[bool, str]:
        errors = validate_config(self.config, require_client=False)
        if errors:
            msg = "; ".join(errors)
            if verbose:
                print(f"Error: {msg}", file=sys.stderr)
            return False, msg

        adapter = create_client_adapter(self.config)
        remote_warning = ""
        if adapter.mode != "manual":
            if verbose:
                print(f"[1/2] Stopping client ({adapter.mode})...")
            ok, err = adapter.stop()
            if not ok:
                remote_warning = f" ({err})"

        backend = self.get_backend()
        if backend is None or not backend.is_available():
            msg = self._backend_error_message(backend)
            if verbose:
                print(f"Error: {msg}", file=sys.stderr)
            return False, msg

        if verbose:
            print(f"[2/2] Removing virtual monitor ({backend.virtual_output_name()})...")
        backend.destroy_virtual()
        backend.arrange([])

        msg = f"Extended display disconnected{remote_warning}."
        if verbose:
            print(msg)
        return True, msg

    def toggle_screen(self, verbose: bool = True) -> tuple[bool, str]:
        with self._lifecycle_lock():
            if self.is_active():
                return self._stop_screen_locked(verbose=verbose)
            return self._start_screen_locked(verbose=verbose)

    def control_client_panel(self, action: str, verbose: bool = True) -> tuple[bool, str]:
        errors = validate_config(self.config, require_client=True)
        if errors:
            msg = "; ".join(errors)
            if verbose:
                print(f"Error: {msg}", file=sys.stderr)
            return False, msg
        adapter = create_client_adapter(self.config)
        ok, msg = adapter.panel_action(action)
        if verbose:
            print(msg, file=sys.stdout if ok else sys.stderr)
        return ok, msg

    def set_layout(
        self,
        position: str,
        virtual_x: int | None = None,
        virtual_y: int | None = None,
    ) -> tuple[bool, str]:
        pos = str(position).strip().lower()
        if pos not in VALID_POSITIONS:
            return False, f"Invalid display position '{position}'."
        if (virtual_x is None) != (virtual_y is None):
            return False, "virtual_x and virtual_y must both be set or both omitted."
        with self._lifecycle_lock():
            cfg = self.reload_config().copy()
            cfg["position"] = pos
            cfg["virtual_x"] = virtual_x
            cfg["virtual_y"] = virtual_y
            errors = validate_config(cfg, require_client=False)
            if errors:
                return False, "; ".join(errors)
            try:
                save_config(self.config_path, cfg)
            except OSError as exc:
                return False, f"Failed to save configuration: {exc}"
            self.config = cfg

            backend = self.get_backend()
            if backend is not None and backend.is_available() and backend.is_active():
                previously_disabled = [
                    o.name
                    for o in backend.list_outputs()
                    if o.name != backend.virtual_output_name() and not o.enabled
                ]
                if not backend.arrange(previously_disabled):
                    return False, "Saved display layout, but failed to rearrange active displays."
                return True, "Display layout applied."
            return True, "Display layout saved."

    def hook_start(
        self,
        width: int | None = None,
        height: int | None = None,
        fps: int | None = None,
    ) -> tuple[bool, str]:
        with self._lifecycle_lock():
            errors = validate_config(self.config, require_client=False)
            if errors:
                return False, "; ".join(errors)

            backend = self.get_backend()
            if backend is None or not backend.is_available():
                return False, self._backend_error_message(backend)

            eff_w = width if width and width > 0 else _parse_pos_int(os.environ.get("SUNSHINE_CLIENT_WIDTH"))
            eff_h = (
                height if height and height > 0 else _parse_pos_int(os.environ.get("SUNSHINE_CLIENT_HEIGHT"))
            )
            eff_fps = fps if fps and fps > 0 else _parse_pos_int(os.environ.get("SUNSHINE_CLIENT_FPS"))

            resolution = str_field(self.config, "resolution", "1920x1080")
            if eff_w and eff_h and 100 <= eff_w <= 16384 and 100 <= eff_h <= 16384:
                resolution = f"{eff_w}x{eff_h}"
            refresh_rate = (
                eff_fps if eff_fps and 1 <= eff_fps <= 480 else int(self.config.get("refresh_rate", 60))
            )
            scale = float(self.config.get("scale", 1.0))

            disabled = [
                o.name
                for o in backend.list_outputs()
                if o.name != backend.virtual_output_name() and not o.enabled
            ]
            if not backend.is_active():
                ok, msg = backend.create_virtual(resolution, refresh_rate, scale)
                if not ok:
                    return False, msg
            backend.arrange(disabled)
            return True, f"Hook created virtual output {backend.virtual_output_name()} ({resolution})."

    def apply_sunshine_input_policy(self, disable_input: bool) -> tuple[bool, str]:
        cfg = self.config
        conf_path = find_sunshine_config_dir() / "sunshine.conf"
        sync_sunshine_input_conf(conf_path, disable_input)
        mode_desc = "disabled (display-only)" if disable_input else "enabled"
        backend = create_backend(cfg)
        active = bool(backend and backend.is_available() and backend.is_active())
        if active:
            return (
                True,
                f"Sunshine client input set to {mode_desc} in {conf_path}; "
                "restart Sunshine after disconnect.",
            )
        restarted, restart_msg = restart_sunshine_service(cfg)
        if restarted:
            return True, f"Sunshine client input set to {mode_desc}. {restart_msg}"
        return True, f"Sunshine client input set to {mode_desc} in {conf_path}. {restart_msg}"

    def hook_stop(self) -> tuple[bool, str]:
        with self._lifecycle_lock():
            backend = self.get_backend()
            if backend is None or not backend.is_available():
                return False, self._backend_error_message(backend)
            ok, msg = backend.destroy_virtual()
            backend.arrange([])
            return ok, msg

    def get_status(self) -> dict[str, Any]:
        cfg = self.config
        host_name = effective_host_name(cfg)
        backend = create_backend(cfg)
        backend_name = backend.name if backend else "unavailable"
        virtual_output = backend.virtual_output_name() if backend else "Virtual-1"
        virtual_active = bool(backend and backend.is_available() and backend.is_active())

        physical_displays: list[dict[str, Any]] = []
        known_outputs: set[str] = {virtual_output}
        actual_resolution = str_field(cfg, "resolution", "1920x1080")
        actual_pos: tuple[int, int] | None = None
        if backend and backend.is_available():
            for o in backend.list_outputs():
                known_outputs.add(o.name)
                if o.name == virtual_output:
                    lw, lh = logical_size(o)
                    if lw > 0 and lh > 0:
                        actual_resolution = f"{lw}x{lh}"
                    actual_pos = (o.x, o.y)
                    continue
                pw, ph = logical_size(o)
                physical_displays.append({
                    "name": o.name,
                    "connected": o.connected,
                    "enabled": o.enabled,
                    "priority": o.priority,
                    "x": o.x,
                    "y": o.y,
                    "width": pw,
                    "height": ph,
                })

        captured_output = detect_sunshine_captured_output(known_outputs) if virtual_active else None
        capture_mismatch = bool(
            captured_output and virtual_active and captured_output != virtual_output
        )

        adapter = create_client_adapter(cfg)
        client_info = adapter.status()

        exec_target = str(client_info.get("exec_target", "")).strip()
        target_mismatch = False
        if exec_target and client_info.get("online"):
            target_mismatch = not host_target_matches_local(exec_target)

        raw_svc = str(client_info.get("raw_service_state", "")).strip()
        ml_err = str(client_info.get("moonlight_error", "")).strip()
        ml_streaming = bool(client_info.get("moonlight_streaming", False))
        panel_off = client_info.get("panel_is_off")
        client_service_failed = bool(
            client_info["mode"] == "ssh-systemd"
            and client_info.get("online")
            and (raw_svc == "failed" or (bool(ml_err) and not ml_streaming))
        )
        panel_blanked_while_streaming = bool(
            client_info["mode"] == "ssh-systemd"
            and client_info.get("online")
            and (ml_streaming or raw_svc == "active")
            and panel_off is True
        )

        return {
            "host_name": host_name,
            "display_backend": backend_name,
            "sunshine_capture": backend.sunshine_capture_hint() if backend else "automatic",
            "virtual_output": virtual_output,
            "virtual_active": virtual_active,
            "captured_output": captured_output,
            "capture_mismatch": capture_mismatch,
            "resolution": actual_resolution,
            "actual_pos": list(actual_pos) if actual_pos is not None else None,
            "refresh_rate": int(cfg.get("refresh_rate", 60)),
            "position": str_field(cfg, "position", "right"),
            "virtual_x": cfg.get("virtual_x"),
            "virtual_y": cfg.get("virtual_y"),
            "disable_client_panel_on_stop": bool(cfg.get("disable_client_panel_on_stop", True)),
            "physical_displays": physical_displays,
            "client_mode": client_info["mode"],
            "client_name": client_info["client_name"],
            "client_host": client_info.get("client_host", ""),
            "client_service": client_info.get("client_service", ""),
            "client_online": bool(client_info.get("online", False)),
            "service_state": client_info.get("service_state", "unknown"),
            "raw_service_state": raw_svc,
            "moonlight_streaming": ml_streaming,
            "moonlight_sockets": client_info.get("moonlight_sockets", "0"),
            "moonlight_error": ml_err,
            "client_service_failed": client_service_failed,
            "panel_blanked_while_streaming": panel_blanked_while_streaming,
            "exec_target": exec_target,
            "target_mismatch": target_mismatch,
            "sudo_ok": client_info.get("sudo_ok", "unknown"),
            "display_state": client_info.get("display_state", "unknown"),
            "drm_connector": client_info.get("drm_connector", "none"),
            "drm_status": client_info.get("drm_status", "unknown"),
            "drm_enabled": client_info.get("drm_enabled", "unknown"),
            "drm_dpms": client_info.get("drm_dpms", "unknown"),
            "backlight_device": client_info.get("backlight_device", "none"),
            "backlight_power": client_info.get("backlight_power", "unknown"),
            "panel_is_off": panel_off,
        }

    def format_status_text(self, status: dict[str, Any]) -> str:
        lines = [
            f"=== Host: {status['host_name']} ({status['display_backend']}) ===",
        ]
        if status["virtual_active"]:
            pos = status.get("actual_pos")
            pos_str = f", pos={pos[0]},{pos[1]}" if pos else ""
            lines.append(
                f"Virtual Monitor : ACTIVE ({status['virtual_output']} @ "
                f"{status['resolution']}@{status['refresh_rate']}Hz, {status['position']}{pos_str})"
            )
        else:
            lines.append("Virtual Monitor : INACTIVE")

        captured = status.get("captured_output")
        if captured:
            if status.get("capture_mismatch"):
                lines.append(
                    f"Sunshine Capture: {captured} (MISMATCH: expected {status['virtual_output']})"
                )
                lines.append(
                    f"Warning         : Sunshine is capturing '{captured}' instead of "
                    f"'{status['virtual_output']}' (client mirrors host). "
                    "Run 'linux-sidecar on' or reconnect client."
                )
            else:
                lines.append(f"Sunshine Capture: {captured}")

        lines.append("Physical Displays:")
        if status["physical_displays"]:
            for disp in status["physical_displays"]:
                conn = "CONNECTED" if disp["connected"] else "DISCONNECTED"
                state = "ENABLED" if disp["enabled"] else "DISABLED"
                lines.append(f"  - {disp['name']}: {conn} | {state} | Priority {disp['priority']}")
        else:
            lines.append("  (none detected)")

        lines.append("")
        if status["client_mode"] == "manual":
            lines.append(f"=== Client: {status['client_name']} (manual) ===")
            lines.append(f"Status          : {status['display_state']}")
        elif status["client_mode"] == "command":
            lines.append(f"=== Client: {status['client_name']} (command) ===")
            lines.append(f"State           : {status['service_state']} ({status['display_state']})")
        else:
            host_label = status["client_host"] or "unconfigured"
            lines.append(f"=== Client: {status['client_name']} ({host_label}) ===")
            if not status["client_host"]:
                lines.append("Status          : NOT CONFIGURED (run 'linux-sidecar setup')")
            elif status["client_online"]:
                lines.append("SSH Connection  : ONLINE")
                lines.append(f"Service         : {status['client_service']} ({status['service_state']})")
                lines.append(f"Client Display  : {status['display_state']}")
                if status.get("panel_blanked_while_streaming"):
                    lines.append(
                        "Warning         : Client panel appears blanked while stream is active. "
                        "Run 'linux-sidecar panel on' to wake it."
                    )
                if status.get("target_mismatch"):
                    lines.append(
                        f"Warning         : Client unit targets '{status['exec_target']}', "
                        f"which does not match this host ({status['host_name']})."
                    )
            else:
                lines.append("SSH Connection  : OFFLINE (unreachable)")
        return "\n".join(lines)

    def run_doctor(self) -> dict[str, Any]:
        cfg = self.config
        detected = detect_backend_name()
        backend = create_backend(cfg)
        backend_ok = bool(backend and backend.is_available())
        missing_backend_tools = backend.missing_requirements() if backend else []

        sunshine_unit = detect_sunshine_service(cfg)
        sunshine_bin = shutil.which("sunshine")
        sunshine_active = is_sunshine_running(cfg)

        sunshine_dir = find_sunshine_config_dir()
        sunshine_conf_path = sunshine_dir / "sunshine.conf"
        sunshine_conf = read_sunshine_conf(sunshine_conf_path)
        paired_devices = read_sunshine_paired_devices(sunshine_dir)

        avahi_active = False
        if shutil.which("systemctl"):
            try:
                avahi_active = (
                    subprocess.run(
                        ["systemctl", "is-active", "--quiet", "avahi-daemon.service"],
                        timeout=3,
                    ).returncode
                    == 0
                )
            except (OSError, subprocess.TimeoutExpired):
                pass

        tray_binding = "none"
        try:
            import gi
            for ns in ("AyatanaAppIndicator3", "AppIndicator3"):
                try:
                    gi.require_version("Gtk", "3.0")
                    gi.require_version(ns, "0.1")
                    tray_binding = ns
                    break
                except (ImportError, ValueError):
                    continue
        except ImportError:
            pass

        cfg_errors = validate_config(cfg, require_client=False)
        client_mode = str_field(cfg, "client_mode", "manual")
        adapter = create_client_adapter(cfg)
        has_client_target = client_mode != "ssh-systemd" or bool(str_field(cfg, "client_host"))
        client_status = adapter.status() if has_client_target else {}

        exec_target = str(client_status.get("exec_target", "")).strip()
        target_valid = host_target_matches_local(exec_target) if exec_target else None

        return {
            "os": platform.platform(),
            "python": platform.python_version(),
            "hostname": effective_host_name(cfg),
            "local_ips": local_ipv4_addresses(),
            "session_type": os.environ.get("XDG_SESSION_TYPE", "unset"),
            "desktop": os.environ.get("XDG_CURRENT_DESKTOP", "unset"),
            "detected_backend": detected,
            "active_backend": backend.name if backend else None,
            "backend_available": backend_ok,
            "missing_backend_tools": missing_backend_tools,
            "recommended_sunshine_capture": backend.sunshine_capture_hint() if backend else "automatic",
            "sunshine_unit": sunshine_unit,
            "sunshine_binary": sunshine_bin,
            "sunshine_active": sunshine_active,
            "sunshine_conf_path": str(sunshine_conf_path),
            "sunshine_conf_capture": sunshine_conf.get("capture", "unset"),
            "sunshine_prep_configured": "global_prep_cmd" in sunshine_conf,
            "sunshine_input_state": sunshine_input_state(sunshine_conf),
            "disable_client_input": bool(cfg.get("disable_client_input", False)),
            "sunshine_paired_devices": [d["name"] for d in paired_devices if d.get("name")],
            "avahi_active": avahi_active,
            "tray_binding": tray_binding,
            "notify_send": bool(shutil.which("notify-send")),
            "config_path": str(self.config_path),
            "config_valid": not cfg_errors,
            "config_errors": cfg_errors,
            "client_mode": client_mode,
            "client_status": client_status,
            "client_exec_target": exec_target,
            "client_target_valid": target_valid,
        }

    def format_doctor_text(self, report: dict[str, Any]) -> str:
        sunshine_desc = report["sunshine_unit"] or (
            f"none (binary: {report['sunshine_binary'] or 'not in PATH'})"
        )
        cfg_state = "valid" if report["config_valid"] else "invalid"
        ips = ", ".join(report["local_ips"]) if report["local_ips"] else "none"
        paired = ", ".join(report["sunshine_paired_devices"]) if report["sunshine_paired_devices"] else "none"

        lines = [
            "=== linux-sidecar doctor ===",
            f"System            : {report['os']} (Python {report['python']})",
            f"Host / IPs        : {report['hostname']} ({ips})",
            f"Session / Desktop : {report['session_type']} / {report['desktop']}",
            f"Detected Backend  : {report['detected_backend'] or 'none'}",
            f"Selected Backend  : {report['active_backend'] or 'unavailable'} "
            f"({'OK' if report['backend_available'] else 'MISSING TOOLS'})",
        ]
        if report["missing_backend_tools"]:
            lines.append(f"Missing Tools     : {', '.join(report['missing_backend_tools'])}")
        lines.extend([
            f"Sunshine Service  : {sunshine_desc} ({'running' if report['sunshine_active'] else 'stopped'})",
            f"Sunshine Config   : {report['sunshine_conf_path']} "
            f"(capture={report['sunshine_conf_capture']}, "
            f"recommended={report['recommended_sunshine_capture']}, "
            f"prep_cmd={'yes' if report['sunshine_prep_configured'] else 'no'})",
            f"Client Input      : Sunshine={report['sunshine_input_state']} "
            f"(config disable_client_input={'true' if report['disable_client_input'] else 'false'})",
            f"Paired Clients    : {paired}",
            f"Avahi / mDNS      : {'active' if report['avahi_active'] else 'inactive'}",
            f"Tray Indicator    : {report['tray_binding']}",
            f"Desktop Notify    : {'notify-send found' if report['notify_send'] else 'not found'}",
            f"Config File       : {report['config_path']} ({cfg_state})",
        ])
        for err in report["config_errors"]:
            lines.append(f"  Config Error    : {err}")
        lines.append(f"Client Mode       : {report['client_mode']}")
        if report["client_status"]:
            st = report["client_status"]
            lines.append(f"Client Reachable  : {st.get('online')}")
            if st.get("online") and report["client_mode"] == "ssh-systemd":
                lines.append(f"Client Sudoers    : {st.get('sudo_ok', 'unknown')}")
                target = report.get("client_exec_target") or "unset"
                valid = report.get("client_target_valid")
                if valid:
                    valid_str = "matches host"
                elif valid is False:
                    valid_str = "MISMATCH with host"
                else:
                    valid_str = "unknown"
                lines.append(f"Client Host Target: {target} ({valid_str})")
        return "\n".join(lines)
