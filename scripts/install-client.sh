#!/usr/bin/env bash
set -euo pipefail
shopt -u patsub_replacement 2>/dev/null || true

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

ROOT_DIR="/"
HOST_ADDRESS=""
CLIENT_USER="${SUDO_USER:-$(id -un)}"
CLIENT_GROUP=""
CLIENT_UID=""
CLIENT_HOME=""
APP_NAME="Desktop"
TTY_NAME="tty1"
SERVICE_NAME="moonlight.service"
MOONLIGHT_BIN=""
SYSTEMCTL_BIN=""
DRM_CONNECTOR="auto"
BACKLIGHT_DEVICE="auto"
SCREEN_OFF_MODE="drm"
RESTORE_BRIGHTNESS="auto"
RESTORE_GETTY="true"
INSTALL_SUDOERS=false
ENABLE_BOOT_SCREEN_OFF=false
SCREEN_TOGGLE_ENABLED=true
SCREEN_TOGGLE_KEY="ctrl+alt+enter"
DISABLE_INPUT=false
FORCE_CONF=false
NO_SYSTEMCTL_RELOAD=false
NON_INTERACTIVE=false
DRY_RUN=false

usage() {
    cat <<'EOF'
Usage: install-client.sh [options]

Install Moonlight KMS/EGLFS kiosk service and screen power scripts on a headless Linux client.

Options:
  --root DIR                  Target root directory for staged/test installs (default: /)
  --host-address ADDR         Sunshine host IP address or hostname (required in non-interactive mode)
  --user USER                 Client Linux user running Moonlight (default: $SUDO_USER or current user)
  --group GROUP               Client Linux group (default: primary group of --user)
  --uid UID                   Client user UID for XDG_RUNTIME_DIR (default: id -u --user)
  --home DIR                  Client user home directory (default: resolved from passwd)
  --app-name NAME             Sunshine application name (default: Desktop)
  --tty NAME                  Virtual terminal name (default: tty1)
  --service-name UNIT         Systemd unit filename (default: moonlight.service)
  --moonlight-bin PATH        Path to moonlight binary (default: auto-detected or /usr/bin/moonlight)
  --drm-connector NAME        DRM connector name or 'auto' (default: auto)
  --backlight-device NAME     Backlight device name or 'auto' (default: auto)
  --screen-off-mode MODE      'drm', 'backlight', or 'none' (default: drm)
  --restore-brightness VAL    'auto', percent like '75%', or raw integer (default: auto)
  --restore-getty BOOL        'true' or 'false' (default: true)
  --install-sudoers           Install least-privilege /etc/sudoers.d/linux-sidecar-moonlight
  --enable-boot-screen-off    Power off internal panel once at boot via sidecar-screen.service
  --screen-toggle-key COMBO   Local panel toggle shortcut (default: ctrl+alt+enter)
  --no-screen-toggle          Disable local keyboard panel toggle daemon
  --disable-input             Isolate /dev/input and disable Qt EGLFS input (display-only kiosk)
  --force-conf                Overwrite existing /etc/linux-sidecar-client.conf
  --no-systemctl-reload       Skip systemctl daemon-reload / enable calls
  --non-interactive           Do not prompt for missing values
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

validate_safe_token() {
    local label="$1"
    local value="$2"
    local pattern="$3"
    if [[ ! "$value" =~ $pattern ]]; then
        echo "Error: Invalid $label '$value'." >&2
        exit 1
    fi
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --root) require_arg "$1" "$#"; ROOT_DIR="$2"; shift 2 ;;
        --host-address) require_arg "$1" "$#"; HOST_ADDRESS="$2"; shift 2 ;;
        --user) require_arg "$1" "$#"; CLIENT_USER="$2"; shift 2 ;;
        --group) require_arg "$1" "$#"; CLIENT_GROUP="$2"; shift 2 ;;
        --uid) require_arg "$1" "$#"; CLIENT_UID="$2"; shift 2 ;;
        --home) require_arg "$1" "$#"; CLIENT_HOME="$2"; shift 2 ;;
        --app-name) require_arg "$1" "$#"; APP_NAME="$2"; shift 2 ;;
        --tty) require_arg "$1" "$#"; TTY_NAME="$2"; shift 2 ;;
        --service-name) require_arg "$1" "$#"; SERVICE_NAME="$2"; shift 2 ;;
        --moonlight-bin) require_arg "$1" "$#"; MOONLIGHT_BIN="$2"; shift 2 ;;
        --drm-connector) require_arg "$1" "$#"; DRM_CONNECTOR="$2"; shift 2 ;;
        --backlight-device) require_arg "$1" "$#"; BACKLIGHT_DEVICE="$2"; shift 2 ;;
        --screen-off-mode) require_arg "$1" "$#"; SCREEN_OFF_MODE="$2"; shift 2 ;;
        --restore-brightness) require_arg "$1" "$#"; RESTORE_BRIGHTNESS="$2"; shift 2 ;;
        --restore-getty) require_arg "$1" "$#"; RESTORE_GETTY="$2"; shift 2 ;;
        --install-sudoers) INSTALL_SUDOERS=true; shift ;;
        --enable-boot-screen-off) ENABLE_BOOT_SCREEN_OFF=true; shift ;;
        --screen-toggle-key) require_arg "$1" "$#"; SCREEN_TOGGLE_KEY="$2"; shift 2 ;;
        --no-screen-toggle) SCREEN_TOGGLE_ENABLED=false; shift ;;
        --disable-input) DISABLE_INPUT=true; shift ;;
        --force-conf) FORCE_CONF=true; shift ;;
        --no-systemctl-reload) NO_SYSTEMCTL_RELOAD=true; shift ;;
        --non-interactive) NON_INTERACTIVE=true; shift ;;
        --dry-run) DRY_RUN=true; shift ;;
        -h|--help) usage; exit 0 ;;
        *) echo "Unknown option: $1" >&2; usage >&2; exit 1 ;;
    esac
