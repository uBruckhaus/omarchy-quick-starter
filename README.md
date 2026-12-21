# Quick Starter (Omarchy Bar Widget)

A friendly, two-column workspace & app quick starter for the Omarchy bar. Designed for beginners and power users alike: pick or define a workspace on the left, click any app on the right, save named presets, optionally autostart a preset on reboot, and launch everything in one click.

## Features

- **First-start Welcome Guide**: 3-step visual onboarding on first launch (reopen anytime via `?`).
- **Two-Column Builder**:
  - **Column 1 — Workspace**: Pick an existing Hyprland workspace (`1..6` + live workspaces) or define your own custom workspace name.
  - **Column 2 — Pick App**: Search installed desktop applications and click once to pair them with the selected workspace.
- **Named Starter Presets**: Create, switch, rename, and delete named setups (e.g. *Morning Work*, *Coding*, *Gaming*).
- **Autostart on Reboot (with Readiness Wait)**: Toggle reboot/login autostart for your chosen preset (writes an XDG autostart `.desktop` entry). On login/reboot, `--start-config` waits up to 30s for Hyprland, network connectivity, PipeWire/PulseAudio, and BlueZ (when enabled) before launching apps so web apps do not fail with missing network connections, updating an in-place desktop notification while waiting (`--no-wait` skips the wait).
- **Clear All (with 5s Undo), Open Apps Dropdown & Start All**: Safely clear your list, inspect and gracefully close all or individual open Hyprland windows across workspaces via **Open Apps (N)**, or launch every paired app directly onto its assigned workspace.
- **Queue Sorting & Stay-Open / Skip-Running Settings**: Sort the **Ready to Start** queue by workspace or app name, configure whether Quick Starter stays open after starting or closing apps, and skip apps already running on their target workspace (enabled by default).
- **Theme & Glass Reflection**: Follows your active Omarchy theme colors (`Commons.Color`) and optional Theme Manager popup transparency/glass style (`PopupGlass.qml`).
- **Bar Quick Action**: Left-click the bar chip to open the panel; right-click to immediately run **Start All** for the active preset.

## Install & Removal

Install via the **Omarchy Plugin Marketplace** (or clone into `~/.config/omarchy/plugins/ubruckhaus.quick-starter` and enable `ubruckhaus.quick-starter` in your bar).

To remove: disable **Quick Starter** in Bar settings, delete `~/.config/omarchy/plugins/ubruckhaus.quick-starter`, and optionally remove `~/.local/share/omarchy-quick-starter/` and `~/.config/autostart/ubruckhaus.quick-starter-autolaunch.desktop`.

## Capabilities

- `autostart`: Writes/removes `~/.config/autostart/ubruckhaus.quick-starter-autolaunch.desktop` only when the user explicitly toggles **Autostart on reboot** for a preset (atomic owner-checked write, verifies plugin ownership marker, never follows symlinks or modifies unrelated files).
- `hyprctl`: Queries live workspaces (`hyprctl workspaces -j`), spawns paired apps onto their target workspaces (`hyprctl dispatch exec`), and lists/closes open client windows (`hyprctl clients -j` + `hyprctl dispatch closewindow`) when the user opens **Open Apps** or clicks **Close All** / per-window close.
- `service-management` (read-only): During `--start-config` autostart only, `scripts/quick-starter.py` (`_is_unit_enabled`, `check_network_ready`, `check_bluetooth_ready`, `_notify_autostart_status`) runs read-only `systemctl is-enabled` on a fixed allowlist (`NetworkManager.service`, `bluetooth.service`, user `pipewire`/`pulseaudio` sockets), `nmcli -t -f STATE,CONNECTIVITY general`, `busctl --system status org.bluez`, and sanitized `notify-send` status updates. It never starts, stops, enables, or modifies any system service and makes no outbound network requests.

## Languages and settings

Built-in translations for 8 languages: English (`en`), German (`de`), French (`fr`), Spanish (`es`), Italian (`it`), Portuguese (`pt`), Dutch (`nl`), and Polish (`pl`).
Defaults to your system language (`LC_ALL` / `LC_MESSAGES` / `LANG`), and can be overridden in the panel's **Settings** (`⚙`) along with card corner styles and reboot autostart.

## License

MIT
