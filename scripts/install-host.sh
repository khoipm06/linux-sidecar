#!/usr/bin/env bash
set -euo pipefail
shopt -u patsub_replacement 2>/dev/null || true

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

BIN_DIR="$HOME/.local/bin"
LIB_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/linux-sidecar"
CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/linux-sidecar"
APPLICATIONS_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
AUTOSTART_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/autostart"
ICONS_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/icons"
SUNSHINE_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/sunshine"

DISPLAY_BACKEND=""
CLIENT_MODE=""
CLIENT_HOST=""
CLIENT_USER=""
CLIENT_NAME=""
CLIENT_PORT=""
HOST_NAME=""
RESOLUTION=""
REFRESH_RATE=""
SCALE=""
POSITION=""
CLIENT_SERVICE=""
SUNSHINE_SERVICE=""
POLL_INTERVAL=""
NO_SUDO=false
DISABLE_CLIENT_INPUT=false

INSTALL_DESKTOP=true
INSTALL_AUTOSTART=true
INSTALL_SUNSHINE_SCRIPTS=false
NON_INTERACTIVE=false
DRY_RUN=false

usage() {
    cat <<'EOF'
Usage: install-host.sh [options]

Install the linux-sidecar CLI/tray controller and desktop entries on a Linux host.

Options:
  --bin-dir DIR               Launcher install directory (default: ~/.local/bin)
  --lib-dir DIR               Package install directory (default: ~/.local/share/linux-sidecar)
  --config-dir DIR            Config directory (default: ~/.config/linux-sidecar)
  --applications-dir DIR      Desktop entries directory (default: ~/.local/share/applications)
  --autostart-dir DIR         Autostart entries directory (default: ~/.config/autostart)
  --icons-dir DIR             Icon theme root directory (default: ~/.local/share/icons)
  --sunshine-dir DIR          Sunshine config directory (default: ~/.config/sunshine)
  --display-backend NAME      Backend: auto|kde-wayland|hyprland|sway|x11|custom
  --client-mode MODE          Client mode: manual|ssh-systemd|command
  --client-host HOST          Client IP address or hostname (for ssh-systemd)
  --client-user USER          SSH username on client
  --client-name NAME          Display label for client
  --client-port PORT          Client SSH port
  --host-name NAME            Display label for host
  --resolution WxH            Virtual monitor resolution (e.g. 1920x1080)
  --refresh-rate HZ           Virtual monitor refresh rate (e.g. 60)
  --scale FLOAT               Virtual monitor DPR scale (e.g. 1.0)
  --position POS              Virtual monitor position: right|left|above|below
  --client-service UNIT       Systemd unit on client (default: moonlight.service)
  --sunshine-service UNIT     Sunshine user unit, 'auto', or 'none'
  --poll-interval SEC         Tray poll interval in seconds (0 disables)
  --no-sudo                   Do not prefix remote systemctl commands with sudo
  --disable-client-input      Disable client keyboard, mouse, and gamepad input (display-only)
  --install-sunshine-scripts  Install start-virtual.sh and stop-virtual.sh to --sunshine-dir
  --no-desktop                Skip installing application .desktop launcher
  --no-autostart              Skip installing autostart .desktop entry
  --non-interactive           Do not prompt for configuration values
  --dry-run                   Print actions without writing files
  -h, --help                  Show this help message
EOF
}

require_arg() {
    if [[ "$2" -lt 2 ]]; then
        echo "Error: Option '$1' requires an argument." >&2
        usage >&2
        exit 1
    fi
}