done

while [[ "$ROOT_DIR" == */ ]]; do
    ROOT_DIR="${ROOT_DIR%/}"
done

if [[ -z "$ROOT_DIR" && "$DRY_RUN" == false && "$(id -u)" -ne 0 ]]; then
    echo "Error: Run as root (e.g. via sudo) when installing to /." >&2
    exit 1
fi

if [[ "$SCREEN_OFF_MODE" != "drm" && "$SCREEN_OFF_MODE" != "backlight" && "$SCREEN_OFF_MODE" != "none" ]]; then
    echo "Error: --screen-off-mode must be 'drm', 'backlight', or 'none'." >&2
    exit 1
fi

if [[ "$RESTORE_GETTY" != "true" && "$RESTORE_GETTY" != "false" ]]; then
    echo "Error: --restore-getty must be 'true' or 'false'." >&2
    exit 1
fi

TTY_NAME="${TTY_NAME#/dev/}"
validate_safe_token "--tty" "$TTY_NAME" '^[A-Za-z0-9_][A-Za-z0-9._-]*$'
validate_safe_token "--service-name" "$SERVICE_NAME" '^[A-Za-z0-9_][A-Za-z0-9@._-]*\.service$'
validate_safe_token "--user" "$CLIENT_USER" '^[A-Za-z0-9_][A-Za-z0-9._-]*$'
validate_safe_token "--drm-connector" "$DRM_CONNECTOR" '^[A-Za-z0-9_][A-Za-z0-9._-]*$'
validate_safe_token "--backlight-device" "$BACKLIGHT_DEVICE" '^[A-Za-z0-9_][A-Za-z0-9._-]*$'
validate_safe_token "--restore-brightness" "$RESTORE_BRIGHTNESS" '^(auto|[0-9]+%?)$'
validate_safe_token "--screen-toggle-key" "$SCREEN_TOGGLE_KEY" '^[A-Za-z0-9_]+(\+[A-Za-z0-9_]+)+$'

if [[ -z "$ROOT_DIR" && "$DRY_RUN" == false ]] && ! command -v python3 >/dev/null 2>&1; then
    echo "Error: python3 is required for /usr/local/bin/sidecar-screen." >&2
    exit 1
fi

if [[ "$APP_NAME" == *$'\n'* || "$APP_NAME" == *'"'* || "$APP_NAME" == *$'\\'* ]]; then
    echo "Error: --app-name must not contain newlines, quotes, or backslashes." >&2
    exit 1
fi

if [[ -z "$CLIENT_GROUP" ]]; then
    CLIENT_GROUP="$(id -gn "$CLIENT_USER" 2>/dev/null || echo "$CLIENT_USER")"
fi
validate_safe_token "--group" "$CLIENT_GROUP" '^[A-Za-z0-9_][A-Za-z0-9._-]*$'

if [[ -z "$CLIENT_UID" ]]; then
    CLIENT_UID="$(id -u "$CLIENT_USER" 2>/dev/null || echo 1000)"
fi
validate_safe_token "--uid" "$CLIENT_UID" '^[0-9]+$'

if [[ -z "$CLIENT_HOME" ]]; then
    CLIENT_HOME="$(getent passwd "$CLIENT_USER" 2>/dev/null | cut -d: -f6 || true)"
    [[ -z "$CLIENT_HOME" ]] && CLIENT_HOME="/home/$CLIENT_USER"
fi
if [[ "$CLIENT_HOME" == *$'\n'* ]]; then
    echo "Error: Invalid --home path." >&2
    exit 1
fi

