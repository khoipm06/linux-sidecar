#!/usr/bin/env bash
set -euo pipefail

resolve_cli() {
    local candidate
    for candidate in \
        "$(command -v linux-sidecar 2>/dev/null || true)" \
        "$HOME/.local/bin/linux-sidecar" \
        "$(command -v second-screen 2>/dev/null || true)" \
        "$HOME/.local/bin/second-screen"; do
        if [[ -n "$candidate" && -x "$candidate" ]]; then
            printf '%s\n' "$candidate"
            return 0
        fi
    done
    return 1
}

CLI_BIN="$(resolve_cli || true)"
if [[ -z "$CLI_BIN" ]]; then
    echo "linux-sidecar CLI not found in PATH or ~/.local/bin." >&2
    exit 1
fi

ARGS=(hook start)
if [[ "${SUNSHINE_CLIENT_WIDTH:-}" =~ ^[1-9][0-9]*$ ]]; then
    ARGS+=(--width "$SUNSHINE_CLIENT_WIDTH")
fi
if [[ "${SUNSHINE_CLIENT_HEIGHT:-}" =~ ^[1-9][0-9]*$ ]]; then
    ARGS+=(--height "$SUNSHINE_CLIENT_HEIGHT")
fi
if [[ "${SUNSHINE_CLIENT_FPS:-}" =~ ^[1-9][0-9]*$ ]]; then
    ARGS+=(--fps "$SUNSHINE_CLIENT_FPS")
fi

exec "$CLI_BIN" "${ARGS[@]}"
