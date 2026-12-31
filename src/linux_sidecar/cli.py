"""CLI entrypoint for linux-sidecar."""

from __future__ import annotations

import argparse
import getpass
import json
import os
import pathlib
import shlex
import shutil
import subprocess
import sys
from typing import Any

from linux_sidecar import __version__
from linux_sidecar.backends import create_backend, detect_backend_name
from linux_sidecar.config import (
    VALID_BACKENDS,
    VALID_CLIENT_MODES,
    VALID_POSITIONS,
    default_config_path,
    load_config,
    save_config,
    validate_config,
)
from linux_sidecar.controller import SidecarController
from linux_sidecar.discover import (
    configure_sunshine_conf,
    discover_lan_clients,
    discover_sunshine_hosts,
    find_sunshine_config_dir,
    preferred_client_address,
)
from linux_sidecar.gui import launch_gui
from linux_sidecar.tray import SidecarTray


def open_config_editor(config_path: pathlib.Path) -> int:
    editor = os.environ.get("VISUAL") or os.environ.get("EDITOR")
    if editor:
        try:
            cmd = shlex.split(editor) + [str(config_path)]
            return subprocess.run(cmd).returncode
        except (ValueError, OSError) as exc:
            print(f"Error launching editor '{editor}': {exc}", file=sys.stderr)
            return 1
    if shutil.which("xdg-open"):
        try:
            subprocess.Popen(["xdg-open", str(config_path)])
            return 0
        except OSError as exc:
            print(f"Error launching xdg-open: {exc}", file=sys.stderr)
            return 1
    print(f"Set $EDITOR or open manually: {config_path}", file=sys.stderr)
    return 1


def _optional_int(value: str) -> int | None:
    cleaned = value.strip()
    if not cleaned:
        return None
    try:
        return int(cleaned)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"invalid integer value: '{value}'") from exc


def handle_init(args: argparse.Namespace, config_path: pathlib.Path) -> int:
    cfg = load_config(config_path)

    provided_any = any(
        getattr(args, field) is not None
        for field in (
            "display_backend",
            "client_mode",
            "client_host",
            "client_user",
            "client_name",
            "client_port",
            "host_name",
            "resolution",
            "refresh_rate",
            "scale",
            "position",
            "client_service",
            "sunshine_service",
            "poll_interval",
            "use_sudo",
            "disable_client_input",
        )
    )

    if args.display_backend is not None:
        cfg["display_backend"] = args.display_backend
    if args.client_mode is not None:
        cfg["client_mode"] = args.client_mode
    if args.client_host is not None:
        cfg["client_host"] = args.client_host.strip()
        if args.client_mode is None and cfg["client_host"]:
            cfg["client_mode"] = "ssh-systemd"
    if args.client_user is not None:
        cfg["client_user"] = args.client_user.strip()
    if args.client_name is not None:
        cfg["client_name"] = args.client_name.strip()
    if args.client_port is not None:
        cfg["client_port"] = args.client_port
    if args.host_name is not None:
        cfg["host_name"] = args.host_name.strip()
    if args.resolution is not None:
        cfg["resolution"] = args.resolution.strip()
    if args.refresh_rate is not None:
        cfg["refresh_rate"] = args.refresh_rate
    if args.scale is not None:
        cfg["scale"] = args.scale
    if args.position is not None:
        cfg["position"] = args.position
    if args.client_service is not None:
        cfg["client_service"] = args.client_service.strip()
    if args.sunshine_service is not None:
        cfg["sunshine_service"] = args.sunshine_service.strip()
    if args.poll_interval is not None:
        cfg["poll_interval_sec"] = args.poll_interval
    if args.use_sudo is not None:
        cfg["use_sudo"] = args.use_sudo
    if args.disable_client_input is not None:
        cfg["disable_client_input"] = args.disable_client_input

    if not provided_any and sys.stdin.isatty():
        def ask(prompt: str, default: Any) -> str:
            suffix = f" [{default}]" if default != "" else ""
            val = input(f"{prompt}{suffix}: ").strip()
            return val if val else str(default)

        try:
            cfg["display_backend"] = ask(
                f"Display backend ({'/'.join(VALID_BACKENDS)})", cfg["display_backend"]
            )
            cfg["resolution"] = ask("Virtual monitor resolution", cfg["resolution"])
            cfg["position"] = ask(f"Position ({'/'.join(VALID_POSITIONS)})", cfg["position"])
            cfg["client_mode"] = ask(f"Client mode ({'/'.join(VALID_CLIENT_MODES)})", cfg["client_mode"])
            if cfg["client_mode"] == "ssh-systemd":
                cfg["client_host"] = ask("Client IP or hostname", cfg["client_host"])
                cfg["client_user"] = ask("Client SSH username", cfg["client_user"] or getpass.getuser())
                cfg["client_name"] = ask("Client display label", cfg["client_name"])
        except (KeyboardInterrupt, EOFError):
            print("\nAborted.", file=sys.stderr)
            return 130

    errors = validate_config(cfg, require_client=False)
    if errors:
        for err in errors:
            print(f"Error: {err}", file=sys.stderr)
        return 1

    save_config(config_path, cfg)
    print(f"Wrote configuration to {config_path}")
    if args.disable_client_input is not None:
        is_default_cfg = config_path.resolve() == default_config_path().resolve()
        sunshine_dir = find_sunshine_config_dir()
        if is_default_cfg and ((sunshine_dir / "sunshine.conf").exists() or sunshine_dir.exists()):
            ctrl = SidecarController(config_path=config_path, config=cfg)
            _, policy_msg = ctrl.apply_sunshine_input_policy(args.disable_client_input)
            print(policy_msg)
        else:
            print("Run 'linux-sidecar setup --configure-sunshine' to apply input settings to Sunshine.")
    return 0