if [[ -z "$HOST_ADDRESS" ]] && command -v avahi-browse >/dev/null 2>&1; then
    HOST_ADDRESS="$(avahi-browse -r -t -p _nvstream._tcp 2>/dev/null | awk -F';' '$1 == "=" && $4 != "" { print $4; exit }' || true)"
fi

if [[ -z "$HOST_ADDRESS" ]]; then
    ML_CONF="${CLIENT_HOME}/.config/Moonlight Game Streaming Project/Moonlight.conf"
    if [[ -r "$ML_CONF" ]]; then
        HOST_ADDRESS="$(awk -F'=' '/^[0-9]+\\hostname=/ { print $2; exit }' "$ML_CONF" 2>/dev/null | tr -d '\r' || true)"
    fi
fi

if [[ -z "$HOST_ADDRESS" && "$NON_INTERACTIVE" == false && -t 0 ]]; then
    read -r -p "Sunshine host name or IP address: " HOST_ADDRESS
fi

if [[ -z "$HOST_ADDRESS" ]]; then
    echo "Error: --host-address is required (or could not be auto-discovered via mDNS/Moonlight.conf)." >&2
    exit 1
fi

validate_safe_token "--host-address" "$HOST_ADDRESS" '^[][A-Za-z0-9._:-]+$'
if [[ "$HOST_ADDRESS" == -* ]]; then
    echo "Error: Invalid --host-address '$HOST_ADDRESS'." >&2
    exit 1
fi

if [[ -z "$MOONLIGHT_BIN" ]]; then
    MOONLIGHT_BIN="$(command -v moonlight || command -v moonlight-qt || echo /usr/bin/moonlight)"
fi
if [[ "$MOONLIGHT_BIN" == *$'\n'* ]]; then
    echo "Error: Invalid --moonlight-bin path." >&2
    exit 1
fi
if [[ -z "$SYSTEMCTL_BIN" ]]; then
    if [[ -x /usr/bin/systemctl ]]; then
        SYSTEMCTL_BIN="/usr/bin/systemctl"
    else
        SYSTEMCTL_BIN="$(command -v systemctl || echo /usr/bin/systemctl)"
    fi
fi

write_file() {
    local dst="$1"
    local mode="$2"
    local content="$3"
    if [[ "$DRY_RUN" == true ]]; then
        echo "[dry-run] write ($mode) $dst"
        return 0
    fi
    mkdir -p "$(dirname "$dst")"
    printf '%s\n' "$content" > "$dst"
    chmod "$mode" "$dst"
}

install_script() {
    local src="$1"
    local dst="$2"
    if [[ "$DRY_RUN" == true ]]; then
        echo "[dry-run] install -m 0755 $src $dst"
        return 0
    fi
    mkdir -p "$(dirname "$dst")"
    install -m 0755 "$src" "$dst"
}

install_script "$REPO_ROOT/client/sidecar-screen" "$ROOT_DIR/usr/local/bin/sidecar-screen"

CONF_DST="$ROOT_DIR/etc/linux-sidecar-client.conf"
if [[ "$FORCE_CONF" == true || ! -e "$CONF_DST" ]]; then
    CONF_CONTENT="$(cat <<EOF
# /etc/linux-sidecar-client.conf
DRM_CONNECTOR="$DRM_CONNECTOR"
BACKLIGHT_DEVICE="$BACKLIGHT_DEVICE"
SCREEN_OFF_MODE="$SCREEN_OFF_MODE"
RESTORE_BRIGHTNESS="$RESTORE_BRIGHTNESS"
TTY_DEVICE="/dev/$TTY_NAME"
RESTORE_GETTY="$RESTORE_GETTY"
BOOT_SCREEN_OFF="$ENABLE_BOOT_SCREEN_OFF"
SCREEN_TOGGLE_ENABLED="$SCREEN_TOGGLE_ENABLED"
SCREEN_TOGGLE_KEY="$SCREEN_TOGGLE_KEY"
SCREEN_TOGGLE_DEBOUNCE="2.0"
STREAM_SERVICE="$SERVICE_NAME"
STREAM_STOP_PANEL="off"
EOF
)"
    write_file "$CONF_DST" 0644 "$CONF_CONTENT"
fi

SUPPLEMENTARY_GROUPS="video render input"
INPUT_ISOLATION_LINES=""
if [[ "$DISABLE_INPUT" == true ]]; then
    SUPPLEMENTARY_GROUPS="video render"
    INPUT_ISOLATION_LINES=$'\nEnvironment=QT_QPA_EGLFS_DISABLE_INPUT=1\nInaccessiblePaths=-/dev/input'
fi

