# Changelog

All notable changes to this project are documented in this file.

## [0.2.1] - 2026-11-28

### Added
- PipeWire link-aware Sunshine capture detection (`detect_sunshine_captured_output()`) reporting the active `Sunshine Capture` output and mismatch warnings in `linux-sidecar status`, and automatically reconnecting managed clients in `linux-sidecar start` when Sunshine falls back to capturing a physical display.

### Fixed
- Restored contiguous physical display priorities (`1..N`) and cleared mirror replication (`mirror.none`) in `compute_layout()` and `KdeWaylandBackend.arrange()` so KDE display-mode switches cannot leave a virtual display as primary.
- Automatically re-enabled connected physical displays in `KdeWaylandBackend.arrange()` if the virtual output exits while all physical outputs are disabled.

## [0.2.0] - 2026-11-27

### Added
- Display-only input blocking (`disable_client_input` config key, `--disable-client-input` CLI/installer flag, GUI toggle, and `install-client.sh --disable-input`) configuring Sunshine (`keyboard`/`mouse`/`controller = disabled`) and isolating `/dev/input` plus `QT_QPA_EGLFS_DISABLE_INPUT=1` on headless Linux kiosks.
- Host desktop theme synchronization for GTK3 via `org.freedesktop.portal.Settings` (`color-scheme` and live `SettingChanged` updates) with automatic KDE Plasma `Breeze` theme resolution when `gtk-theme-name` is unset.
- Bundled 2D flat SVG icons (`linux-sidecar.svg` and `linux-sidecar-inactive.svg`) wired into desktop launchers, GTK3 window, system tray indicator, and `install-host.sh` (`--icons-dir`).

### Changed
- Redesigned the GUI Status & Diagnostics tab so Host and Client summaries sit side-by-side and the full `doctor` output renders immediately in a tall framed view without dragging or scrolling, and moved Sunshine input-policy restarts off the GTK3 main thread.
- Narrowed documentation and package metadata to state exact support boundaries (KDE Plasma 6 Wayland hardware-verified; Hyprland, Sway, X11, and custom hooks experimental; GNOME Wayland and other compositors out of scope natively).
- Made `save_config()` and `sunshine.conf` updates atomic using temporary files, `fsync`, and `os.replace()` to prevent concurrent tray or Sunshine reads from seeing partial writes.
- Updated `linux-sidecar hook start` to read `SUNSHINE_CLIENT_WIDTH`, `SUNSHINE_CLIENT_HEIGHT`, and `SUNSHINE_CLIENT_FPS` directly from environment variables instead of relying on shell expansion inside Sunshine `global_prep_cmd`.

### Fixed
- Fixed `configure_sunshine_conf()` appending duplicate `linux-sidecar hook start` entries into `global_prep_cmd` and duplicating repeated keys on subsequent runs.
- Fixed `ssh-systemd` status formatting reporting an active live stream as disconnected when earlier log lines in the same invocation contained a transient connection error.
- Fixed `HyprlandBackend.arrange()` and `SwayBackend.arrange()` dropping physical monitor refresh rate/transform or overwriting active virtual monitor resolution and refresh rate set via `hook start`.
- Fixed `KdeWaylandBackend.destroy_virtual()` reporting success when the virtual output remained present after stopping the unit, and `restart_sunshine_service()` reporting Sunshine as stopped when an unmanaged `sunshine` process was running outside systemd.
- Fixed `linux-sidecar setup` saving unvalidated configuration values, `linux-sidecar --config <path> init --disable-client-input` mutating host Sunshine config, and unescaped Pango markup, hardcoded error text colors, and unhandled I/O exceptions in the GTK3 GUI.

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