def handle_discover(args: argparse.Namespace) -> int:
    if not (1 <= args.port <= 65535):
        print(f"Error: Invalid --port '{args.port}'. Must be between 1 and 65535.", file=sys.stderr)
        return 1
    if args.timeout < 1:
        print(f"Error: Invalid --timeout '{args.timeout}'. Must be at least 1.", file=sys.stderr)
        return 1
    sunshine_hosts = discover_sunshine_hosts()
    clients = discover_lan_clients(
        ssh_user=args.user or "",
        port=args.port,
        timeout=args.timeout,
    )
    if args.as_json:
        print(
            json.dumps(
                {
                    "sunshine_hosts": sunshine_hosts,
                    "ssh_clients": [c.to_dict() for c in clients],
                },
                indent=2,
            )
        )
        return 0

    print("=== Sunshine mDNS Hosts ===")
    if sunshine_hosts:
        for h in sunshine_hosts:
            print(f"  - {h['name']} ({h['hostname']}) @ {h['address']}:{h['port']}")
    else:
        print("  (none advertised via mDNS)")

    print("\n=== Reachable SSH Linux Clients ===")
    if clients:
        for idx, c in enumerate(clients, start=1):
            flags = []
            if c.has_moonlight:
                flags.append("moonlight")
            if c.has_moonlight_unit:
                flags.append("moonlight.service")
            if c.has_client_conf:
                flags.append("client-conf")
            if c.sudo_ok:
                flags.append("sudo-nopasswd")
            detail = ", ".join(flags) if flags else "ssh-only"
            print(f"  [{idx}] {c.hostname} ({c.ssh_user}@{c.ip}) [{detail}]")
    else:
        print("  (no reachable SSH clients discovered on LAN)")
    return 0