UNIT_CONTENT="$(cat "$REPO_ROOT/client/moonlight.service.template")"
UNIT_CONTENT="${UNIT_CONTENT//\{\{TTY_NAME\}\}/$TTY_NAME}"
UNIT_CONTENT="${UNIT_CONTENT//\{\{SERVICE_NAME\}\}/$SERVICE_NAME}"
UNIT_CONTENT="${UNIT_CONTENT//\{\{CLIENT_USER\}\}/$CLIENT_USER}"
UNIT_CONTENT="${UNIT_CONTENT//\{\{CLIENT_GROUP\}\}/$CLIENT_GROUP}"
UNIT_CONTENT="${UNIT_CONTENT//\{\{SUPPLEMENTARY_GROUPS\}\}/$SUPPLEMENTARY_GROUPS}"
UNIT_CONTENT="${UNIT_CONTENT//\{\{CLIENT_HOME\}\}/$CLIENT_HOME}"
UNIT_CONTENT="${UNIT_CONTENT//\{\{CLIENT_UID\}\}/$CLIENT_UID}"
UNIT_CONTENT="${UNIT_CONTENT//\{\{INPUT_ISOLATION_LINES\}\}/$INPUT_ISOLATION_LINES}"
UNIT_CONTENT="${UNIT_CONTENT//\{\{MOONLIGHT_BIN\}\}/$MOONLIGHT_BIN}"
UNIT_CONTENT="${UNIT_CONTENT//\{\{HOST_ADDRESS\}\}/$HOST_ADDRESS}"
UNIT_CONTENT="${UNIT_CONTENT//\{\{APP_NAME\}\}/$APP_NAME}"
write_file "$ROOT_DIR/etc/systemd/system/$SERVICE_NAME" 0644 "$UNIT_CONTENT"

INSTALL_SCREEN_SERVICE=false
if [[ "$ENABLE_BOOT_SCREEN_OFF" == true || "$SCREEN_TOGGLE_ENABLED" == true ]]; then
    INSTALL_SCREEN_SERVICE=true
    SCREEN_UNIT="$(cat "$REPO_ROOT/client/sidecar-screen.service.template")"
    write_file "$ROOT_DIR/etc/systemd/system/sidecar-screen.service" 0644 "$SCREEN_UNIT"
fi

if [[ "$INSTALL_SUDOERS" == true ]]; then
    SUDOERS_CONTENT="$(cat "$REPO_ROOT/client/sudoers.template")"
    SUDOERS_CONTENT="${SUDOERS_CONTENT//\{\{CLIENT_USER\}\}/$CLIENT_USER}"
    SUDOERS_CONTENT="${SUDOERS_CONTENT//\{\{SYSTEMCTL_BIN\}\}/$SYSTEMCTL_BIN}"
    SUDOERS_CONTENT="${SUDOERS_CONTENT//\{\{SERVICE_NAME\}\}/$SERVICE_NAME}"
    SUDOERS_DST="$ROOT_DIR/etc/sudoers.d/linux-sidecar-moonlight"

    if [[ "$DRY_RUN" == true ]]; then
        echo "[dry-run] validate and write (0440) $SUDOERS_DST"
    else
        VISUDO_BIN="$(command -v visudo || true)"
        if [[ -z "$VISUDO_BIN" ]]; then
            for candidate in /usr/sbin/visudo /sbin/visudo; do
                if [[ -x "$candidate" ]]; then
                    VISUDO_BIN="$candidate"
                    break
                fi
            done
        fi

        TMP_SUDOERS="$(mktemp)"
        trap 'rm -f "$TMP_SUDOERS"' EXIT
        printf '%s\n' "$SUDOERS_CONTENT" > "$TMP_SUDOERS"
        chmod 0440 "$TMP_SUDOERS"
        if [[ -n "$VISUDO_BIN" ]]; then
            if ! "$VISUDO_BIN" -cf "$TMP_SUDOERS" >/dev/null; then
                echo "Error: Generated sudoers rule failed visudo validation; refusing to install." >&2
                exit 1
            fi
        fi
        mkdir -p "$(dirname "$SUDOERS_DST")"
        install -m 0440 "$TMP_SUDOERS" "$SUDOERS_DST"
        rm -f "$TMP_SUDOERS"
        trap - EXIT
    fi
fi

if [[ -z "$ROOT_DIR" && "$NO_SYSTEMCTL_RELOAD" == false && "$DRY_RUN" == false ]]; then
    systemctl daemon-reload
    if command -v loginctl >/dev/null 2>&1; then
        loginctl enable-linger "$CLIENT_USER" 2>/dev/null || true
    fi
    if [[ "$INSTALL_SCREEN_SERVICE" == true ]]; then
        if [[ "$SCREEN_TOGGLE_ENABLED" == true ]]; then
            systemctl enable --now sidecar-screen.service
        else
            systemctl enable sidecar-screen.service
        fi
    fi
fi

echo "Client installation complete."
echo "Unit   : $ROOT_DIR/etc/systemd/system/$SERVICE_NAME"
echo "Config : $CONF_DST"
