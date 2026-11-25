# Changelog

All notable changes to this project are documented in this file.

## [0.1.6] - 2026-11-27

### Changed
- Standardized all CLI entrypoints, config paths, client sysfs state paths (`/run/linux-sidecar`), client config (`/etc/linux-sidecar-client.conf`), and sudoers drop-in (`/etc/sudoers.d/linux-sidecar-moonlight`) under `linux-sidecar`.
- Fixed refresh rate formatting in `start_screen` status messages (`<WxH>@<Hz>Hz`).

### Removed
- Removed `second-screen` / `second-screen-tray` aliases and legacy config/environment fallback paths.

## [0.1.5] - 2026-11-26

### Added
- `linux_sidecar` Python package (`pyproject.toml`, zero runtime Python dependencies) with `linux-sidecar` and `linux-sidecar-tray` CLI entrypoints.
- Pluggable display backend registry with automatic compositor and display-server detection: `kde-wayland` (`krfb-virtualmonitor` + `kscreen-doctor`), `hyprland` (`hyprctl` headless outputs), `sway` (`swaymsg create_output`), `x11` (`xrandr` + `cvt`), and `custom` command hooks.
- Client adapter layer supporting `manual` (connect via Moonlight on any device), `ssh-systemd` (headless Linux KMS/EGLFS kiosk), and `command` hooks.
- `linux-sidecar doctor [--json]` environment diagnostic command and `linux-sidecar hook {start,stop}` commands for Sunshine `global_prep_cmd`.
- System tray indicator supporting `AyatanaAppIndicator3` and `AppIndicator3`.
- Headless client power helpers (`screen-on`, `screen-off`) supporting `drm`, `backlight`, and `none` power-off modes, plus host/client installers and test suite.