to_abs_path() {
    local p="$1"
    if [[ "$p" == /* ]]; then
        printf '%s\n' "$p"
    else
        printf '%s/%s\n' "$PWD" "$p"
    fi
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --bin-dir) require_arg "$1" "$#"; BIN_DIR="$2"; shift 2 ;;
        --lib-dir) require_arg "$1" "$#"; LIB_DIR="$2"; shift 2 ;;
        --config-dir) require_arg "$1" "$#"; CONFIG_DIR="$2"; shift 2 ;;
        --applications-dir) require_arg "$1" "$#"; APPLICATIONS_DIR="$2"; shift 2 ;;
        --autostart-dir) require_arg "$1" "$#"; AUTOSTART_DIR="$2"; shift 2 ;;
        --icons-dir) require_arg "$1" "$#"; ICONS_DIR="$2"; shift 2 ;;
        --sunshine-dir) require_arg "$1" "$#"; SUNSHINE_DIR="$2"; shift 2 ;;
        --display-backend) require_arg "$1" "$#"; DISPLAY_BACKEND="$2"; shift 2 ;;
        --client-mode) require_arg "$1" "$#"; CLIENT_MODE="$2"; shift 2 ;;
        --client-host) require_arg "$1" "$#"; CLIENT_HOST="$2"; shift 2 ;;
        --client-user) require_arg "$1" "$#"; CLIENT_USER="$2"; shift 2 ;;
        --client-name) require_arg "$1" "$#"; CLIENT_NAME="$2"; shift 2 ;;
        --client-port) require_arg "$1" "$#"; CLIENT_PORT="$2"; shift 2 ;;
        --host-name) require_arg "$1" "$#"; HOST_NAME="$2"; shift 2 ;;
        --resolution) require_arg "$1" "$#"; RESOLUTION="$2"; shift 2 ;;
        --refresh-rate) require_arg "$1" "$#"; REFRESH_RATE="$2"; shift 2 ;;
        --scale) require_arg "$1" "$#"; SCALE="$2"; shift 2 ;;
        --position) require_arg "$1" "$#"; POSITION="$2"; shift 2 ;;
        --client-service) require_arg "$1" "$#"; CLIENT_SERVICE="$2"; shift 2 ;;
        --sunshine-service) require_arg "$1" "$#"; SUNSHINE_SERVICE="$2"; shift 2 ;;
        --poll-interval) require_arg "$1" "$#"; POLL_INTERVAL="$2"; shift 2 ;;
        --no-sudo) NO_SUDO=true; shift ;;
        --disable-client-input) DISABLE_CLIENT_INPUT=true; shift ;;
        --install-sunshine-scripts) INSTALL_SUNSHINE_SCRIPTS=true; shift ;;
        --no-desktop) INSTALL_DESKTOP=false; shift ;;
        --no-autostart) INSTALL_AUTOSTART=false; shift ;;
        --non-interactive) NON_INTERACTIVE=true; shift ;;
        --dry-run) DRY_RUN=true; shift ;;
        -h|--help) usage; exit 0 ;;
        *) echo "Unknown option: $1" >&2; usage >&2; exit 1 ;;
    esac
done

BIN_DIR="$(to_abs_path "$BIN_DIR")"
LIB_DIR="$(to_abs_path "$LIB_DIR")"
CONFIG_DIR="$(to_abs_path "$CONFIG_DIR")"
APPLICATIONS_DIR="$(to_abs_path "$APPLICATIONS_DIR")"
AUTOSTART_DIR="$(to_abs_path "$AUTOSTART_DIR")"
ICONS_DIR="$(to_abs_path "$ICONS_DIR")"
SUNSHINE_DIR="$(to_abs_path "$SUNSHINE_DIR")"

render_template() {
    local src="$1"
    local dst="$2"
    local bin_path="$3"
    local exec_bin="$bin_path"
    if [[ "$exec_bin" =~ [[:space:]] ]]; then
        exec_bin="\"${exec_bin//\"/\\\"}\""
    fi
    local content
    content="$(cat "$src")"
    content="${content//\{\{BIN_PATH\}\}/$exec_bin}"
    if [[ "$DRY_RUN" == true ]]; then
        echo "[dry-run] write $dst"
        return 0
    fi
    mkdir -p "$(dirname "$dst")"
    printf '%s\n' "$content" > "$dst"
}

write_launcher() {
    local dst="$1"
    local module_entry="$2"
    local pkg_src="$3"
    if [[ "$DRY_RUN" == true ]]; then
        echo "[dry-run] write launcher (0755) $dst -> $module_entry"
        return 0
    fi
    mkdir -p "$(dirname "$dst")"
    local py_pkg_src
    py_pkg_src="$(python3 -c 'import json, sys; print(json.dumps(sys.argv[1]))' "$pkg_src")"
    cat > "$dst" <<EOF
#!/usr/bin/env python3
import sys

sys.path.insert(0, $py_pkg_src)
from linux_sidecar.cli import $module_entry

raise SystemExit($module_entry())
EOF
    chmod 0755 "$dst"
}

PKG_DST="$LIB_DIR/src"
TARGET_BIN="$BIN_DIR/linux-sidecar"
TARGET_TRAY_BIN="$BIN_DIR/linux-sidecar-tray"
TARGET_CONFIG="$CONFIG_DIR/config.json"

if [[ "$DRY_RUN" == true ]]; then
    echo "[dry-run] copy $REPO_ROOT/src/linux_sidecar -> $PKG_DST/linux_sidecar"
else
    mkdir -p "$PKG_DST"
    rm -rf "$PKG_DST/linux_sidecar"
    cp -r "$REPO_ROOT/src/linux_sidecar" "$PKG_DST/linux_sidecar"
fi

write_launcher "$TARGET_BIN" "main" "$PKG_DST"
write_launcher "$TARGET_TRAY_BIN" "main_tray" "$PKG_DST"

INIT_ARGS=(--config "$TARGET_CONFIG" init)
[[ -n "$DISPLAY_BACKEND" ]] && INIT_ARGS+=(--display-backend "$DISPLAY_BACKEND")
[[ -n "$CLIENT_MODE" ]] && INIT_ARGS+=(--client-mode "$CLIENT_MODE")
[[ -n "$CLIENT_HOST" ]] && INIT_ARGS+=(--client-host "$CLIENT_HOST")
[[ -n "$CLIENT_USER" ]] && INIT_ARGS+=(--client-user "$CLIENT_USER")
[[ -n "$CLIENT_NAME" ]] && INIT_ARGS+=(--client-name "$CLIENT_NAME")
[[ -n "$CLIENT_PORT" ]] && INIT_ARGS+=(--client-port "$CLIENT_PORT")
[[ -n "$HOST_NAME" ]] && INIT_ARGS+=(--host-name "$HOST_NAME")
[[ -n "$RESOLUTION" ]] && INIT_ARGS+=(--resolution "$RESOLUTION")
[[ -n "$REFRESH_RATE" ]] && INIT_ARGS+=(--refresh-rate "$REFRESH_RATE")
[[ -n "$SCALE" ]] && INIT_ARGS+=(--scale "$SCALE")
[[ -n "$POSITION" ]] && INIT_ARGS+=(--position "$POSITION")
[[ -n "$CLIENT_SERVICE" ]] && INIT_ARGS+=(--client-service "$CLIENT_SERVICE")
[[ -n "$SUNSHINE_SERVICE" ]] && INIT_ARGS+=(--sunshine-service "$SUNSHINE_SERVICE")
[[ -n "$POLL_INTERVAL" ]] && INIT_ARGS+=(--poll-interval "$POLL_INTERVAL")
[[ "$NO_SUDO" == true ]] && INIT_ARGS+=(--no-sudo)
[[ "$DISABLE_CLIENT_INPUT" == true ]] && INIT_ARGS+=(--disable-client-input)

if [[ "$DRY_RUN" == true ]]; then
    echo "[dry-run] $TARGET_BIN ${INIT_ARGS[*]}"
else
    if [[ "$NON_INTERACTIVE" == true ]]; then
        "$TARGET_BIN" "${INIT_ARGS[@]}" < /dev/null
    else
        "$TARGET_BIN" "${INIT_ARGS[@]}"
    fi
fi

if [[ "$INSTALL_DESKTOP" == true || "$INSTALL_AUTOSTART" == true ]]; then
    ICON_DST_DIR="$ICONS_DIR/hicolor/scalable/apps"
    for icon_name in linux-sidecar.svg linux-sidecar-inactive.svg; do
        icon_src="$REPO_ROOT/src/linux_sidecar/assets/$icon_name"
        if [[ -f "$icon_src" ]]; then
            if [[ "$DRY_RUN" == true ]]; then
                echo "[dry-run] install -m 0644 $icon_src $ICON_DST_DIR/$icon_name"
            else
                mkdir -p "$ICON_DST_DIR"
                install -m 0644 "$icon_src" "$ICON_DST_DIR/$icon_name"
            fi
        fi
    done
    if [[ "$DRY_RUN" == false ]]; then
        if [[ ! -e "$ICONS_DIR/hicolor/index.theme" && -f /usr/share/icons/hicolor/index.theme ]]; then
            cp /usr/share/icons/hicolor/index.theme "$ICONS_DIR/hicolor/index.theme" 2>/dev/null || true
        fi
        if command -v gtk-update-icon-cache >/dev/null 2>&1; then
            gtk-update-icon-cache -f -q -t "$ICONS_DIR/hicolor" 2>/dev/null || true
        fi
    fi
fi

if [[ "$INSTALL_DESKTOP" == true ]]; then
    render_template \
        "$REPO_ROOT/host/desktop/linux-sidecar.desktop.template" \
        "$APPLICATIONS_DIR/linux-sidecar.desktop" \
        "$TARGET_BIN"
    if [[ "$DRY_RUN" == false ]]; then
        if command -v update-desktop-database >/dev/null 2>&1; then
            update-desktop-database -q "$APPLICATIONS_DIR" 2>/dev/null || true
        fi
        DEFAULT_APPS_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
        if [[ "$APPLICATIONS_DIR" == "$DEFAULT_APPS_DIR" ]] && command -v kbuildsycoca6 >/dev/null 2>&1; then
            kbuildsycoca6 --noincremental >/dev/null 2>&1 || true
        fi
    fi
fi

if [[ "$INSTALL_AUTOSTART" == true ]]; then
    render_template \
        "$REPO_ROOT/host/desktop/linux-sidecar-tray.desktop.template" \
        "$AUTOSTART_DIR/linux-sidecar-tray.desktop" \
        "$TARGET_BIN"
fi

if [[ "$INSTALL_SUNSHINE_SCRIPTS" == true ]]; then
    if [[ "$DRY_RUN" == true ]]; then
        echo "[dry-run] install -m 0755 $REPO_ROOT/host/sunshine/start-virtual.sh $SUNSHINE_DIR/start-virtual.sh"
        echo "[dry-run] install -m 0755 $REPO_ROOT/host/sunshine/stop-virtual.sh $SUNSHINE_DIR/stop-virtual.sh"
    else
        mkdir -p "$SUNSHINE_DIR"
        install -m 0755 "$REPO_ROOT/host/sunshine/start-virtual.sh" "$SUNSHINE_DIR/start-virtual.sh"
        install -m 0755 "$REPO_ROOT/host/sunshine/stop-virtual.sh" "$SUNSHINE_DIR/stop-virtual.sh"
    fi

    CAPTURE_HINT="automatic"
    if [[ "$DRY_RUN" == false ]]; then
        CAPTURE_HINT="$(PYTHONPATH="$PKG_DST" python3 -c '
import pathlib, sys
from linux_sidecar.backends import create_backend
from linux_sidecar.config import load_config
b = create_backend(load_config(pathlib.Path(sys.argv[1])))
print(b.sunshine_capture_hint() if b else "automatic")
' "$TARGET_CONFIG" 2>/dev/null || echo "automatic")"
    fi

    cat <<EOF

Add the following to $SUNSHINE_DIR/sunshine.conf if not already configured:
  capture = $CAPTURE_HINT
  global_prep_cmd = [{"do": "$SUNSHINE_DIR/start-virtual.sh", "undo": "$SUNSHINE_DIR/stop-virtual.sh"}]
EOF
fi

echo "Host installation complete."
echo "Binary : $TARGET_BIN"
echo "Config : $TARGET_CONFIG"
