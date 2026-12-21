#!/usr/bin/env python3
"""Quick Starter helper for Omarchy: workspace & app discovery, preset store, autostart, and safe launching."""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

STORE_DIR = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "omarchy-quick-starter"
STORE_FILE = STORE_DIR / "configs.json"
AUTOSTART_DIR = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "autostart"
AUTOSTART_FILE = AUTOSTART_DIR / "ubruckhaus.quick-starter-autolaunch.desktop"

MAX_DESKTOP_BYTES = 64 * 1024
WS_RE = re.compile(r"^[A-Za-z0-9 _-]{1,32}$")
ID_RE = re.compile(r"^[a-z0-9-]{1,64}$")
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


def _read_regular_limited(path: Path, limit: int = MAX_DESKTOP_BYTES) -> str | None:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not os.path.stat.S_ISREG(st.st_mode) or st.st_size > limit:
            return None
        with os.fdopen(fd, "r", encoding="utf-8", errors="replace") as fh:
            return fh.read(limit + 1)
    except OSError:
        return None


def parse_desktop_file(path: Path, desktop_id: str) -> dict | None:
    raw = _read_regular_limited(path)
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
        "next_pair_id": 1,
    }


def load_store(store_file: Path = STORE_FILE) -> dict:
    try:
        raw = store_file.read_text(encoding="utf-8")
        data = json.loads(raw)
        if not isinstance(data, dict):
            return _default_store()
    except (OSError, json.JSONDecodeError):
        return _default_store()

    configs = data.get("configs")
    if not isinstance(configs, list) or not configs:
        data["configs"] = _default_store()["configs"]
    active = data.get("active_config_id")
    if not any(isinstance(c, dict) and c.get("id") == active for c in data["configs"]):
        data["active_config_id"] = data["configs"][0]["id"]
    data.setdefault("seen_welcome", False)
    data.setdefault("autostart_config_id", None)
    data.setdefault("custom_workspaces", [])
    data.setdefault("next_pair_id", 1)
    return data


def save_store(data: dict, store_file: Path = STORE_FILE) -> None:
    store_file.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    payload = json.dumps(data, indent=2)
    fd, tmp_name = tempfile.mkstemp(dir=store_file.parent, prefix=".configs.", suffix=".tmp")
    try:
        os.chmod(tmp_name, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, store_file)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def sync_autostart(config_id: str | None, autostart_file: Path = AUTOSTART_FILE) -> None:
    if config_id and ID_RE.match(config_id):
        autostart_file.parent.mkdir(parents=True, exist_ok=True)
        script_path = Path(__file__).resolve()
        content = (
            "[Desktop Entry]\n"
            "Type=Application\n"
            "Name=Omarchy Quick Starter (Auto-launch)\n"
            f"Exec=python3 {shlex.quote(str(script_path))} --start-config {config_id}\n"
            "Icon=system-run-symbolic\n"
            "Terminal=false\n"
            "X-GNOME-Autostart-Delay=2\n"
            "OnlyShowIn=Hyprland;\n"
        )
        autostart_file.write_text(content, encoding="utf-8")
    else:
        try:
            autostart_file.unlink()
        except FileNotFoundError:
            pass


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


def handle_command(cmd: dict, store: dict) -> dict:
    action = cmd.get("cmd")
    if action == "snapshot":
        return {
            "ok": True,
            "store": store,
            "workspaces": list_workspaces(store.get("custom_workspaces", [])),
            "apps": discover_apps(),
        }
    if action == "dismiss_welcome":
        store["seen_welcome"] = True
        save_store(store)
    elif action == "select_config":
        cid = str(cmd.get("id") or "")
        if any(c.get("id") == cid for c in store["configs"]):
            store["active_config_id"] = cid
            save_store(store)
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
            save_store(store)
    elif action == "rename_config":
        name = str(cmd.get("name") or "").strip()[:60]
        if name and not any(ord(c) < 32 for c in name):
            active_config(store)["name"] = name
            save_store(store)
    elif action == "delete_config":
        if len(store["configs"]) > 1:
            aid = store["active_config_id"]
            store["configs"] = [c for c in store["configs"] if c.get("id") != aid]
            if store.get("autostart_config_id") == aid:
                store["autostart_config_id"] = None
                sync_autostart(None)
            store["active_config_id"] = store["configs"][0]["id"]
            save_store(store)
    elif action == "toggle_autostart":
        aid = store["active_config_id"]
        if store.get("autostart_config_id") == aid:
            store["autostart_config_id"] = None
            sync_autostart(None)
        else:
            store["autostart_config_id"] = aid
            sync_autostart(aid)
        save_store(store)
    elif action == "add_workspace":
        vws = valid_workspace(str(cmd.get("workspace") or ""))
        if vws:
            custom = store.setdefault("custom_workspaces", [])
            if not any(w.lower() == vws.lower() for w in custom):
                custom.append(vws)
            save_store(store)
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
            save_store(store)
    elif action == "remove_pair":
        pid = cmd.get("id")
        cfg = active_config(store)
        cfg["pairs"] = [p for p in cfg["pairs"] if p.get("id") != pid]
        save_store(store)
    elif action == "clear_all":
        active_config(store)["pairs"] = []
        save_store(store)
    elif action == "restore_pairs":
        pairs = cmd.get("pairs")
        if isinstance(pairs, list):
            active_config(store)["pairs"] = pairs[:100]
            save_store(store)
    elif action == "start_all":
        cfg = active_config(store)
        launched = 0
        for p in cfg.get("pairs", []):
            if launch_pair(str(p.get("workspace", "")), str(p.get("exec", ""))):
                launched += 1
        return {"ok": True, "launched": launched, "store": store}

    return {
        "ok": True,
        "store": store,
        "workspaces": list_workspaces(store.get("custom_workspaces", [])),
    }


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    store = load_store()
    if len(args) >= 2 and args[0] == "--start-config":
        cid = args[1]
        for cfg in store["configs"]:
            if cfg.get("id") == cid:
                for p in cfg.get("pairs", []):
                    launch_pair(str(p.get("workspace", "")), str(p.get("exec", "")))
                return 0
        return 0
    if args == ["--snapshot"]:
        print(json.dumps(handle_command({"cmd": "snapshot"}, store)))
        return 0
    if len(args) >= 2 and args[0] == "--json":
        try:
            cmd = json.loads(args[1])
        except json.JSONDecodeError:
            print(json.dumps({"ok": False, "error": "invalid_json"}))
            return 1
        if not isinstance(cmd, dict):
            print(json.dumps({"ok": False, "error": "invalid_command"}))
            return 1
        print(json.dumps(handle_command(cmd, store)))
        return 0
    print(json.dumps(handle_command({"cmd": "snapshot"}, store)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
