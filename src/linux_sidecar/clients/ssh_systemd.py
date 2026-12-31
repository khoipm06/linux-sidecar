"""SSH + systemd client adapter for headless Linux KMS/EGLFS kiosks."""

from __future__ import annotations

import pathlib
import shlex
import shutil
import socket
import subprocess
from typing import Any

from linux_sidecar.clients.base import ClientAdapter
from linux_sidecar.config import effective_client_user, str_field
from linux_sidecar.discover import discover_lan_clients


def _resolve_host_ipv4_for_target(client_host: str) -> str:
    """Return the local outbound IPv4 address used to reach client_host, if available."""
    if not client_host or not shutil.which("ip"):
        return ""
    dest = client_host.strip()
    try:
        infos = socket.getaddrinfo(dest, None, family=socket.AF_INET, type=socket.SOCK_STREAM)
        if infos and infos[0][4]:
            dest = str(infos[0][4][0])
    except OSError:
        pass
    try:
        res = subprocess.run(
            ["ip", "-4", "-o", "route", "get", dest],
            capture_output=True,
            text=True,
            timeout=2,
        )
        if res.returncode == 0:
            tokens = res.stdout.split()
            for idx, tok in enumerate(tokens):
                if tok == "src" and idx + 1 < len(tokens):
                    candidate = tokens[idx + 1].strip()
                    if candidate and ":" not in candidate:
                        return candidate
    except (OSError, subprocess.TimeoutExpired):
        pass
    return ""


def _find_reachable_client_fallback(cfg: dict[str, Any]) -> str:
    """Rediscover a client's current IP when its configured address has changed."""
    configured_host = str_field(cfg, "client_host")
    client_name = str_field(cfg, "client_name")
    targets = {
        val.strip().rstrip(".").removesuffix(".local").lower()
        for val in (configured_host, client_name)
        if val and val.strip()
    }
    if not targets:
        return ""
    user = effective_client_user(cfg)
    port = int(cfg.get("client_port", 22))
    try:
        found = discover_lan_clients(ssh_user=user, port=port, timeout=1)
    except Exception:
        return ""
    for item in found:
        item_host = item.hostname.strip().rstrip(".").removesuffix(".local").lower()
        if item_host and item_host in targets and item.ip != configured_host:
            return item.ip
    return ""


def build_ssh_base_cmd(
    cfg: dict[str, Any],
    timeout_override: int | None = None,
    host_override: str | None = None,
) -> list[str]:
    timeout = timeout_override if timeout_override is not None else int(cfg.get("ssh_timeout_sec", 3))
    port = int(cfg.get("client_port", 22))
    user = effective_client_user(cfg)
    host = host_override if host_override is not None else str_field(cfg, "client_host")

    cmd = [
        "ssh",
        "-o", f"ConnectTimeout={timeout}",
        "-o", "BatchMode=yes",
        "-p", str(port),
    ]
    identity = str_field(cfg, "ssh_identity_file")
    if identity:
        cmd.extend(["-i", str(pathlib.Path(identity).expanduser())])
    cmd.extend(["--", f"{user}@{host}"])
    return cmd


VALID_PANEL_ACTIONS = ("on", "off", "toggle", "status")


def parse_remote_status_output(stdout: str) -> dict[str, str]:
    result = {
        "service_state": "unknown",
        "backlight_device": "none",
        "backlight_power": "unknown",
        "drm_connector": "none",
        "drm_status": "unknown",
        "drm_enabled": "unknown",
        "drm_dpms": "unknown",
        "exec_target": "",
        "moonlight_sockets": "0",
        "moonlight_streaming": "0",
        "moonlight_error": "",
        "sudo_ok": "unknown",
    }
    for line in stdout.splitlines():
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if key in result and value:
            result[key] = value
    return result


def format_display_state(remote: dict[str, str]) -> str:
    drm_status = remote.get("drm_status", "unknown")
    drm_enabled = remote.get("drm_enabled", "unknown")
    drm_dpms = remote.get("drm_dpms", "unknown")
    bl_power = remote.get("backlight_power", "unknown")
    bl_dev = remote.get("backlight_device", "none")

    if drm_status == "disconnected":
        return "OFF (DRM connector forced off)"
    if bl_power == "4":
        return f"OFF (backlight off / {bl_dev})"
    if bl_power == "0":
        if drm_dpms.lower() == "off":
            return "BLANKED (DPMS off)"
        if drm_enabled == "enabled":
            return f"ON ({bl_dev}, DRM enabled)"
        return f"ON ({bl_dev})"
    if drm_enabled == "enabled" and drm_dpms.lower() == "on":
        return "ON (DRM enabled)"
    if drm_dpms != "unknown":
        return f"DPMS {drm_dpms}"
    return "unknown"


