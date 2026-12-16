# linux-sidecar

[![CI](https://github.com/khoipm06/linux-sidecar/actions/workflows/ci.yml/badge.svg)](https://github.com/khoipm06/linux-sidecar/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](pyproject.toml)
[![Platform: Linux](https://img.shields.io/badge/platform-Linux%20(KDE%20Wayland%20%7C%20Experimental%20wlroots%2FX11)-lightgrey.svg)](#supported-environments--scope-limits)

Manage a **virtual extended display on Linux** over [Sunshine](https://github.com/LizardByte/Sunshine) and [Moonlight](https://github.com/moonlight-stream) — built primarily for **KDE Plasma 6 Wayland** hosts, with experimental backends for Hyprland, Sway, X11, and custom shell hooks.

- **On-demand virtual monitor:** Spawns and positions a virtual output (`right`, `left`, `above`, `below`) with HiDPI scaling and rotation math, then removes it and normalizes physical coordinates on disconnect.
- **Moonlight client orchestration:** Use `manual` mode with standard Moonlight apps (iPadOS, Android, Windows, macOS, Desktop Linux) or `ssh-systemd` mode to control a dedicated headless Linux KMS/EGLFS kiosk over SSH.
- **Display-only input blocking:** Optional `disable_client_input` mode disables keyboard, mouse, and gamepad input in Sunshine (and can isolate `/dev/input` on headless Linux clients) when using the client strictly as a passive monitor.
- **Zero Python dependencies:** Stdlib-only CLI and controller; optional GTK3 dashboard GUI and system tray (`AyatanaAppIndicator3` or `AppIndicator3`).

---

## Supported Environments & Scope Limits

### Host (Linux Desktop / Workstation)

| Display Server / Compositor | Virtual Monitor Mechanism | Layout Tool | Sunshine `capture` | Verification Level |
|---|---|---|---|---|
| **KDE Plasma 6 Wayland** | `krfb-virtualmonitor` (`systemd-run --user`) | `kscreen-doctor` | `kwin` | **Verified on hardware** |
| **Hyprland** | `hyprctl output create headless` | `hyprctl keyword monitor` | `wlr` | Experimental (mock-tested only) |
| **Sway (wlroots)** | `swaymsg create_output` | `swaymsg output ...` | `wlr` | Experimental (mock-tested only) |
| **X11 / Xorg** *(requires pre-configured virtual/dummy driver)* | `xrandr` + `cvt` on `VIRTUAL*` / dummy output | `xrandr` | `x11` | Experimental (mock-tested only) |
| **Custom hooks** *(VKMS, scripts)* | User hook (`backend_create_cmd`) | User hook | `automatic` | Experimental (mock-tested only) |

### Explicit Limitations (Out of Scope Natively)

- **GNOME Wayland (Mutter), COSMIC, Niri, River, Wayfire, labwc:** No built-in virtual monitor backend; requires external tooling via `display_backend = "custom"`.
- **X11 virtual output creation:** The `x11` backend does not install or load a dummy display driver automatically; your Xorg session must already expose a `VIRTUAL*` or dummy connector (`xf86-video-dummy`, Intel `VirtualHeads`, `EVDI`, or `vkms`).
- **Systemd requirement:** `kde-wayland` uses `systemd-run --user` / `systemctl --user`, and `ssh-systemd` requires `systemd` on the client. Non-systemd setups must use `custom` / `command` hooks or `manual` client mode.
- **Network & Sunshine prerequisites:** Requires a working Sunshine installation with a capture backend matching your desktop, and LAN/VPN reachability between host and client.

### Client (Receiving Device)

| Client Mode | Target Devices | How It Works | Verification Level |
|---|---|---|---|
| **`manual`** *(default)* | Devices running a Moonlight client (iPadOS, Android, Steam Deck, Windows, macOS, Desktop Linux) | Host starts virtual display + Sunshine; open Moonlight on the client and connect. | **Supported** |
| **`ssh-systemd`** *(optional)* | Headless Linux laptop / mini-PC / SBC with `systemd` + `moonlight-qt` | Host triggers `systemctl start/stop` over SSH; Moonlight runs on KMS/DRM (`eglfs`) without X11/Wayland, and powers off the panel when idle. | **Verified on hardware** |
| **`command`** *(optional)* | Non-systemd Linux, ADB, Wake-on-LAN | Runs user-configured shell hooks for `start`, `stop`, and `status`. | Experimental (mock-tested only) |

---

## Architecture

```mermaid
flowchart LR
    subgraph Host ["Linux Host"]
        CLI["linux-sidecar\n(CLI / Tray / Doctor)"]
        BE["Display Backend\n(KDE / Hyprland / Sway / X11 / Custom)"]
        SUN["Sunshine Server"]
        CLI --> BE
        CLI --> SUN
    end

    subgraph Client ["Client Device"]
        ANY["Manual Mode\nMoonlight on iPad / Android / PC"]
        KIOSK["Headless Kiosk Mode (Optional)\nMoonlight EGLFS + sidecar-screen"]
    end

    SUN -- "Low-latency LAN / VPN stream" --> ANY
    SUN -- "Low-latency LAN / VPN stream" --> KIOSK
    CLI -. "SSH (optional ssh-systemd mode)" .-> KIOSK
```

---

## Quick Start

### 1. Install on the Linux Host

Choose **one** installation method:

**Option A — `uv` or `pipx`:**
```bash
uv tool install git+https://github.com/khoipm06/linux-sidecar.git
# or: pipx install git+https://github.com/khoipm06/linux-sidecar.git
```

**Option B — Local installer (copies package to `~/.local/share/linux-sidecar`, adds launchers and optional tray autostart):**
```bash
git clone https://github.com/khoipm06/linux-sidecar.git
cd linux-sidecar
./scripts/install-host.sh
```

Ensure `~/.local/bin` is in your `$PATH`.

### 2. Verify Host Prerequisites & Auto-Setup

Run the built-in diagnostic check and automatic setup:

```bash
linux-sidecar doctor
linux-sidecar setup --auto --configure-sunshine
```

`linux-sidecar setup` auto-detects your display backend, scans the LAN (`ip neigh` + mDNS `_ssh._tcp`) for SSH Linux clients (falling back to `manual` mode for tablets/PCs), and optionally configures `sunshine.conf` (native or Flatpak). You can also scan devices anytime with `linux-sidecar discover`.

Install missing system tools for your desktop if reported:
- **Sunshine:** Native package or Flatpak (configured to stream the virtual monitor).
- **KDE Plasma Wayland:** `krfb` (`krfb-virtualmonitor`) and `kscreen` (`kscreen-doctor`).
- **Hyprland / Sway:** `hyprctl` or `swaymsg` (bundled with the compositor).
- **X11:** `xrandr` and `cvt`, plus a virtual/dummy output (`xf86-video-dummy` or kernel `vkms`).
- **System tray (optional):** `python3-gobject`, GTK 3, `libayatana-appindicator3` (Debian/Ubuntu) or `libappindicator-gtk3` (Fedora/Arch), and `libnotify` (`notify-send`).

### 3. Configure Sunshine

Open the Sunshine Web UI (`https://localhost:47990`) or edit `~/.config/sunshine/sunshine.conf`. Set `capture` to the value recommended by `linux-sidecar doctor` (e.g. `kwin`, `wlr`, `x11`, or `automatic`).

To create and remove the virtual monitor automatically whenever *any* Moonlight client connects or disconnects (even without running `linux-sidecar on` first), register Sunshine's `global_prep_cmd`:

```bash
./scripts/install-host.sh --install-sunshine-scripts --non-interactive
```

```ini
# ~/.config/sunshine/sunshine.conf
capture = <value from linux-sidecar doctor>
global_prep_cmd = [{"do": "~/.config/sunshine/start-virtual.sh", "undo": "~/.config/sunshine/stop-virtual.sh"}]
```

### 4. Choose Your Client Setup

#### Path A: Standard Moonlight Client (`manual` mode — default)
1. Run `linux-sidecar on` (or click **Turn On Extended Display** in the system tray).
2. Open **Moonlight** on your tablet, phone, handheld, or secondary PC, pair with the host once, and launch **Desktop**.
3. Run `linux-sidecar off` when finished.

#### Path B: Dedicated headless Linux kiosk (`ssh-systemd` mode, optional)
Turn a spare Linux laptop or mini-PC into a display-only wireless monitor without a desktop environment.

On the client machine (requires `moonlight-qt`, `python3`, `openssh`, `kbd`, `sudo`, and hardware video decode drivers):

```bash
sudo ./scripts/install-client.sh \
  --host-address my-workstation \
  --user alice \
  --app-name Desktop \
  --screen-off-mode drm \
  --disable-input \
  --install-sudoers
```

- Pass the Sunshine host computer name (resolved via mDNS even if DHCP IPs change) or a static IP. If `--host-address` is omitted, `install-client.sh` tries to discover it from `_nvstream._tcp` mDNS or `Moonlight.conf`.
- Pass `--disable-input` to drop the `input` group, set `QT_QPA_EGLFS_DISABLE_INPUT=1`, and isolate `/dev/input` (`InaccessiblePaths=-/dev/input`) on `moonlight.service` for display-only use.
- The installer places `/usr/local/bin/sidecar-screen` and enables `sidecar-screen.service` by default so you can toggle local panel power anytime with `Ctrl+Alt+Enter` (configurable via `--screen-toggle-key COMBO`, or disabled via `--no-screen-toggle`).
- Add `--enable-boot-screen-off` to power off the panel once on boot through `sidecar-screen.service` (`BOOT_SCREEN_OFF="true"`).
- On live installs (`--root /`), `install-client.sh` runs `loginctl enable-linger <user>` so `/run/user/<uid>` (`XDG_RUNTIME_DIR`) and user audio services persist after SSH exits.
- Pair once from the client (`moonlight pair 192.168.1.10`) and authorize key-based SSH from the host (`ssh-copy-id alice@192.168.1.50`).
- Configure the host to control it:
  ```bash
  linux-sidecar init --client-mode ssh-systemd --client-host 192.168.1.50 --client-user alice
  ```

---

## Usage

```bash
linux-sidecar on                 # Ensure Sunshine is up, create virtual monitor, start client
linux-sidecar off                # Stop client, remove virtual monitor, normalize layout
linux-sidecar toggle             # Toggle extended display state
linux-sidecar panel status       # Inspect or control client DRM/backlight independently (on|off|toggle|status)
linux-sidecar status             # Show live host outputs, stream socket state, and client state
linux-sidecar doctor             # Check OS, compositor, Sunshine config/pairing, sudoers, mDNS
linux-sidecar discover           # Scan LAN for Sunshine hosts and reachable SSH clients
linux-sidecar setup              # Auto-detect backend, scan clients, and configure Sunshine
linux-sidecar config             # Print config path and current JSON (--edit to open)
linux-sidecar init               # Run setup wizard or update specific config flags
linux-sidecar gui                # Open GTK3 dashboard and settings window
linux-sidecar tray               # Launch GTK3 system tray indicator (or linux-sidecar-tray)
```

---

## Configuration Reference

Stored at `$XDG_CONFIG_HOME/linux-sidecar/config.json` (override with `--config PATH` or `LINUX_SIDECAR_CONFIG`):

| Key | Default | Description |
|---|---|---|
| `host_name` | `""` | Display label for host; defaults to system hostname |
| `display_backend` | `"auto"` | `auto`, `kde-wayland`, `hyprland`, `sway`, `x11`, or `custom` |
| `resolution` | `"1920x1080"` | Virtual display resolution (`WIDTHxHEIGHT`) |
| `refresh_rate` | `60` | Target refresh rate in Hz |
| `scale` | `1.0` | Virtual display DPR scale factor |
| `position` | `"right"` | Placement relative to physical displays: `right`, `left`, `above`, `below` |
| `virtual_monitor_id` | `"1"` | Numeric/ID suffix for virtual connector (`Virtual-1`, `HEADLESS-1`) |
| `virtual_output_name` | `""` | Explicit virtual output name override |
| `virtual_unit_name` | `"krfb-virtualmonitor.service"` | Transient systemd user unit name (`kde-wayland` backend) |
| `x11_output_name` | `""` | Explicit XRandR output name for `x11` backend |
| `backend_create_cmd` | `""` | Shell command to create virtual output (`custom` backend) |
| `backend_destroy_cmd` | `""` | Shell command to remove virtual output (`custom` backend) |
| `sunshine_service` | `"auto"` | Host Sunshine user unit, `"auto"`, or `"none"` |
| `client_mode` | `"manual"` | `manual`, `ssh-systemd`, or `command` |
| `client_name` | `"Remote Display"` | Display label for client |
| `client_host` | `""` | Client IP or hostname (`ssh-systemd` mode) |
| `client_user` | `""` | Client SSH username; defaults to current user |
| `client_port` | `22` | Client SSH port |
| `ssh_identity_file` | `""` | Optional SSH private key path (`-i`) |
| `ssh_timeout_sec` | `3` | SSH `ConnectTimeout` in seconds |
| `use_sudo` | `true` | Prefix remote `systemctl` commands with `sudo -n` |
| `client_service` | `"moonlight.service"` | Systemd unit managed on the client |
| `client_backlight` | `"auto"` | Backlight sysfs directory name under `/sys/class/backlight/` or `"auto"` |
| `client_start_cmd` | `""` | Shell command to start client (`command` mode) |
| `client_stop_cmd` | `""` | Shell command to stop client (`command` mode) |
| `client_status_cmd` | `""` | Shell command returning exit `0` when client is active (`command` mode) |
| `disable_client_input` | `false` | Disable keyboard, mouse, and gamepad input from clients in `sunshine.conf` (display-only mode) |
| `poll_interval_sec` | `30` | Tray status poll interval in seconds (`0` disables periodic polling) |

---

## Headless client display power and local hotkey toggle

Local panel power is managed by a single command (`/usr/local/bin/sidecar-screen`) and a single unit (`sidecar-screen.service`), kept independent from `moonlight.service` and the host stream. Pressing the local shortcut toggles DRM, framebuffer blanking, and backlight power without inspecting, starting, or stopping `moonlight.service`.

CLI commands on the client:

```bash
sidecar-screen on      # Restore DRM connector, unblank framebuffer if CRTC stayed disabled, restore backlight
sidecar-screen off     # Save current brightness, power off panel per SCREEN_OFF_MODE
sidecar-screen toggle  # Switch panel state between off and on
sidecar-screen status  # Print connector, DRM enabled, and backlight power state
sidecar-screen watch   # Run the evdev shortcut listener (and one-shot boot screen-off if configured)
```

Two kernel mechanisms control whether the console stays dark or wakes on a keypress:

1. Kernel VT console blanking (`consoleblank`): Linux blanks idle virtual consoles after `/sys/module/kernel/parameters/consoleblank` seconds (often `600` or `900`). Pressing any key runs `unblank_screen()`, restoring DPMS and setting `bl_power=0`.
2. Panel power mode (`SCREEN_OFF_MODE` in `/etc/linux-sidecar-client.conf`):
   - `drm` (default): writes `off` to `/sys/class/drm/<connector>/status` and `4` to `bl_power`. Ordinary keypresses leave the panel off. `sidecar-screen on` writes `detect`, cycles `/sys/class/graphics/fb*/blank` (`4` then `0`) when the connector stays disabled, and sets `bl_power=0`.
   - `backlight`: writes `4` to `bl_power` only, keeping local TTY wake on any keypress. Set a shorter `consoleblank=60` kernel parameter in your bootloader if you want faster idle blanking.
   - `none`: leaves DRM and backlight sysfs files untouched (for external monitors or TVs that sleep on signal loss).

When `SCREEN_TOGGLE_ENABLED="true"` (default), `sidecar-screen.service` watches `/dev/input` keyboard devices and toggles panel power on `SCREEN_TOGGLE_KEY` (default `ctrl+alt+enter`, accepting left or right modifiers with a 2.0 second debounce). If `BOOT_SCREEN_OFF="true"`, the service powers off the panel once per boot (tracked in `/run/linux-sidecar/boot_screen_off_done`) so later service restarts do not blank an active screen.

---

## Troubleshooting

- **`linux-sidecar doctor` reports missing tools or unsupported backend:** Install the required compositor tool or switch to `display_backend = "custom"` with your own virtual display script (for example `vkms` or a Mutter screencast helper).
- **`sudo: a password is required` in `ssh-systemd` mode:** Run `install-client.sh --install-sudoers` on the client, or set `"use_sudo": false` if connecting as root.
- **Moonlight logs `No connected display` on the client:** Inspect `/sys/class/drm/` on the client and set `DRM_CONNECTOR="<connector-name>"` in `/etc/linux-sidecar-client.conf` if auto-detection chooses an unused port.
- **Excessive SSH logs when the tray runs:** Set `"poll_interval_sec": 0` (manual refresh) or a higher interval in `config.json`.
- **Virtual monitor overlaps or shifts physical monitors:** Run `linux-sidecar off` to remove the virtual monitor and normalize physical display coordinates back to `(0, 0)`.

---

## Testing & Contributing

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

See [CONTRIBUTING.md](CONTRIBUTING.md) for guidelines on adding display backends or client adapters. Licensed under the [MIT License](LICENSE).