def handle_setup(args: argparse.Namespace, config_path: pathlib.Path) -> int:
    if not (1 <= args.port <= 65535):
        print(f"Error: Invalid --port '{args.port}'. Must be between 1 and 65535.", file=sys.stderr)
        return 1
    cfg = load_config(config_path)
    detected = detect_backend_name()
    if detected:
        cfg["display_backend"] = detected
    print(f"Detected display backend: {detected or 'auto'}")

    print("Scanning LAN for SSH Linux clients...")
    clients = discover_lan_clients(
        ssh_user=args.user or "",
        port=args.port,
        timeout=1,
    )

    if args.auto:
        ready_clients = [c for c in clients if c.has_moonlight_unit or c.has_moonlight]
        if len(ready_clients) == 1:
            chosen = ready_clients[0]
            target_addr = preferred_client_address(chosen, port=args.port)
            cfg["client_mode"] = "ssh-systemd"
            cfg["client_host"] = target_addr
            cfg["client_user"] = chosen.ssh_user
            cfg["client_port"] = args.port
            if chosen.hostname:
                cfg["client_name"] = chosen.hostname
            print(f"Auto-selected client: {chosen.hostname} ({chosen.ssh_user}@{target_addr})")
        else:
            cfg["client_mode"] = "manual"
            print("Using 'manual' client mode (connect from any Moonlight device).")
    elif sys.stdin.isatty():
        print("Select client mode:")
        print("  [0] manual (connect from any Moonlight device: iPad, Android, PC, etc.)")
        for idx, c in enumerate(clients, start=1):
            print(f"  [{idx}] {c.hostname} ({c.ssh_user}@{c.ip}) [ssh-systemd]")
        try:
            choice_raw = input("Choice [0]: ").strip() or "0"
            idx = int(choice_raw)
        except (ValueError, KeyboardInterrupt, EOFError):
            idx = 0
        if 1 <= idx <= len(clients):
            chosen = clients[idx - 1]
            cfg["client_mode"] = "ssh-systemd"
            cfg["client_host"] = chosen.ip
            cfg["client_user"] = chosen.ssh_user
            cfg["client_port"] = args.port
            if chosen.hostname:
                cfg["client_name"] = chosen.hostname
        else:
            cfg["client_mode"] = "manual"

    if args.disable_client_input is not None:
        cfg["disable_client_input"] = args.disable_client_input

    errors = validate_config(cfg, require_client=False)
    if errors:
        for err in errors:
            print(f"Error: {err}", file=sys.stderr)
        return 1

    save_config(config_path, cfg)
    print(f"Saved configuration to {config_path}")

    if args.configure_sunshine:
        backend = create_backend(cfg)
        capture = backend.sunshine_capture_hint() if backend else "automatic"
        sunshine_dir = find_sunshine_config_dir()
        conf_file = sunshine_dir / "sunshine.conf"
        fallback_cli = str(pathlib.Path.home() / ".local" / "bin" / "linux-sidecar")
        cli_path = shutil.which("linux-sidecar") or fallback_cli
        quoted_cli = shlex.quote(cli_path)
        start_hook = f"{quoted_cli} hook start"
        stop_hook = f"{quoted_cli} hook stop"
        disable_input = bool(cfg.get("disable_client_input", False))
        configure_sunshine_conf(
            conf_file,
            capture,
            start_hook,
            stop_hook,
            disable_input=disable_input,
        )
        print(
            f"Updated Sunshine config at {conf_file} "
            f"(capture = {capture}, client input = {'disabled' if disable_input else 'enabled'})"
        )

    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="linux-sidecar",
        description="Virtual extended display controller for Linux hosts using Sunshine and Moonlight.",
    )
    parser.add_argument(
        "--config",
        type=pathlib.Path,
        default=None,
        help="Path to config.json (default: $XDG_CONFIG_HOME/linux-sidecar/config.json).",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")

    sub = parser.add_subparsers(dest="command")

    sub.add_parser(
        "on",
        aliases=["start"],
        help="Create virtual display, ensure Sunshine is up, and start client.",
    )
    sub.add_parser("off", aliases=["stop"], help="Stop client session and remove virtual display.")
    sub.add_parser("toggle", help="Toggle the wireless extended display.")

    p_panel = sub.add_parser(
        "panel",
        help="Control the client's local DRM/backlight panel independently of streaming.",
    )
    p_panel.add_argument(
        "panel_action",
        choices=("on", "off", "toggle", "status"),
        help="Panel power action to run on the client via sidecar-screen.",
    )

    p_status = sub.add_parser("status", help="Show host and client status.")
    p_status.add_argument("--json", action="store_true", dest="as_json", help="Output JSON.")

    p_doctor = sub.add_parser(
        "doctor",
        help="Inspect environment, display backend, Sunshine, and client setup.",
    )
    p_doctor.add_argument("--json", action="store_true", dest="as_json", help="Output JSON.")

    p_discover = sub.add_parser("discover", help="Scan LAN for Sunshine hosts and reachable SSH clients.")
    p_discover.add_argument("--user", default=None, help="SSH username override for probing.")
    p_discover.add_argument("--port", type=int, default=22, help="SSH port for probing.")
    p_discover.add_argument("--timeout", type=int, default=1, help="SSH connect timeout per host in seconds.")
    p_discover.add_argument("--json", action="store_true", dest="as_json", help="Output JSON.")

    p_setup = sub.add_parser("setup", help="Auto-detect display backend, scan clients, and save config.")
    p_setup.add_argument("--auto", action="store_true", help="Run non-interactively using best matches.")
    p_setup.add_argument(
        "--configure-sunshine",
        action="store_true",
        help="Update sunshine.conf capture and global_prep_cmd automatically.",
    )
    p_setup.add_argument("--user", default=None, help="SSH username override for client discovery.")
    p_setup.add_argument("--port", type=int, default=22, help="SSH port for client discovery.")
    p_setup.add_argument(
        "--disable-client-input",
        dest="disable_client_input",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Disable keyboard, mouse, and gamepad input from client devices (display-only mode).",
    )

    p_config = sub.add_parser("config", help="Display or edit configuration.")
    p_config.add_argument("--edit", action="store_true", help="Open config file in $EDITOR or xdg-open.")

    p_init = sub.add_parser("init", help="Create or update configuration.")
    p_init.add_argument("--display-backend", choices=VALID_BACKENDS, default=None, help="Display backend.")
    p_init.add_argument("--client-mode", choices=VALID_CLIENT_MODES, default=None, help="Client mode.")
    p_init.add_argument("--client-host", default=None, help="Client IP address or hostname.")
    p_init.add_argument("--client-user", default=None, help="SSH username on client.")
    p_init.add_argument("--client-name", default=None, help="Label for client in CLI and tray.")
    p_init.add_argument("--client-port", type=int, default=None, help="Client SSH port.")
    p_init.add_argument("--host-name", default=None, help="Label for host (default: system hostname).")
    p_init.add_argument("--resolution", default=None, help="Virtual monitor resolution (e.g. 1920x1080).")
    p_init.add_argument("--refresh-rate", type=int, default=None, help="Virtual monitor refresh rate in Hz.")
    p_init.add_argument("--scale", type=float, default=None, help="Virtual monitor DPR scale (e.g. 1.0).")
    p_init.add_argument("--position", choices=VALID_POSITIONS, default=None, help="Virtual monitor position.")
    p_init.add_argument("--client-service", default=None, help="Systemd service name on client.")
    p_init.add_argument(
        "--sunshine-service",
        default=None,
        help="Host Sunshine unit ('auto', name, or 'none').",
    )
    p_init.add_argument(
        "--poll-interval",
        type=int,
        default=None,
        help="Tray poll interval in seconds (0 disables).",
    )
    p_init.add_argument(
        "--use-sudo",
        "--sudo",
        dest="use_sudo",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Prefix remote systemctl commands with sudo -n (use --no-sudo to disable).",
    )
    p_init.add_argument(
        "--disable-client-input",
        dest="disable_client_input",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Disable keyboard, mouse, and gamepad input from client devices (display-only mode).",
    )

    p_hook = sub.add_parser("hook", help="Sunshine global_prep_cmd integration hooks.")
    hook_sub = p_hook.add_subparsers(dest="hook_action")
    p_hook_start = hook_sub.add_parser("start", help="Create and position virtual display.")
    p_hook_start.add_argument("--width", type=_optional_int, default=None)
    p_hook_start.add_argument("--height", type=_optional_int, default=None)
    p_hook_start.add_argument("--fps", type=_optional_int, default=None)
    hook_sub.add_parser("stop", help="Destroy virtual display and normalize physical layout.")

    sub.add_parser("gui", help="Open GTK3 dashboard and settings window.")
    sub.add_parser("tray", help="Run system tray indicator (requires GTK3 and AppIndicator3).")
    return parser


def main(argv: list[str] | None = None, default_command: str | None = None) -> int:
    parser = build_parser()
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    args = parser.parse_args(raw_argv)

    invoked_as = pathlib.Path(sys.argv[0]).name
    if not args.command:
        if default_command:
            args.command = default_command
        elif invoked_as == "linux-sidecar-tray":
            args.command = "tray"

    if not args.command:
        parser.print_help()
        return 0

    config_path = args.config.expanduser() if args.config else default_config_path()

    if args.command == "init":
        return handle_init(args, config_path)

    if args.command == "discover":
        return handle_discover(args)

    if args.command == "setup":
        return handle_setup(args, config_path)

    cfg = load_config(config_path)
    controller = SidecarController(config_path=config_path, config=cfg)

    if args.command in ("on", "start"):
        ok, _ = controller.start_screen(verbose=True)
        return 0 if ok else 1

    if args.command in ("off", "stop"):
        ok, _ = controller.stop_screen(verbose=True)
        return 0 if ok else 1

    if args.command == "toggle":
        ok, _ = controller.toggle_screen(verbose=True)
        return 0 if ok else 1

    if args.command == "panel":
        ok, _ = controller.control_client_panel(args.panel_action, verbose=True)
        return 0 if ok else 1

    if args.command == "status":
        errors = validate_config(cfg, require_client=False)
        if errors:
            for err in errors:
                print(f"Error: {err}", file=sys.stderr)
            return 1
        st = controller.get_status()
        if args.as_json:
            print(json.dumps(st, indent=2))
        else:
            print(controller.format_status_text(st))
        return 0

    if args.command == "doctor":
        report = controller.run_doctor()
        if args.as_json:
            print(json.dumps(report, indent=2))
        else:
            print(controller.format_doctor_text(report))
        return 0 if report["backend_available"] and report["config_valid"] else 1

    if args.command == "hook":
        if args.hook_action == "start":
            ok, msg = controller.hook_start(width=args.width, height=args.height, fps=args.fps)
            if not ok:
                print(f"Error: {msg}", file=sys.stderr)
            return 0 if ok else 1
        if args.hook_action == "stop":
            ok, msg = controller.hook_stop()
            if not ok:
                print(f"Error: {msg}", file=sys.stderr)
            return 0 if ok else 1
        parser.print_help()
        return 1

    if args.command == "config":
        if not config_path.exists():
            save_config(config_path, cfg)
        if args.edit:
            return open_config_editor(config_path)
        print(f"Config path: {config_path}")
        print(json.dumps(cfg, indent=2))
        return 0

    if args.command == "gui":
        return launch_gui(controller)

    if args.command == "tray":
        tray = SidecarTray(controller)
        tray.run()
        return 0

    parser.print_help()
    return 1


def main_tray(argv: list[str] | None = None) -> int:
    return main(argv=argv, default_command="tray")
