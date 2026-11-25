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
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="linux-sidecar",
        description="Wireless extended display controller using virtual monitors, Sunshine, and Moonlight.",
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

    p_status = sub.add_parser("status", help="Show host and client status.")
    p_status.add_argument("--json", action="store_true", dest="as_json", help="Output JSON.")

    p_doctor = sub.add_parser(
        "doctor",
        help="Inspect environment, display backend, Sunshine, and client setup.",
    )
    p_doctor.add_argument("--json", action="store_true", dest="as_json", help="Output JSON.")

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

    p_hook = sub.add_parser("hook", help="Sunshine global_prep_cmd integration hooks.")
    hook_sub = p_hook.add_subparsers(dest="hook_action")
    p_hook_start = hook_sub.add_parser("start", help="Create and position virtual display.")
    p_hook_start.add_argument("--width", type=int, default=None)
    p_hook_start.add_argument("--height", type=int, default=None)
    p_hook_start.add_argument("--fps", type=int, default=None)
    hook_sub.add_parser("stop", help="Destroy virtual display and normalize physical layout.")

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
        elif invoked_as in ("linux-sidecar-tray", "second-screen-tray"):
            args.command = "tray"

    if not args.command:
        parser.print_help()
        return 0

    config_path = args.config.expanduser() if args.config else default_config_path()

    if args.command == "init":
        return handle_init(args, config_path)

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

    if args.command == "tray":
        tray = SidecarTray(controller)
        tray.run()
        return 0

    parser.print_help()
    return 1


def main_tray(argv: list[str] | None = None) -> int:
    return main(argv=argv, default_command="tray")
