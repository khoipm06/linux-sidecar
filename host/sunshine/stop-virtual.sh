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
    exit 0
fi

"$CLI_BIN" hook stop >/dev/null 2>&1 || true
exit 0
