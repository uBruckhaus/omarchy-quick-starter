#!/usr/bin/env python3
"""Quick Starter helper for Omarchy: workspace & app discovery, preset store, autostart, and safe launching."""

from __future__ import annotations

import copy
import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

STORE_DIR = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "omarchy-quick-starter"
STORE_FILE = STORE_DIR / "configs.json"
AUTOSTART_DIR = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "autostart"
AUTOSTART_FILE = AUTOSTART_DIR / "ubruckhaus.quick-starter-autolaunch.desktop"
AUTOSTART_MARKER = "# Managed by ubruckhaus.quick-starter"

MAX_DESKTOP_BYTES = 64 * 1024
MAX_STORE_BYTES = 256 * 1024
MAX_AUTOSTART_BYTES = 8 * 1024
WS_RE = re.compile(r"^[A-Za-z0-9 _-]{1,32}$")
ID_RE = re.compile(r"^[a-z0-9-]{1,64}$")
ADDR_RE = re.compile(r"^0x[0-9a-fA-F]{1,20}$")
FIELD_CODE_RE = re.compile(r"%[a-zA-Z]")


def clean_exec(raw: str) -> str:
    """Strip freedesktop Exec field codes (%f, %F, %u, %U, %i, %c, %k) safely."""
    placeholder = "\x00PCT\x00"
    s = raw.replace("%%", placeholder)
    s = FIELD_CODE_RE.sub("", s)
    s = s.replace(placeholder, "%")
    return " ".join(s.split())


def valid_workspace(ws: str) -> str | None:
    cleaned = ws.strip()
    if not cleaned or not WS_RE.match(cleaned):
        return None
    return cleaned