def infer_panel_is_off(remote: dict[str, str]) -> bool | None:
    drm_status = remote.get("drm_status", "unknown")
    drm_enabled = remote.get("drm_enabled", "unknown")
    drm_dpms = remote.get("drm_dpms", "unknown")
    bl_power = remote.get("backlight_power", "unknown")
    if drm_status not in ("unknown", "") and drm_status != "connected":
        return True
    if drm_enabled not in ("unknown", "") and drm_enabled != "enabled":
        return True
    if drm_dpms not in ("unknown", "") and drm_dpms.lower() != "on":
        return True
    if bl_power not in ("unknown", "") and bl_power != "0":
        return True
    if drm_status == "connected" or drm_enabled == "enabled" or bl_power == "0":
        return False
    return None


def format_service_state(remote: dict[str, str]) -> str:
    svc = remote.get("service_state", "unknown")
    err = remote.get("moonlight_error", "")
    if svc == "failed":
        return f"failed ({err})" if err else "failed"
    if svc != "active":
        return svc
    try:
        sockets = int(remote.get("moonlight_sockets", "0"))
    except ValueError:
        sockets = 0
    streaming = remote.get("moonlight_streaming", "0") == "1"
    if streaming and sockets > 0:
        return f"active (streaming, {sockets} sockets)"
    if err:
        return f"active (disconnected: {err})"
    if streaming:
        return "active (streaming)"
    if sockets > 0:
        return f"active (connecting, {sockets} sockets)"
    return "active"


