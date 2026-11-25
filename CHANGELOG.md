# Changelog

All notable changes to this project are documented in this file.

## [0.1.5] - 2026-11-26

### Added
- Universal `linux_sidecar` Python package (`pyproject.toml`, zero mandatory runtime dependencies) with `linux-sidecar`, `linux-sidecar-tray`, and legacy `second-screen` / `second-screen-tray` CLI entrypoints.
- Pluggable display backend registry with automatic compositor/display-server detection: `kde-wayland` (`krfb-virtualmonitor` + `kscreen-doctor`), `hyprland` (`hyprctl` headless outputs), `sway` (`swaymsg create_output`), `x11` (`xrandr` + `cvt`), and `custom` command hooks.
- Client adapter layer supporting `manual` (default for any Moonlight client device), `ssh-systemd` (headless Linux KMS/EGLFS kiosk), and `command` hooks.
- `linux-sidecar doctor [--json]` environment diagnostic command and `linux-sidecar hook {start,stop}` commands for Sunshine `global_prep_cmd`.
- Tray indicator support for both `AyatanaAppIndicator3` and `AppIndicator3`.
- `SCREEN_OFF_MODE="none"` option alongside `drm` and `backlight` in `client/screen-off` and `scripts/install-client.sh`.
- GitHub Actions CI workflow (`unittest`, `ruff`, `shellcheck`, installer smoke tests).
