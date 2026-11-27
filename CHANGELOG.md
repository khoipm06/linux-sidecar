# Changelog

All notable changes to this project are documented in this file.

## [0.1.8] - 2026-11-27

### Added
- GTK3 Dashboard & Settings GUI (`linux-sidecar gui`, also accessible from the tray menu **"Open Dashboard & Settings..."** and desktop launcher) with live status/doctor view, display/layout controls, Sunshine auto-configuration, and interactive LAN client discovery.
- Client-side stream verification in `ssh-systemd` status checks using `ss -tunap`, current systemd invocation logs (`_SYSTEMD_INVOCATION_ID`), and DRM connector `enabled`/`dpms` state (`active (streaming, N sockets)` vs `active (disconnected)`).

## [0.1.7] - 2026-11-27

### Added
- `linux-sidecar discover [--json]` to scan the LAN for Sunshine mDNS hosts (`_nvstream._tcp`) and reachable SSH Linux clients (`ip neigh` + `_ssh._tcp`).
- `linux-sidecar setup [--auto] [--configure-sunshine]` to auto-detect the display backend, discover LAN clients, save `config.json`, and configure `sunshine.conf` (native or Flatpak).
- Automatic Sunshine host discovery via mDNS / `Moonlight.conf` in `scripts/install-client.sh` when `--host-address` is omitted.
- Live virtual output geometry reporting in `status`, Moonlight socket/error inspection (`active (streaming)` vs `active (disconnected)`), host-target drift detection, and Sunshine/sudoers/mDNS checks in `doctor`.
- Dynamic tray poll timer rescheduling when `poll_interval_sec` changes in `config.json`.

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