def _read_regular_limited(
    path: Path,
    limit: int = MAX_DESKTOP_BYTES,
    require_owner: bool = False,
) -> str | None:
    """Open a regular file non-blockingly without following symlinks, read bounded bytes, and always close."""
    flags = os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(path, flags)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > limit:
            return None
        if require_owner and st.st_uid != os.getuid():
            return None
        chunks: list[bytes] = []
        remaining = limit + 1
        while remaining > 0:
            chunk = os.read(fd, min(8192, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        raw = b"".join(chunks)
        if len(raw) > limit:
            return None
        return raw.decode("utf-8", errors="replace")
    except OSError:
        return None
    finally:
        os.close(fd)


def _ensure_private_owned_dir(directory: Path, mode: int = 0o700) -> bool:
    """Create directory if missing, or verify existing directory is not a symlink and is owned by current user."""
    try:
        st = os.lstat(directory)
    except FileNotFoundError:
        try:
            directory.mkdir(parents=True, exist_ok=True, mode=mode)
            st = os.lstat(directory)
        except OSError:
            return False
    except OSError:
        return False
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
        return False
    if st.st_uid != os.getuid():
        return False
    if stat.S_IMODE(st.st_mode) & 0o022:
        return False
    return True


def _is_legacy_plugin_autostart(raw: str) -> bool:
    """Recognize a v0.1.0 Quick Starter autostart entry written before AUTOSTART_MARKER existed."""
    has_name = False
    has_exec = False
    for line in raw.splitlines():
        s = line.strip()
        if s == "Name=Omarchy Quick Starter (Auto-launch)":
            has_name = True
        elif s.startswith("Exec=") and "quick-starter.py" in s and "--start-config " in s:
            has_exec = True
    return has_name and has_exec


def _inspect_autostart_entry(path: Path) -> str:
    """Return 'missing', 'owned', or 'foreign' for an autostart entry without following symlinks or blocking."""
    try:
        lst = os.lstat(path)
    except FileNotFoundError:
        return "missing"
    except OSError:
        return "foreign"
    if stat.S_ISLNK(lst.st_mode) or not stat.S_ISREG(lst.st_mode):
        return "foreign"
    if lst.st_uid != os.getuid():
        return "foreign"
    raw = _read_regular_limited(path, limit=MAX_AUTOSTART_BYTES, require_owner=True)
    if raw is None:
        return "foreign"
    if AUTOSTART_MARKER in raw.splitlines() or _is_legacy_plugin_autostart(raw):
        return "owned"
    return "foreign"


def parse_desktop_file(path: Path, desktop_id: str) -> dict | None:
    raw = _read_regular_limited(path, limit=MAX_DESKTOP_BYTES)
    if not raw or len(raw) > MAX_DESKTOP_BYTES:
        return None
    in_entry = False
    app_type = None
    name = None
    exec_cmd = None
    icon = None
    no_display = False
    hidden = False

    for raw_line in raw.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("[") and line.endswith("]"):
            in_entry = line == "[Desktop Entry]"
            continue
        if not in_entry or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if key == "Type":
            app_type = val
        elif key == "Name" and name is None:
            name = val
        elif key == "Exec" and exec_cmd is None:
            exec_cmd = clean_exec(val)
        elif key == "Icon" and icon is None:
            icon = val
        elif key == "NoDisplay":
            no_display = val.lower() == "true"
        elif key == "Hidden":
            hidden = val.lower() == "true"

    if app_type != "Application" or no_display or hidden or not name or not exec_cmd:
        return None
    # Reject control characters in untrusted .desktop metadata
    if any(ord(c) < 32 for c in name) or any(ord(c) < 32 for c in exec_cmd):
        return None
    return {
        "desktop_id": desktop_id,
        "name": name,
        "exec": exec_cmd,
        "icon": icon or "",
    }


def discover_apps() -> list[dict]:
    dirs: list[Path] = []
    data_home = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    dirs.append(data_home / "applications")
    dirs.append(Path.home() / ".local/share/flatpak/exports/share/applications")
    for p in (os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share").split(":"):
        if p:
            dirs.append(Path(p) / "applications")
    dirs.append(Path("/var/lib/flatpak/exports/share/applications"))

    seen_ids: set[str] = set()
    seen_names: set[str] = set()
    apps: list[dict] = []

    for d in dirs:
        if not d.is_dir():
            continue
        try:
            entries = list(d.iterdir())
        except OSError:
            continue
        for entry in entries:
            if entry.suffix != ".desktop":
                continue
            fid = entry.name
            if fid in seen_ids:
                continue
            seen_ids.add(fid)
            parsed = parse_desktop_file(entry, fid)
            if parsed and parsed["name"].lower() not in seen_names:
                seen_names.add(parsed["name"].lower())
                apps.append(parsed)

    apps.sort(key=lambda a: a["name"].lower())
    return apps


def list_workspaces(custom: list[str]) -> list[dict]:
    ws_list = [{"id": str(i), "label": f"Workspace {i}", "custom": False} for i in range(1, 7)]
    try:
        out = subprocess.run(
            ["hyprctl", "workspaces", "-j"],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
        if out.returncode == 0 and out.stdout:
            data = json.loads(out.stdout)
            if isinstance(data, list):
                for item in data:
                    wid = item.get("id")
                    if isinstance(wid, int) and wid > 0:
                        sid = str(wid)
                        if not any(w["id"] == sid for w in ws_list):
                            name = str(item.get("name") or sid)
                            ws_list.append(
                                {
                                    "id": sid,
                                    "label": f"Workspace {sid}" if name == sid else name,
                                    "custom": False,
                                }
                            )
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError):
        pass

    for c in custom:
        vc = valid_workspace(c)
        if vc and not any(w["id"].lower() == vc.lower() or w["label"].lower() == vc.lower() for w in ws_list):
            ws_list.append({"id": vc, "label": vc, "custom": True})
    return ws_list


def _default_store() -> dict:
    return {
        "seen_welcome": False,
        "active_config_id": "default",
        "autostart_config_id": None,
        "configs": [{"id": "default", "name": "My Workspace Setup", "pairs": []}],
        "custom_workspaces": [],
        "stay_open_on_start": True,
        "stay_open_on_close": True,
        "skip_running_on_start": True,
        "next_pair_id": 1,
    }


def load_store_checked(store_file: Path = STORE_FILE) -> tuple[dict, str | None]:
    """Load the preset store, distinguishing missing files from unreadable/oversized/corrupt ones."""
    try:
        os.lstat(store_file)
    except FileNotFoundError:
        return _default_store(), None
    except OSError:
        return _default_store(), "store_unreadable"

    raw = _read_regular_limited(store_file, limit=MAX_STORE_BYTES, require_owner=True)
    if raw is None:
        return _default_store(), "store_unreadable"
    try:
        data = json.loads(raw)
        if not isinstance(data, dict):
            return _default_store(), "store_unreadable"
    except json.JSONDecodeError:
        return _default_store(), "store_unreadable"

    configs = data.get("configs")
    if not isinstance(configs, list) or not configs:
        data["configs"] = _default_store()["configs"]
    active = data.get("active_config_id")
    if not any(isinstance(c, dict) and c.get("id") == active for c in data["configs"]):
        data["active_config_id"] = data["configs"][0]["id"]
    data.setdefault("seen_welcome", False)
    data.setdefault("autostart_config_id", None)
    data.setdefault("custom_workspaces", [])
    data.setdefault("stay_open_on_start", True)
    data.setdefault("stay_open_on_close", True)
    data.setdefault("skip_running_on_start", True)
    data.setdefault("next_pair_id", 1)
    return data, None


def load_store(store_file: Path = STORE_FILE) -> dict:
    data, _ = load_store_checked(store_file)
    return data


def _atomic_write_owned(target: Path, payload: str, prefix: str) -> bool:
    if not _ensure_private_owned_dir(target.parent, mode=0o700):
        return False
    try:
        fd, tmp_name = tempfile.mkstemp(dir=target.parent, prefix=prefix, suffix=".tmp")
    except OSError:
        return False
    fd_owned = True
    try:
        os.fchmod(fd, 0o600)
        fh = os.fdopen(fd, "w", encoding="utf-8")
        fd_owned = False
        with fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, target)
        return True
    except OSError:
        if fd_owned:
            try:
                os.close(fd)
            except OSError:
                pass
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        return False
    except BaseException:
        if fd_owned:
            try:
                os.close(fd)
            except OSError:
                pass
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def save_store(data: dict, store_file: Path = STORE_FILE) -> bool:
    payload = json.dumps(data, indent=2)
    if len(payload.encode("utf-8")) > MAX_STORE_BYTES:
        return False
    try:
        lst = os.lstat(store_file)
        if stat.S_ISLNK(lst.st_mode) or not stat.S_ISREG(lst.st_mode) or lst.st_uid != os.getuid():
            return False
        if lst.st_size > MAX_STORE_BYTES:
            return False
    except FileNotFoundError:
        pass
    except OSError:
        return False
    return _atomic_write_owned(store_file, payload, prefix=".configs.")


def sync_autostart(config_id: str | None, autostart_file: Path = AUTOSTART_FILE) -> bool:
    """Create, update, or remove only a verified plugin-owned autostart entry atomically."""
    if config_id is not None:
        if not ID_RE.match(config_id):
            return False
        if not _ensure_private_owned_dir(autostart_file.parent, mode=0o700):
            return False
        state = _inspect_autostart_entry(autostart_file)
        if state == "foreign":
            return False
        script_path = Path(__file__).resolve()
        content = (
            "[Desktop Entry]\n"
            f"{AUTOSTART_MARKER}\n"
            "Type=Application\n"
            "Name=Omarchy Quick Starter (Auto-launch)\n"
            f"Exec=python3 {shlex.quote(str(script_path))} --start-config {config_id}\n"
            "Icon=system-run-symbolic\n"
            "Terminal=false\n"
            "X-GNOME-Autostart-Delay=2\n"
            "OnlyShowIn=Hyprland;\n"
        )
        return _atomic_write_owned(autostart_file, content, prefix=".ubruckhaus.quick-starter.")

    state = _inspect_autostart_entry(autostart_file)
    if state == "missing":
        return True
    if state != "owned":
        return False
    try:
        autostart_file.unlink()
        return True
    except FileNotFoundError:
        return True
    except OSError:
        return False


def list_open_apps() -> list[dict]:
    """List currently open Hyprland client windows across workspaces."""
    if not os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
        return []
    try:
        out = subprocess.run(
            ["hyprctl", "clients", "-j"],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
        if out.returncode != 0 or not out.stdout:
            return []
        clients = json.loads(out.stdout)
        if not isinstance(clients, list):
            return []
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError):
        return []

    windows: list[dict] = []
    for item in clients:
        if not isinstance(item, dict):
            continue
        addr = str(item.get("address") or "")
        if not ADDR_RE.match(addr):
            continue
        wclass = str(item.get("class") or "")
        lower = wclass.lower()
        if "quick-starter" in lower or "cosmicmaprismaquickstarter" in lower:
            continue
        title = str(item.get("title") or wclass or "App")
        ws_obj = item.get("workspace")
        ws = ""
        ws_name = ""
        if isinstance(ws_obj, dict):
            wid = ws_obj.get("id")
            ws_name = str(ws_obj.get("name") or "")
            if isinstance(wid, int) and wid > 0:
                ws = str(wid)
            else:
                ws = ws_name
        windows.append(
            {
                "id": addr,
                "app_name": wclass or title,
                "title": title,
                "workspace": ws,
                "workspace_name": ws_name,
            }
        )
    return windows


def close_open_app(addr: str) -> bool:
    """Gracefully close a single Hyprland client window by validated address."""
    if not ADDR_RE.match(addr):
        return False
    if not os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
        return False
    try:
        res = subprocess.run(
            ["hyprctl", "dispatch", "closewindow", f"address:{addr}"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=2,
            check=False,
        )
        return res.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def close_all_open_apps() -> int:
    """Gracefully close all open Hyprland client windows across workspaces."""
    if not os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
        return 0
    try:
        out = subprocess.run(
            ["hyprctl", "clients", "-j"],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
        if out.returncode != 0 or not out.stdout:
            return 0
        clients = json.loads(out.stdout)
        if not isinstance(clients, list):
            return 0
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError):
        return 0

    closed = 0
    for item in clients:
        if not isinstance(item, dict):
            continue
        addr = str(item.get("address") or "")
        if not ADDR_RE.match(addr):
            continue
        wclass = str(item.get("class") or "").lower()
        if "quick-starter" in wclass or "cosmicmaprismaquickstarter" in wclass:
            continue
        try:
            res = subprocess.run(
                ["hyprctl", "dispatch", "closewindow", f"address:{addr}"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=2,
                check=False,
            )
            if res.returncode == 0:
                closed += 1
        except (OSError, subprocess.SubprocessError):
            continue
    return closed


FLATPAK_ID_RE = re.compile(r"^[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)+$")


def _norm_ws(ws: str) -> str:
    s = ws.strip()
    if s.isdecimal():
        try:
            return str(int(s))
        except ValueError:
            pass
    return s.lower()


def _extract_exec_identifiers(exec_cmd: str) -> tuple[str, str, str, str]:
    """Return (bin_name, bin_base, flatpak_id, app_id) from an Exec command."""
    try:
        tokens = shlex.split(exec_cmd)
    except ValueError:
        tokens = exec_cmd.split()

    # Unwrap `sh -c "..."` / `bash -c "..."`
    if len(tokens) >= 3 and Path(tokens[0]).name in ("sh", "bash") and tokens[1] == "-c":
        try:
            tokens = shlex.split(tokens[2])
        except ValueError:
            tokens = tokens[2].split()

    app_id = ""
    flatpak_id = ""
    flatpak_cmd = ""
    bin_name = ""
    is_flatpak = False

    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok.startswith("--app-id="):
            app_id = tok.split("=", 1)[1].strip("\"'").lower()
        elif tok.startswith("--command="):
            flatpak_cmd = Path(tok.split("=", 1)[1].strip("\"'")).name.lower()
        elif not bin_name and (Path(tok).name in ("env", "exec") or ("=" in tok and not tok.startswith("/"))):
            if Path(tok).name == "env" and i + 1 < len(tokens) and tokens[i + 1] in ("-u", "--unset"):
                i += 1
        elif tok.startswith("-"):
            if not bin_name and tok in ("-u", "--unset") and i + 1 < len(tokens):
                i += 1
        elif not bin_name:
            base = Path(tok).name.lower()
            if base == "flatpak":
                is_flatpak = True
                bin_name = base
            else:
                bin_name = base
        elif is_flatpak and not flatpak_id and FLATPAK_ID_RE.match(tok):
            flatpak_id = tok.lower()
        i += 1

    if is_flatpak:
        effective = flatpak_cmd or (flatpak_id.rsplit(".", 1)[-1] if flatpak_id else "")
        bin_name = effective
    bin_base = bin_name.removesuffix("-stable").removesuffix("-bin")
    return bin_name, bin_base, flatpak_id, app_id


def is_pair_running_on_workspace(pair: dict, open_apps: list[dict]) -> bool:
    """Return True if an open window already matches `pair` on its target workspace."""
    target_ws = _norm_ws(str(pair.get("workspace") or ""))
    app_name = str(pair.get("app_name") or "").strip().lower()
    bin_name, bin_base, flatpak_id, app_id = _extract_exec_identifiers(str(pair.get("exec") or ""))

    for w in open_apps:
        win_ws = _norm_ws(str(w.get("workspace") or ""))
        win_ws_name = _norm_ws(str(w.get("workspace_name") or ""))
        if target_ws not in (win_ws, win_ws_name):
            continue
        wa = str(w.get("app_name") or "").strip().lower()
        if app_id:
            if wa == f"crx_{app_id}" or app_id in wa:
                return True
            continue
        if flatpak_id and (wa == flatpak_id or wa.rsplit(".", 1)[-1] == flatpak_id.rsplit(".", 1)[-1]):
            return True
        if bin_base and wa in (bin_name, bin_base):
            return True
        if app_name and wa == app_name:
            return True
    return False


def launch_pairs_for_config(cfg: dict, store: dict) -> int:
    """Launch pairs for `cfg`, skipping already-running pairs when enabled."""
    skip_running = bool(store.get("skip_running_on_start", True))
    open_apps = list_open_apps() if skip_running else []
    launched = 0
    for p in cfg.get("pairs", []):
        if skip_running and is_pair_running_on_workspace(p, open_apps):
            continue
        if launch_pair(str(p.get("workspace", "")), str(p.get("exec", ""))):
            launched += 1
    return launched


def launch_pair(ws: str, exec_cmd: str) -> bool:
    vws = valid_workspace(ws)
    if not vws or any(ord(c) < 32 for c in exec_cmd):
        return False
    try:
        argv = shlex.split(exec_cmd)
    except ValueError:
        return False
    if not argv:
        return False

    target = vws if vws.isdigit() else f"name:{vws}"
    # Pass exact argv through shlex.join without a shell wrapper; hyprctl dispatch exec
    # spawns the command directly in Hyprland on the target workspace.
    if os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
        dispatch = f"[workspace {target} silent] {shlex.join(argv)}"
        res = subprocess.run(
            ["hyprctl", "dispatch", "exec", dispatch],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=3,
            check=False,
        )
        return res.returncode == 0
    try:
        subprocess.Popen(
            argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return True
    except OSError:
        return False


def active_config(store: dict) -> dict:
    aid = store.get("active_config_id")
    for cfg in store["configs"]:
        if cfg.get("id") == aid:
            return cfg
    return store["configs"][0]


def handle_command(cmd: dict, store: dict, store_file: Path = STORE_FILE) -> dict:
    action = cmd.get("cmd")
    if action == "snapshot":
        return {
            "ok": True,
            "store": store,
            "workspaces": list_workspaces(store.get("custom_workspaces", [])),
            "apps": discover_apps(),
            "open_apps": list_open_apps(),
        }
    if action == "refresh_open_apps":
        return {
            "ok": True,
            "store": store,
            "workspaces": list_workspaces(store.get("custom_workspaces", [])),
            "open_apps": list_open_apps(),
        }
    before = copy.deepcopy(store)
    saved = True
    if action == "dismiss_welcome":
        store["seen_welcome"] = True
        saved = save_store(store, store_file)
    elif action == "select_config":
        cid = str(cmd.get("id") or "")
        if any(c.get("id") == cid for c in store["configs"]):
            store["active_config_id"] = cid
            saved = save_store(store, store_file)
    elif action == "create_config":
        name = str(cmd.get("name") or "").strip()[:60]
        if name and not any(ord(c) < 32 for c in name):
            base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "preset"
            cid = base[:48]
            n = 2
            while any(c.get("id") == cid for c in store["configs"]):
                cid = f"{base[:44]}-{n}"
                n += 1
            store["configs"].append({"id": cid, "name": name, "pairs": []})
            store["active_config_id"] = cid
            saved = save_store(store, store_file)
    elif action == "rename_config":
        name = str(cmd.get("name") or "").strip()[:60]
        if name and not any(ord(c) < 32 for c in name):
            active_config(store)["name"] = name
            saved = save_store(store, store_file)
    elif action == "delete_config":
        if len(store["configs"]) > 1:
            aid = store["active_config_id"]
            store["configs"] = [c for c in store["configs"] if c.get("id") != aid]
            if store.get("autostart_config_id") == aid:
                if sync_autostart(None):
                    store["autostart_config_id"] = None
            store["active_config_id"] = store["configs"][0]["id"]
            saved = save_store(store, store_file)
    elif action == "toggle_autostart":
        aid = store["active_config_id"]
        if store.get("autostart_config_id") == aid:
            if sync_autostart(None):
                store["autostart_config_id"] = None
        else:
            if sync_autostart(aid):
                store["autostart_config_id"] = aid
        saved = save_store(store, store_file)
    elif action == "add_workspace":
        vws = valid_workspace(str(cmd.get("workspace") or ""))
        if vws:
            custom = store.setdefault("custom_workspaces", [])
            if not any(w.lower() == vws.lower() for w in custom):
                custom.append(vws)
            saved = save_store(store, store_file)
    elif action == "add_pair":
        vws = valid_workspace(str(cmd.get("workspace") or ""))
        app_name = str(cmd.get("app_name") or "").strip()[:80]
        exec_cmd = str(cmd.get("exec") or "").strip()[:300]
        if vws and app_name and exec_cmd and not any(ord(c) < 32 for c in app_name + exec_cmd):
            pid = int(store.get("next_pair_id", 1))
            store["next_pair_id"] = pid + 1
            active_config(store)["pairs"].append(
                {
                    "id": pid,
                    "workspace": vws,
                    "app_name": app_name,
                    "exec": exec_cmd,
                    "icon": str(cmd.get("icon") or "")[:120],
                }
            )
            saved = save_store(store, store_file)
    elif action == "remove_pair":
        pid = cmd.get("id")
        cfg = active_config(store)
        cfg["pairs"] = [p for p in cfg["pairs"] if p.get("id") != pid]
        saved = save_store(store, store_file)
    elif action == "clear_all":
        active_config(store)["pairs"] = []
        saved = save_store(store, store_file)
    elif action == "restore_pairs":
        pairs = cmd.get("pairs")
        if isinstance(pairs, list):
            active_config(store)["pairs"] = pairs[:100]
            saved = save_store(store, store_file)
    elif action == "set_stay_open_on_start":
        store["stay_open_on_start"] = bool(cmd.get("value", True))
        saved = save_store(store, store_file)
    elif action == "toggle_stay_open_on_start":
        store["stay_open_on_start"] = not bool(store.get("stay_open_on_start", True))
        saved = save_store(store, store_file)
    elif action == "set_stay_open_on_close":
        store["stay_open_on_close"] = bool(cmd.get("value", True))
        saved = save_store(store, store_file)
    elif action == "toggle_stay_open_on_close":
        store["stay_open_on_close"] = not bool(store.get("stay_open_on_close", True))
        saved = save_store(store, store_file)
    elif action == "toggle_skip_running_on_start":
        store["skip_running_on_start"] = not bool(store.get("skip_running_on_start", True))
        saved = save_store(store, store_file)
    elif action == "start_all":
        launched = launch_pairs_for_config(active_config(store), store)
        return {
            "ok": True,
            "launched": launched,
            "store": store,
            "workspaces": list_workspaces(store.get("custom_workspaces", [])),
            "open_apps": list_open_apps(),
        }
    elif action == "close_all_apps":
        closed = close_all_open_apps()
        return {
            "ok": True,
            "closed": closed,
            "store": store,
            "workspaces": list_workspaces(store.get("custom_workspaces", [])),
            "open_apps": list_open_apps(),
        }
    elif action == "close_one_app":
        addr = str(cmd.get("id") or "")
        closed = close_open_app(addr)
        return {
            "ok": True,
            "closed": 1 if closed else 0,
            "store": store,
            "workspaces": list_workspaces(store.get("custom_workspaces", [])),
            "open_apps": list_open_apps(),
        }

    if not saved:
        store.clear()
        store.update(before)
        return {
            "ok": False,
            "saved": False,
            "error": "save_rejected",
            "store": store,
            "workspaces": list_workspaces(store.get("custom_workspaces", [])),
        }

    return {
        "ok": True,
        "saved": True,
        "store": store,
        "workspaces": list_workspaces(store.get("custom_workspaces", [])),
    }


DEFAULT_WAIT_TIMEOUT_SECS = 30.0
READY_SETTLE_SECS = 0.6


def has_ipv4_default_route(proc_net_route: str) -> bool:
    """Return True if /proc/net/route contains an active non-loopback IPv4 default route."""
    for line in proc_net_route.splitlines()[1:]:
        cols = line.split()
        if len(cols) < 4:
            continue
        iface, dest, flags_hex = cols[0], cols[1], cols[3]
        try:
            flags = int(flags_hex, 16)
        except ValueError:
            continue
        if iface != "lo" and dest == "00000000" and (flags & 0x1) == 0x1:
            return True
    return False


def has_ipv6_default_route(proc_net_ipv6_route: str) -> bool:
    """Return True if /proc/net/ipv6_route contains an active non-loopback IPv6 default route."""
    for line in proc_net_ipv6_route.splitlines():
        cols = line.split()
        if len(cols) < 10:
            continue
        dest, prefix, flags_hex, iface = cols[0], cols[1], cols[8], cols[9]
        try:
            flags = int(flags_hex, 16)
        except ValueError:
            continue
        if (
            iface != "lo"
            and dest == "00000000000000000000000000000000"
            and prefix == "00"
            and (flags & 0x1) == 0x1
        ):
            return True
    return False


def has_resolv_nameserver(resolv_conf: str) -> bool:
    """Return True if /etc/resolv.conf defines at least one nameserver."""
    for line in resolv_conf.splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        if s.startswith("nameserver") and len(s) > 10 and s[10].isspace() and s[10:].strip():
            return True
    return False


def _kernel_has_route_and_dns() -> bool:
    has_route = False
    try:
        has_route = has_ipv4_default_route(Path("/proc/net/route").read_text(encoding="utf-8", errors="replace"))
    except OSError:
        pass
    if not has_route:
        try:
            has_route = has_ipv6_default_route(
                Path("/proc/net/ipv6_route").read_text(encoding="utf-8", errors="replace")
            )
        except OSError:
            pass
    if not has_route:
        return False
    try:
        return has_resolv_nameserver(Path("/etc/resolv.conf").read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return False


ALLOWED_READINESS_UNITS = frozenset(
    {
        "NetworkManager.service",
        "bluetooth.service",
        "pipewire.socket",
        "pipewire.service",
        "pulseaudio.socket",
    }
)


def _is_unit_enabled(unit: str, user: bool = False) -> bool:
    if unit not in ALLOWED_READINESS_UNITS or not shutil.which("systemctl"):
        return False
    cmd = ["systemctl"] + (["--user"] if user else []) + ["is-enabled", unit]
    try:
        res = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
        return res.stdout.strip() in ("enabled", "enabled-runtime", "static", "indirect", "alias")
    except (OSError, subprocess.SubprocessError):
        return False


def check_desktop_ready() -> tuple[bool, str]:
    if not os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
        return True, "Desktop ready"
    try:
        res = subprocess.run(
            ["hyprctl", "workspaces", "-j"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=2,
            check=False,
        )
        if res.returncode == 0:
            return True, "Hyprland ready"
    except (OSError, subprocess.SubprocessError):
        pass
    return False, "Waiting for Hyprland…"


def check_network_ready() -> tuple[bool, str]:
    route_and_dns = _kernel_has_route_and_dns()
    if shutil.which("nmcli"):
        try:
            res = subprocess.run(
                ["nmcli", "-t", "-f", "STATE,CONNECTIVITY", "general"],
                capture_output=True,
                text=True,
                timeout=2,
                check=False,
            )
            if res.returncode == 0 and res.stdout.strip():
                parts = res.stdout.strip().splitlines()[0].split(":", 1)
                state = parts[0].strip().lower()
                conn = parts[1].strip().lower() if len(parts) > 1 else ""
                if state == "connected":
                    if conn == "full":
                        return True, "Connected"
                    if conn in ("", "unknown") and route_and_dns:
                        return True, "Connected"
                    if conn == "portal":
                        return False, "Captive portal / verifying internet…"
                    if conn == "limited":
                        return False, "Limited connectivity, waiting…"
                    return False, "Verifying internet…"
                if state != "connecting" and route_and_dns:
                    return True, "Connected"
                return False, f"Network: {state or 'connecting'}…"
        except (OSError, subprocess.SubprocessError):
            pass
    if route_and_dns:
        return True, "Connected"
    if _is_unit_enabled("NetworkManager.service"):
        return False, "Starting NetworkManager…"
    return False, "Waiting for network route & DNS…"


def check_audio_ready() -> tuple[bool, str]:
    runtime_dir = os.environ.get("XDG_RUNTIME_DIR")
    if not runtime_dir:
        return True, "Audio ready"
    base = Path(runtime_dir)
    if (base / "pipewire-0").exists():
        return True, "PipeWire ready"
    if (base / "pulse" / "native").exists():
        return True, "PulseAudio ready"
    audio_enabled = (
        _is_unit_enabled("pipewire.socket", user=True)
        or _is_unit_enabled("pipewire.service", user=True)
        or _is_unit_enabled("pulseaudio.socket", user=True)
    )
    if not audio_enabled:
        return True, "Not enabled"
    return False, "Waiting for PipeWire audio…"


def check_bluetooth_ready() -> tuple[bool, str]:
    if not _is_unit_enabled("bluetooth.service"):
        return True, "Not enabled"
    if not shutil.which("busctl"):
        return True, "Bluetooth ready"
    try:
        res = subprocess.run(
            ["busctl", "--system", "status", "org.bluez"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=2,
            check=False,
        )
        if res.returncode == 0:
            return True, "BlueZ ready"
    except (OSError, subprocess.SubprocessError):
        pass
    return False, "Waiting for Bluetooth…"


def _sanitize_notify_text(text: str, limit: int = 200) -> str:
    """Strip control characters and notification markup (<>&) before passing to notify-send."""
    cleaned = re.sub(r"[\x00-\x1f\x7f<>&]", "", str(text))
    return " ".join(cleaned.split())[:limit]


def _notify_autostart_status(title: str, body: str, expire_ms: int = 3500) -> None:
    if not shutil.which("notify-send"):
        return
    safe_title = _sanitize_notify_text(title, limit=100) or "Quick Starter"
    safe_body = _sanitize_notify_text(body, limit=240)
    try:
        subprocess.run(
            [
                "notify-send",
                "-a",
                "Quick Starter",
                "-i",
                "system-run-symbolic",
                "-t",
                str(max(500, min(10000, int(expire_ms)))),
                "-h",
                "string:x-canonical-private-synchronous:ubruckhaus-quick-starter",
                "--",
                safe_title,
                safe_body,
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=2,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        pass


def wait_for_readiness(preset_name: str, timeout_secs: float = DEFAULT_WAIT_TIMEOUT_SECS) -> dict:
    """Wait for desktop, network, audio, and bluetooth services before autostart launch."""
    start = time.monotonic()
    last_notify = 0.0
    notified = False
    while True:
        desk_ok, desk_msg = check_desktop_ready()
        net_ok, net_msg = check_network_ready()
        audio_ok, audio_msg = check_audio_ready()
        bt_ok, bt_msg = check_bluetooth_ready()
        elapsed = time.monotonic() - start
        all_ok = desk_ok and net_ok and audio_ok and bt_ok
        if all_ok:
            if notified:
                _notify_autostart_status(
                    f"Quick Starter · {preset_name}",
                    "All services ready — launching apps…",
                    expire_ms=2500,
                )
            time.sleep(READY_SETTLE_SECS)
            return {"ready": True, "timed_out": False, "elapsed": elapsed}
        if elapsed >= timeout_secs:
            _notify_autostart_status(
                f"Quick Starter · {preset_name}",
                "Service wait timed out — launching apps anyway…",
                expire_ms=3000,
            )
            return {"ready": False, "timed_out": True, "elapsed": elapsed}
        if elapsed - last_notify >= 2.0 or not notified:
            pending = []
            if not desk_ok:
                pending.append(desk_msg)
            if not net_ok:
                pending.append(net_msg)
            if not audio_ok:
                pending.append(audio_msg)
            if not bt_ok:
                pending.append(bt_msg)
            _notify_autostart_status(
                f"Quick Starter · {preset_name}",
                f"Waiting ({int(elapsed)}s / {int(timeout_secs)}s): " + " · ".join(pending),
                expire_ms=4000,
            )
            notified = True
            last_notify = elapsed
        remaining = timeout_secs - (time.monotonic() - start)
        if remaining <= 0:
            continue
        time.sleep(min(0.6, remaining))


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    store, store_err = load_store_checked()
    if len(args) >= 2 and args[0] == "--start-config":
        if store_err:
            return 1
        cid = args[1]
        no_wait = "--no-wait" in args[2:]
        for cfg in store["configs"]:
            if cfg.get("id") == cid:
                if cfg.get("pairs") and not no_wait:
                    wait_for_readiness(str(cfg.get("name") or cid))
                launch_pairs_for_config(cfg, store)
                return 0
        return 0
    if args == ["--snapshot"]:
        if store_err:
            print(json.dumps({"ok": False, "error": store_err}))
            return 1
        print(json.dumps(handle_command({"cmd": "snapshot"}, store)))
        return 0
    if len(args) >= 2 and args[0] == "--json":
        if store_err:
            print(json.dumps({"ok": False, "saved": False, "error": store_err}))
            return 1
        try:
            cmd = json.loads(args[1])
        except json.JSONDecodeError:
            print(json.dumps({"ok": False, "error": "invalid_json"}))
            return 1
        if not isinstance(cmd, dict):
            print(json.dumps({"ok": False, "error": "invalid_command"}))
            return 1
        resp = handle_command(cmd, store)
        print(json.dumps(resp))
        return 0 if resp.get("ok") else 1
    if store_err:
        print(json.dumps({"ok": False, "error": store_err}))
        return 1
    print(json.dumps(handle_command({"cmd": "snapshot"}, store)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