class SshSystemdClientAdapter(ClientAdapter):
    mode = "ssh-systemd"

    def _run_ssh(
        self,
        remote_args: list[str],
        *,
        timeout: int,
        timeout_override: int | None = None,
    ) -> tuple[subprocess.CompletedProcess[str], str]:
        host = str_field(self.config, "client_host")
        ssh_cmd = build_ssh_base_cmd(self.config, timeout_override=timeout_override) + remote_args
        try:
            res = subprocess.run(ssh_cmd, capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            fallback = _find_reachable_client_fallback(self.config)
            if fallback:
                fb_cmd = build_ssh_base_cmd(
                    self.config, timeout_override=timeout_override, host_override=fallback
                ) + remote_args
                res = subprocess.run(fb_cmd, capture_output=True, text=True, timeout=timeout)
                return res, fallback
            raise
        if res.returncode == 255 and host:
            fallback = _find_reachable_client_fallback(self.config)
            if fallback:
                fb_cmd = build_ssh_base_cmd(
                    self.config, timeout_override=timeout_override, host_override=fallback
                ) + remote_args
                res = subprocess.run(fb_cmd, capture_output=True, text=True, timeout=timeout)
                return res, fallback
        return res, host

    def _run_service_action(self, action: str) -> tuple[bool, str]:
        service = str_field(self.config, "client_service", "moonlight.service") or "moonlight.service"
        prefix = "sudo -n " if self.config.get("use_sudo", True) else ""
        remote_cmd = f"{prefix}systemctl {shlex.quote(action)} {shlex.quote(service)}"

        timeout = int(self.config.get("ssh_timeout_sec", 3))
        try:
            res, _ = self._run_ssh([remote_cmd], timeout=timeout + 15)
        except subprocess.TimeoutExpired:
            return False, f"SSH command timed out connecting to {str_field(self.config, 'client_host')}."
        except OSError as exc:
            return False, f"Failed to execute ssh: {exc}"

        if res.returncode == 0:
            return True, ""
        return False, res.stderr.strip() or f"ssh exited with status {res.returncode}"

    def start(self) -> tuple[bool, str]:
        host = str_field(self.config, "client_host")
        if not host:
            return False, "client_host is required when client_mode is 'ssh-systemd'."
        service = str_field(self.config, "client_service", "moonlight.service") or "moonlight.service"
        prefix = "sudo -n " if self.config.get("use_sudo", True) else ""
        q_svc = shlex.quote(service)
        host_ipv4 = _resolve_host_ipv4_for_target(host)
        err_ignore = (
            "Qt Warning: Could not set cursor|Detected locale|"
            "No translation available|Unable to detect Wayland"
        )
        err_regex = (
            "invalid ELF header|error while loading shared libraries|symbol lookup error|"
            "Failed to connect|ConnectionRefusedError|Connection refused|is now offline|"
            "timed out|No connected display|"
            "Could not (open|create|initialize|find|connect|load)|"
            "Permission denied|EGL.*fail|KMS.*fail"
        )
        host_setup = (
            f'host_ip={shlex.quote(host_ipv4)}; '
            'if [ -z "$host_ip" ]; then '
            'ssh_src="${SSH_CONNECTION%% *}"; '
            'case "$ssh_src" in *:*) ;; *) host_ip="$ssh_src" ;; esac; '
            "fi; "
            'if [ -n "$host_ip" ] && [ -x /usr/local/bin/sidecar-screen ]; then '
            f'{prefix}/usr/local/bin/sidecar-screen set-host "$host_ip" >/dev/null 2>&1 || true; '
            "fi; "
        )
        start_script = (
            host_setup
            + f"{prefix}systemctl start {q_svc} || exit $?; "
            "i=0; "
            "while [ $i -lt 25 ]; do "
            f'act=$(systemctl show -p ActiveState --value {q_svc} 2>/dev/null || true); '
            f'sub=$(systemctl show -p SubState --value {q_svc} 2>/dev/null || true); '
            '[ -z "$act" ] && exit 0; '
            'jlog=""; jerr=""; '
            'if command -v journalctl >/dev/null 2>&1; then '
            f'inv=$(systemctl show -p InvocationID --value {q_svc} 2>/dev/null || true); '
            'if [ -n "$inv" ]; then '
            'jlog=$(journalctl _SYSTEMD_INVOCATION_ID="$inv" --no-pager 2>/dev/null | tail -n 50 || true); '
            'else '
            f'jlog=$(journalctl -u {q_svc} --no-pager -n 25 2>/dev/null || true); '
            'fi; '
            f'jerr=$(printf "%s\\n" "$jlog" | grep -ivE "{err_ignore}" '
            f'| grep -iE "{err_regex}" | tail -n 1 '
            '| sed "s/.*moonlight\\[[0-9]*\\]: //;s/.*Qt Critical: //;s/.*Qt Warning: //"); '
            'fi; '
            'if [ "$act" = "failed" ] || [ "$act" = "inactive" ]; then '
            f'res=$(systemctl show -p Result --value {q_svc} 2>/dev/null || true); '
            f'code=$(systemctl show -p ExecMainStatus --value {q_svc} 2>/dev/null || true); '
            'if [ -n "$jerr" ]; then printf "%s\\n" "$jerr" >&2; '
            'elif [ -n "$res" ] && [ "$res" != "success" ]; then '
            'printf "unit %s (%s, status %s)\\n" "$act" "$res" "${code:-?}" >&2; '
            'else printf "unit exited immediately (%s)\\n" "$act" >&2; fi; '
            'exit 1; fi; '
            'if [ "$act" = "active" ] && [ "$sub" = "running" ] && [ -n "$jlog" ]; then '
            'if printf "%s\\n" "$jlog" '
            '| grep -qE "Decoded frame|EGLRenderer|KMSDRM|Received first audio packet"; then '
            'exit 0; fi; fi; '
            'if [ -n "$jerr" ]; then '
            f'{prefix}systemctl stop {q_svc} >/dev/null 2>&1 || true; '
            'printf "%s\\n" "$jerr" >&2; '
            'exit 1; fi; '
            'sleep 0.3; i=$((i + 1)); done; exit 0'
        )
        timeout = int(self.config.get("ssh_timeout_sec", 3))
        try:
            res, used_host = self._run_ssh([f"sh -c {shlex.quote(start_script)}"], timeout=timeout + 15)
        except subprocess.TimeoutExpired:
            return False, f"Failed to start {service} on {host}: SSH command timed out."
        except OSError as exc:
            return False, f"Failed to start {service} on {host}: {exc}"

        if res.returncode == 0:
            return True, f"Started {service} on {used_host}."
        err = res.stderr.strip() or f"ssh exited with status {res.returncode}"
        return False, f"Failed to start {service} on {used_host}: {err}"

    def stop(self) -> tuple[bool, str]:
        host = str_field(self.config, "client_host")
        if not host:
            return True, ""
        service = str_field(self.config, "client_service", "moonlight.service") or "moonlight.service"
        prefix = "sudo -n " if self.config.get("use_sudo", True) else ""
        q_svc = shlex.quote(service)
        disable_panel = bool(self.config.get("disable_client_panel_on_stop", True))

        if disable_panel:
            stop_script = (
                f"{prefix}systemctl stop {q_svc} || exit $?; "
                "if [ -x /usr/local/bin/sidecar-screen ]; then "
                f"{prefix}/usr/local/bin/sidecar-screen off >/dev/null 2>&1 || true; "
                "fi"
            )
        else:
            stop_script = (
                "keep_ok=0; "
                "if [ -x /usr/local/bin/sidecar-screen ]; then "
                f"{prefix}/usr/local/bin/sidecar-screen keep-next-stop >/dev/null 2>&1 && keep_ok=1; "
                "fi; "
                f"{prefix}systemctl stop {q_svc} || exit $?; "
                'if [ "$keep_ok" -eq 0 ] && [ -x /usr/local/bin/sidecar-screen ]; then '
                f"{prefix}/usr/local/bin/sidecar-screen on >/dev/null 2>&1 || true; "
                "fi"
            )

        timeout = int(self.config.get("ssh_timeout_sec", 3))
        try:
            res, used_host = self._run_ssh([f"sh -c {shlex.quote(stop_script)}"], timeout=timeout + 15)
        except subprocess.TimeoutExpired:
            return False, f"remote stop failed: SSH command timed out connecting to {host}."
        except OSError as exc:
            return False, f"remote stop failed: Failed to execute ssh: {exc}"

        if res.returncode == 0:
            return True, f"Stopped {service} on {used_host}."
        err = res.stderr.strip() or f"ssh exited with status {res.returncode}"
        return False, f"remote stop failed: {err}"

    def panel_action(self, action: str) -> tuple[bool, str]:
        if action not in VALID_PANEL_ACTIONS:
            return (
                False,
                f"Invalid panel action '{action}'. Must be one of: {', '.join(VALID_PANEL_ACTIONS)}.",
            )
        host = str_field(self.config, "client_host")
        if not host:
            return False, "client_host is required when client_mode is 'ssh-systemd'."
        use_sudo = bool(self.config.get("use_sudo", True))
        prefix = "sudo -n " if (use_sudo and action != "status") else ""
        remote_cmd = f"{prefix}/usr/local/bin/sidecar-screen {shlex.quote(action)}"
        timeout = int(self.config.get("ssh_timeout_sec", 3))
        try:
            res, used_host = self._run_ssh([remote_cmd], timeout=timeout + 15)
        except subprocess.TimeoutExpired:
            return False, f"SSH command timed out connecting to {host}."
        except OSError as exc:
            return False, f"Failed to execute ssh: {exc}"
        if res.returncode == 0:
            out = res.stdout.strip()
            if action == "status" and out:
                return True, out
            return True, f"Client panel action '{action}' completed on {used_host}."
        err = res.stderr.strip() or f"ssh exited with status {res.returncode}"
        return False, f"Failed to run panel action '{action}' on {used_host}: {err}"

    def status(self) -> dict[str, Any]:
        client_host = str_field(self.config, "client_host")
        client_user = effective_client_user(self.config)
        client_name = str_field(self.config, "client_name") or client_host or "Unconfigured"
        service = str_field(self.config, "client_service", "moonlight.service") or "moonlight.service"
        backlight_pref = str_field(self.config, "client_backlight", "auto") or "auto"
        use_sudo = bool(self.config.get("use_sudo", True))

        online = False
        remote_info = parse_remote_status_output("")

        if client_host:
            if backlight_pref == "auto":
                bl_snippet = (
                    'bl_dev=none; bl_pow=unknown; '
                    'if [ -x /usr/local/bin/sidecar-screen ]; then '
                    'ss_out=$(/usr/local/bin/sidecar-screen status 2>/dev/null || true); '
                    'bl_dev=$(printf "%s\\n" "$ss_out" | awk -F= "/^backlight=/{print \\$2; exit}"); '
                    'bl_pow=$(printf "%s\\n" "$ss_out" | awk -F= "/^bl_power=/{print \\$2; exit}"); '
                    'fi; '
                    'if [ -z "$bl_dev" ] || [ "$bl_dev" = "none" ]; then bl_dev=none; bl_pow=unknown; '
                    'for d in /sys/class/backlight/*; do '
                    'if [ -r "$d/bl_power" ]; then '
                    'bl_dev=$(basename "$d"); '
                    'bl_pow=$(cat "$d/bl_power" 2>/dev/null || echo unknown); break; fi; '
                    'done; fi'
                )
            else:
                quoted_bl = shlex.quote(backlight_pref)
                bl_snippet = (
                    f'bl_dev={quoted_bl}; '
                    f'bl_pow=$(cat /sys/class/backlight/{quoted_bl}/bl_power 2>/dev/null || echo unknown)'
                )

            drm_snippet = (
                'drm_conn=none; drm_st=unknown; drm_en=unknown; drm_dpms=unknown; drm_c=""; '
                'if [ -n "${ss_out:-}" ]; then '
                'drm_conn=$(printf "%s\\n" "$ss_out" | awk -F= "/^connector=/{print \\$2; exit}"); '
                'drm_st=$(printf "%s\\n" "$ss_out" | awk -F= "/^drm_status=/{print \\$2; exit}"); '
                'drm_en=$(printf "%s\\n" "$ss_out" | awk -F= "/^drm_enabled=/{print \\$2; exit}"); '
                'drm_dpms=$(printf "%s\\n" "$ss_out" | awk -F= "/^drm_dpms=/{print \\$2; exit}"); '
                'fi; '
                'if [ -z "$drm_conn" ] || [ "$drm_conn" = "none" ]; then '
                'drm_conn=none; drm_st=unknown; drm_en=unknown; drm_dpms=unknown; '
                'if [ -r /run/linux-sidecar/drm_connector ]; then '
                'saved_c=$(cat /run/linux-sidecar/drm_connector 2>/dev/null || true); '
                'case "$saved_c" in ""|*/*) ;; *) '
                'if [ -r "/sys/class/drm/$saved_c/status" ]; then '
                'drm_c="/sys/class/drm/$saved_c"; fi ;; esac; '
                'fi; '
                'if [ -z "$drm_c" ]; then '
                'for c in /sys/class/drm/card*-eDP-* '
                '/sys/class/drm/card*-LVDS-* /sys/class/drm/card*-DSI-*; do '
                'if [ -r "$c/status" ]; then drm_c="$c"; break; fi; '
                'done; '
                'fi; '
                'if [ -z "$drm_c" ]; then '
                'for c in /sys/class/drm/card*-*; do '
                'if [ -r "$c/status" ] && [ "$(cat "$c/status" 2>/dev/null)" = "connected" ]; '
                'then drm_c="$c"; break; fi; '
                'done; '
                'fi; '
                'if [ -n "$drm_c" ]; then '
                'drm_conn=$(basename "$drm_c"); '
                'drm_st=$(cat "$drm_c/status" 2>/dev/null || echo unknown); '
                'drm_en=$(cat "$drm_c/enabled" 2>/dev/null || echo unknown); '
                'drm_dpms=$(cat "$drm_c/dpms" 2>/dev/null || echo unknown); '
                'fi; fi; '
                'if [ "$drm_dpms" = "unknown" ] || [ -z "$drm_dpms" ]; then '
                'if [ "$drm_conn" != "none" ] && [ -r "/sys/class/drm/$drm_conn/dpms" ]; then '
                'drm_dpms=$(cat "/sys/class/drm/$drm_conn/dpms" 2>/dev/null || echo unknown); fi; fi'
            )

            q_svc = shlex.quote(service)
            err_ignore = (
                "Qt Warning: Could not set cursor|Detected locale|"
                "No translation available|Unable to detect Wayland"
            )
            err_regex = (
                "invalid ELF header|error while loading shared libraries|symbol lookup error|"
                "Failed to connect|ConnectionRefusedError|Connection refused|is now offline|"
                "timed out|No connected display|"
                "Could not (open|create|initialize|find|connect|load)|"
                "Permission denied|EGL.*fail|KMS.*fail"
            )
            sudo_check = (
                f'if sudo -n systemctl is-active {q_svc} >/dev/null 2>&1 || '
                f'sudo -n systemctl is-active {q_svc} 2>/dev/null | grep -qE "^(active|inactive|failed)$"; '
                'then sudo_ok=yes; else sudo_ok=no; fi'
                if use_sudo
                else 'sudo_ok=na'
            )
            extra_snippet = (
                'exec_t=""; '
                'if [ -r /run/linux-sidecar/stream.env ]; then '
                'exec_t=$(awk -F= "/^SIDECAR_HOST_ADDRESS=/{print \\$2; exit}" '
                '/run/linux-sidecar/stream.env 2>/dev/null || true); fi; '
                f'if [ -z "$exec_t" ]; then exec_t=$(systemctl cat {q_svc} 2>/dev/null | '
                'awk -F= "/^Environment=SIDECAR_HOST_ADDRESS=/{print \\$3; exit}"); fi; '
                f'if [ -z "$exec_t" ]; then exec_t=$(systemctl cat {q_svc} 2>/dev/null | '
                'awk -F"stream " "/^ExecStart=/ && /stream / {split(\\$2, a, / /); print a[1]; exit}"); fi; '
                'socks=0; '
                'if command -v ss >/dev/null 2>&1; then '
                'socks=$(ss -tunap 2>/dev/null | grep -c "moonlight" || true); '
                'fi; '
                'ml_stream=0; ml_err=""; '
                'if [ "$svc" = "active" ] || [ "$svc" = "failed" ]; then '
                'if command -v journalctl >/dev/null 2>&1; then '
                f'inv=$(systemctl show -p InvocationID --value {q_svc} 2>/dev/null || true); '
                'if [ -n "$inv" ]; then '
                'jlog=$(journalctl _SYSTEMD_INVOCATION_ID="$inv" --no-pager 2>/dev/null '
                '| tail -n 60 || true); '
                'else '
                f'jlog=$(journalctl -u {q_svc} --no-pager -n 30 2>/dev/null || true); '
                'fi; '
                'if [ "$svc" = "active" ] && printf "%s\\n" "$jlog" | '
                'grep -qE "Decoded frame|EGLRenderer|KMSDRM|Received first audio packet"; then '
                'ml_stream=1; fi; '
                'if [ "$ml_stream" -eq 0 ]; then '
                'ml_err=$(printf "%s\\n" "$jlog" | '
                f'grep -ivE "{err_ignore}" | grep -iE "{err_regex}" | '
                'tail -n 1 | sed "s/.*moonlight\\[[0-9]*\\]: //;s/.*Qt Critical: //"); '
                'fi; '
                'fi; '
                'if [ "$svc" = "failed" ] && [ -z "$ml_err" ]; then '
                f'f_res=$(systemctl show -p Result --value {q_svc} 2>/dev/null || true); '
                f'f_code=$(systemctl show -p ExecMainStatus --value {q_svc} 2>/dev/null || true); '
                '[ -n "$f_res" ] && ml_err="${f_res} (status ${f_code:-?})"; '
                'fi; '
                'fi; '
                f'{sudo_check}'
            )

            probe_script = (
                f'svc=$(systemctl is-active {q_svc} 2>/dev/null || true); '
                '[ -z "$svc" ] && svc=unknown; '
                f'{bl_snippet}; '
                f'{drm_snippet}; '
                f'{extra_snippet}; '
                'printf "service_state=%s\\nbacklight_device=%s\\nbacklight_power=%s\\n'
                'drm_connector=%s\\ndrm_status=%s\\ndrm_enabled=%s\\ndrm_dpms=%s\\nexec_target=%s\\n'
                'moonlight_sockets=%s\\nmoonlight_streaming=%s\\nmoonlight_error=%s\\nsudo_ok=%s\\n" '
                '"$svc" "$bl_dev" "$bl_pow" "$drm_conn" "$drm_st" "$drm_en" "$drm_dpms" "$exec_t" '
                '"$socks" "$ml_stream" "$ml_err" "$sudo_ok"'
            )
            remote_probe = f"sh -c {shlex.quote(probe_script)}"
            timeout = min(int(self.config.get("ssh_timeout_sec", 3)), 5)
            try:
                res, _ = self._run_ssh([remote_probe], timeout=timeout + 4, timeout_override=timeout)
                if res.returncode == 0:
                    online = True
                    remote_info = parse_remote_status_output(res.stdout)
            except Exception:
                pass

        return {
            "mode": self.mode,
            "client_name": client_name,
            "client_host": client_host,
            "client_user": client_user,
            "client_service": service,
            "online": online,
            "service_state": format_service_state(remote_info),
            "raw_service_state": remote_info["service_state"],
            "backlight_device": remote_info["backlight_device"],
            "backlight_power": remote_info["backlight_power"],
            "drm_connector": remote_info["drm_connector"],
            "drm_status": remote_info["drm_status"],
            "drm_enabled": remote_info["drm_enabled"],
            "drm_dpms": remote_info["drm_dpms"],
            "panel_is_off": infer_panel_is_off(remote_info) if online else None,
            "exec_target": remote_info["exec_target"],
            "moonlight_sockets": remote_info["moonlight_sockets"],
            "moonlight_streaming": remote_info["moonlight_streaming"] == "1",
            "moonlight_error": remote_info["moonlight_error"],
            "sudo_ok": remote_info["sudo_ok"],
            "display_state": format_display_state(remote_info),
        }
