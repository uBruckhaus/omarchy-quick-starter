import importlib.util
import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "quick-starter.py"
SPEC = importlib.util.spec_from_file_location("quick_starter", SCRIPT)
qs = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(qs)


def _open_fd_count() -> int:
    return len(os.listdir("/proc/self/fd"))


class QuickStarterTests(unittest.TestCase):
    def test_clean_exec_strips_field_codes(self):
        self.assertEqual(qs.clean_exec("firefox %u"), "firefox")
        self.assertEqual(qs.clean_exec("/usr/bin/code --unity-launch %F"), "/usr/bin/code --unity-launch")
        self.assertEqual(qs.clean_exec("env X=100%% app %f"), "env X=100% app")

    def test_valid_workspace_rejects_hostile_input(self):
        self.assertEqual(qs.valid_workspace("1"), "1")
        self.assertEqual(qs.valid_workspace("Deep Work"), "Deep Work")
        self.assertIsNone(qs.valid_workspace("1; rm -rf /"))
        self.assertIsNone(qs.valid_workspace("$(whoami)"))
        self.assertIsNone(qs.valid_workspace("ws\nnewline"))
        self.assertIsNone(qs.valid_workspace(""))

    def test_desktop_parser_rejects_symlinks_fifo_control_chars_and_oversized_without_fd_leak(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            good = p / "good.desktop"
            good.write_text("[Desktop Entry]\nType=Application\nName=Term\nExec=kitty %u\nIcon=kitty\n")
            parsed = qs.parse_desktop_file(good, "good.desktop")
            self.assertIsNotNone(parsed)
            self.assertEqual(parsed["exec"], "kitty")

            before_fds = _open_fd_count()

            sym = p / "sym.desktop"
            sym.symlink_to(good)
            self.assertIsNone(qs.parse_desktop_file(sym, "sym.desktop"))

            fifo = p / "pipe.desktop"
            os.mkfifo(fifo)
            # Must not block on a FIFO with no writer and must not leak an fd.
            self.assertIsNone(qs.parse_desktop_file(fifo, "pipe.desktop"))

            ctrl = p / "ctrl.desktop"
            ctrl.write_text("[Desktop Entry]\nType=Application\nName=Bad\x07\nExec=kitty\n")
            self.assertIsNone(qs.parse_desktop_file(ctrl, "ctrl.desktop"))

            huge = p / "huge.desktop"
            huge.write_text("[Desktop Entry]\nType=Application\nName=Big\nExec=kitty\n" + ("#" * 70000))
            self.assertIsNone(qs.parse_desktop_file(huge, "huge.desktop"))

            self.assertEqual(_open_fd_count(), before_fds)

    def test_autostart_file_lifecycle_and_ownership_checks(self):
        with tempfile.TemporaryDirectory() as tmp:
            auto = Path(tmp) / "autostart" / "test.desktop"
            self.assertTrue(qs.sync_autostart("morning-work", auto))
            self.assertTrue(auto.exists())
            mode = stat.S_IMODE(os.lstat(auto).st_mode)
            self.assertEqual(mode, 0o600)
            text = auto.read_text()
            self.assertIn(qs.AUTOSTART_MARKER, text)
            self.assertIn("--start-config morning-work", text)

            # Updating our own entry succeeds
            self.assertTrue(qs.sync_autostart("gaming", auto))
            self.assertIn("--start-config gaming", auto.read_text())

            # Removing our own entry succeeds
            self.assertTrue(qs.sync_autostart(None, auto))
            self.assertFalse(auto.exists())

    def test_autostart_refuses_symlink_and_foreign_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            autostart_dir = base / "autostart"
            autostart_dir.mkdir(mode=0o700)

            # 1. Pre-existing symlink must never be followed or deleted
            victim = base / "victim.txt"
            victim.write_text("DO NOT TOUCH")
            sym = autostart_dir / "link.desktop"
            sym.symlink_to(victim)

            self.assertFalse(qs.sync_autostart("morning-work", sym))
            self.assertEqual(victim.read_text(), "DO NOT TOUCH")
            self.assertTrue(sym.is_symlink())
            self.assertFalse(qs.sync_autostart(None, sym))
            self.assertTrue(sym.is_symlink())
            self.assertEqual(victim.read_text(), "DO NOT TOUCH")

            # 2. Pre-existing unrelated regular file must never be overwritten or deleted
            foreign = autostart_dir / "foreign.desktop"
            foreign.write_text("[Desktop Entry]\nType=Application\nName=Other\nExec=other\n")
            self.assertFalse(qs.sync_autostart("morning-work", foreign))
            self.assertIn("Name=Other", foreign.read_text())
            self.assertFalse(qs.sync_autostart(None, foreign))
            self.assertTrue(foreign.exists())

            # 3. Unmarked v0.1.0 legacy plugin entry is recognized as owned (upgrade path)
            legacy = autostart_dir / "legacy.desktop"
            legacy.write_text(
                "[Desktop Entry]\n"
                "Type=Application\n"
                "Name=Omarchy Quick Starter (Auto-launch)\n"
                "Exec=python3 /tmp/scripts/quick-starter.py --start-config work\n"
            )
            self.assertTrue(qs.sync_autostart("gaming", legacy))
            self.assertIn(qs.AUTOSTART_MARKER, legacy.read_text())
            self.assertIn("--start-config gaming", legacy.read_text())
            # Invalid config_id must return False and NOT delete an owned entry
            self.assertFalse(qs.sync_autostart("Invalid Name!", legacy))
            self.assertTrue(legacy.exists())
            self.assertTrue(qs.sync_autostart(None, legacy))
            self.assertFalse(legacy.exists())

    def test_store_refuses_symlink_and_preserves_oversized(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            target = base / "real.json"
            target.write_text('{"keep": true}')
            sym = base / "configs.json"
            sym.symlink_to(target)
            self.assertFalse(qs.save_store(qs._default_store(), sym))
            self.assertEqual(target.read_text(), '{"keep": true}')

            huge = base / "huge.json"
            huge.write_text("{" + (" " * (qs.MAX_STORE_BYTES + 100)) + "}")
            self.assertFalse(qs.save_store(qs._default_store(), huge))
            self.assertGreater(huge.stat().st_size, qs.MAX_STORE_BYTES)
            _, err = qs.load_store_checked(huge)
            self.assertEqual(err, "store_unreadable")

            # Serialized replacement exceeding MAX_STORE_BYTES must be rejected before write,
            # leaving the previous valid store intact and reporting save_rejected.
            valid_store_path = base / "valid.json"
            initial = qs._default_store()
            self.assertTrue(qs.save_store(initial, valid_store_path))
            before_bytes = valid_store_path.read_bytes()

            oversized = qs._default_store()
            oversized["configs"][0]["pairs"] = [
                {"id": i, "workspace": "1", "app_name": "A" * 80, "exec": "x" * 280, "icon": "i" * 100}
                for i in range(600)
            ]
            self.assertFalse(qs.save_store(oversized, valid_store_path))
            self.assertEqual(valid_store_path.read_bytes(), before_bytes)

            resp = qs.handle_command(
                {"cmd": "add_pair", "workspace": "1", "app_name": "App", "exec": "kitty"},
                oversized,
                store_file=valid_store_path,
            )
            self.assertFalse(resp["ok"])
            self.assertFalse(resp["saved"])
            self.assertEqual(resp["error"], "save_rejected")
            self.assertEqual(valid_store_path.read_bytes(), before_bytes)

    def test_close_all_open_apps_filters_addresses_and_self(self):
        fake_clients = (
            '[{"address":"0x1234abcd","class":"firefox"},'
            '{"address":"bad;rm -rf","class":"kitty"},'
            '{"address":"0xdeadbeef","class":"maprisma-quick-starter"}]'
        )
        calls = []

        def fake_run(argv, **kwargs):
            calls.append(argv)
            if argv[:2] == ["hyprctl", "clients"]:
                return mock.Mock(returncode=0, stdout=fake_clients)
            return mock.Mock(returncode=0, stdout="")

        with mock.patch.dict(os.environ, {"HYPRLAND_INSTANCE_SIGNATURE": "sig"}):
            with mock.patch.object(qs.subprocess, "run", side_effect=fake_run):
                closed = qs.close_all_open_apps()
                resp = qs.handle_command({"cmd": "close_all_apps"}, qs._default_store())

        self.assertEqual(closed, 1)
        self.assertIn("workspaces", resp)
        self.assertTrue(len(resp["workspaces"]) >= 6)
        self.assertEqual(
            calls[:2],
            [
                ["hyprctl", "clients", "-j"],
                ["hyprctl", "dispatch", "closewindow", "address:0x1234abcd"],
            ],
        )


    def test_stay_open_defaults_and_toggles(self):
        with tempfile.TemporaryDirectory() as tmp:
            store_file = Path(tmp) / "configs.json"
            store = qs.load_store(store_file)
            self.assertTrue(store["stay_open_on_start"])
            self.assertTrue(store["stay_open_on_close"])

            resp = qs.handle_command(
                {"cmd": "set_stay_open_on_start", "value": False}, store, store_file=store_file
            )
            self.assertTrue(resp["ok"])
            self.assertFalse(resp["store"]["stay_open_on_start"])

            resp2 = qs.handle_command(
                {"cmd": "set_stay_open_on_close", "value": False}, resp["store"], store_file=store_file
            )
            self.assertTrue(resp2["ok"])
            self.assertFalse(resp2["store"]["stay_open_on_close"])

            t1 = qs.handle_command({"cmd": "toggle_stay_open_on_start"}, resp2["store"], store_file=store_file)
            self.assertTrue(t1["store"]["stay_open_on_start"])
            t2 = qs.handle_command({"cmd": "toggle_stay_open_on_start"}, t1["store"], store_file=store_file)
            self.assertFalse(t2["store"]["stay_open_on_start"])

            c1 = qs.handle_command({"cmd": "toggle_stay_open_on_close"}, t2["store"], store_file=store_file)
            self.assertTrue(c1["store"]["stay_open_on_close"])
            c2 = qs.handle_command({"cmd": "toggle_stay_open_on_close"}, c1["store"], store_file=store_file)
            self.assertFalse(c2["store"]["stay_open_on_close"])

            s1 = qs.handle_command({"cmd": "toggle_skip_running_on_start"}, c2["store"], store_file=store_file)
            self.assertFalse(s1["store"]["skip_running_on_start"])
            s2 = qs.handle_command({"cmd": "toggle_skip_running_on_start"}, s1["store"], store_file=store_file)
            self.assertTrue(s2["store"]["skip_running_on_start"])

    def test_is_pair_running_on_workspace(self):
        pair = {"workspace": "01", "app_name": "Steam", "exec": "/usr/bin/steam"}
        self.assertFalse(
            qs.is_pair_running_on_workspace(
                pair, [{"workspace": "4", "app_name": "steam", "title": "Steam"}]
            )
        )
        self.assertTrue(
            qs.is_pair_running_on_workspace(
                pair, [{"workspace": "1", "app_name": "steam", "title": "Steam"}]
            )
        )
        # Negative-match cases: unrelated class/title substring must not skip
        code_pair = {"workspace": "1", "app_name": "Code", "exec": "/usr/share/code/code --unity-launch"}
        self.assertFalse(
            qs.is_pair_running_on_workspace(
                code_pair, [{"workspace": "1", "app_name": "codeblocks", "title": "Code::Blocks"}]
            )
        )
        settings_pair = {"workspace": "1", "app_name": "Settings", "exec": "gnome-control-center"}
        self.assertFalse(
            qs.is_pair_running_on_workspace(
                settings_pair,
                [{"workspace": "1", "app_name": "firefox", "title": "Settings"}],
            )
        )
        # Flatpak app matching
        flatpak_code = {
            "workspace": "1",
            "app_name": "Visual Studio Code",
            "exec": "/usr/bin/flatpak run --branch=stable --arch=x86_64 --command=code com.visualstudio.code",
        }
        self.assertTrue(
            qs.is_pair_running_on_workspace(
                flatpak_code,
                [{"workspace": "1", "app_name": "com.visualstudio.code", "title": "VS Code"}],
            )
        )
        # Flatpak boolean flag (--file-forwarding) must not swallow app id
        flatpak_ff = {
            "workspace": "1",
            "app_name": "Visual Studio Code",
            "exec": "/usr/bin/flatpak run --branch=stable --arch=x86_64 --command=code --file-forwarding com.visualstudio.code @@u @@",
        }
        self.assertTrue(
            qs.is_pair_running_on_workspace(
                flatpak_ff,
                [{"workspace": "1", "app_name": "com.visualstudio.code", "title": "VS Code"}],
            )
        )
        # sh -c "exec ..." and /bin/env wrappers + Unicode workspace name (①)
        sh_pair = {"workspace": "①", "app_name": "Kitty", "exec": 'sh -c "exec kitty"'}
        self.assertTrue(
            qs.is_pair_running_on_workspace(
                sh_pair,
                [{"workspace": "", "workspace_name": "①", "app_name": "kitty", "title": "Kitty"}],
            )
        )
        env_pair = {"workspace": "2", "app_name": "Firefox", "exec": "/bin/env -u WAYLAND_DISPLAY FOO=1 firefox"}
        self.assertTrue(
            qs.is_pair_running_on_workspace(
                env_pair,
                [{"workspace": "2", "app_name": "firefox", "title": "Mozilla Firefox"}],
            )
        )
        # PWA --app-id must NOT match an ordinary Chrome window
        pwa_pair = {
            "workspace": "1",
            "app_name": "Apple TV",
            "exec": "/opt/google/chrome/google-chrome --profile-directory=Default --app-id=jhjcdofpkbdhhdfaemgoohfffcfiggpe",
        }
        self.assertFalse(
            qs.is_pair_running_on_workspace(
                pwa_pair,
                [{"workspace": "1", "app_name": "google-chrome", "title": "New Tab"}],
            )
        )
        self.assertTrue(
            qs.is_pair_running_on_workspace(
                pwa_pair,
                [{"workspace": "1", "app_name": "crx_jhjcdofpkbdhhdfaemgoohfffcfiggpe", "title": "Apple TV"}],
            )
        )

    def test_start_all_and_autostart_respect_skip_running_on_start(self):
        with tempfile.TemporaryDirectory() as tmp:
            store_file = Path(tmp) / "configs.json"
            store = qs.load_store(store_file)
            store["configs"][0]["pairs"] = [
                {"id": 1, "workspace": "1", "app_name": "Steam", "exec": "/usr/bin/steam"},
                {"id": 2, "workspace": "2", "app_name": "Kitty", "exec": "/usr/bin/kitty"},
            ]
            open_windows = [{"id": "0x1", "workspace": "1", "app_name": "steam", "title": "Steam"}]
            with mock.patch.object(qs, "list_open_apps", return_value=open_windows):
                with mock.patch.object(qs, "launch_pair", return_value=True) as mlaunch:
                    resp = qs.handle_command({"cmd": "start_all"}, store, store_file=store_file)
                    self.assertTrue(resp["ok"])
                    self.assertEqual(resp["launched"], 1)
                    mlaunch.assert_called_once_with("2", "/usr/bin/kitty")

                with (
                    mock.patch.object(qs, "load_store_checked", return_value=(store, None)),
                    mock.patch.object(qs, "wait_for_readiness", return_value={"ready": True}) as mwait,
                    mock.patch.object(qs, "launch_pair", return_value=True) as mlaunch,
                ):
                    rc = qs.main(["--start-config", "default"])
                    self.assertEqual(rc, 0)
                    mwait.assert_called_once()
                    mlaunch.assert_called_once_with("2", "/usr/bin/kitty")

                with (
                    mock.patch.object(qs, "load_store_checked", return_value=(store, None)),
                    mock.patch.object(qs, "wait_for_readiness") as mwait,
                    mock.patch.object(qs, "launch_pair", return_value=True) as mlaunch,
                ):
                    rc = qs.main(["--start-config", "default", "--no-wait"])
                    self.assertEqual(rc, 0)
                    mwait.assert_not_called()
                    mlaunch.assert_called_once_with("2", "/usr/bin/kitty")

                store["skip_running_on_start"] = False
                with mock.patch.object(qs, "launch_pair", return_value=True) as mlaunch:
                    resp2 = qs.handle_command({"cmd": "start_all"}, store, store_file=store_file)
                    self.assertTrue(resp2["ok"])
                    self.assertEqual(resp2["launched"], 2)
                    self.assertEqual(mlaunch.call_count, 2)

    def test_close_open_app_rejects_invalid_address(self):
        self.assertFalse(qs.close_open_app("0x123; rm -rf /"))
        self.assertFalse(qs.close_open_app("$(whoami)"))
        self.assertFalse(qs.close_open_app("not-an-address"))

    def test_list_open_apps_and_close_open_app(self):
        clients = json.dumps(
            [
                {
                    "address": "0xabc1",
                    "class": "firefox",
                    "title": "Docs",
                    "workspace": {"id": 2, "name": "2"},
                },
                {
                    "address": "0xabc2",
                    "class": "ubruckhaus.quick-starter",
                    "title": "Quick Starter",
                    "workspace": {"id": 1, "name": "1"},
                },
                {
                    "address": "0xabc3",
                    "class": "kitty",
                    "title": "Scratch",
                    "workspace": {"id": -99, "name": "special:scratchpad"},
                },
                {
                    "address": "bad;id",
                    "class": "evil",
                    "title": "Bad",
                    "workspace": "not-a-dict",
                },
            ]
        )

        class FakeProc:
            def __init__(self, returncode=0, stdout=""):
                self.returncode = returncode
                self.stdout = stdout

        with mock.patch.dict(os.environ, {"HYPRLAND_INSTANCE_SIGNATURE": "sig"}):
            with mock.patch.object(qs.subprocess, "run", return_value=FakeProc(0, clients)):
                windows = qs.list_open_apps()
            self.assertEqual(len(windows), 2)
            self.assertEqual(windows[0]["id"], "0xabc1")
            self.assertEqual(windows[0]["workspace"], "2")
            self.assertEqual(windows[1]["id"], "0xabc3")
            self.assertEqual(windows[1]["workspace"], "special:scratchpad")

            with mock.patch.object(qs.subprocess, "run", return_value=FakeProc(0)) as mrun:
                self.assertTrue(qs.close_open_app("0xabc1"))
                mrun.assert_called_once()
                self.assertEqual(
                    mrun.call_args[0][0],
                    ["hyprctl", "dispatch", "closewindow", "address:0xabc1"],
                )

            with mock.patch.object(qs.subprocess, "run", return_value=FakeProc(1)):
                self.assertFalse(qs.close_open_app("0xabc1"))

    def test_handle_command_refresh_and_close_one_app(self):
        clients = json.dumps(
            [{"address": "0xabc1", "class": "kitty", "title": "Term", "workspace": {"id": 1, "name": "1"}}]
        )

        class FakeProc:
            def __init__(self, returncode=0, stdout=""):
                self.returncode = returncode
                self.stdout = stdout

        with tempfile.TemporaryDirectory() as tmp:
            store_file = Path(tmp) / "configs.json"
            store = qs.load_store(store_file)
            with mock.patch.dict(os.environ, {"HYPRLAND_INSTANCE_SIGNATURE": "sig"}):
                with mock.patch.object(qs.subprocess, "run", return_value=FakeProc(0, clients)):
                    resp = qs.handle_command({"cmd": "refresh_open_apps"}, store, store_file=store_file)
                self.assertTrue(resp["ok"])
                self.assertEqual(len(resp["open_apps"]), 1)

                with mock.patch.object(qs.subprocess, "run", return_value=FakeProc(0, clients)) as mrun:
                    bad = qs.handle_command(
                        {"cmd": "close_one_app", "id": "0x123; rm -rf /"}, store, store_file=store_file
                    )
                    self.assertTrue(bad["ok"])
                    self.assertEqual(bad["closed"], 0)
                    for call in mrun.call_args_list:
                        self.assertNotIn("closewindow", call[0][0])

                with mock.patch.object(qs.subprocess, "run", return_value=FakeProc(0, clients)) as mrun:
                    good = qs.handle_command(
                        {"cmd": "close_one_app", "id": "0xabc1"}, store, store_file=store_file
                    )
                    self.assertTrue(good["ok"])
                    self.assertEqual(good["closed"], 1)
                    self.assertEqual(
                        mrun.call_args_list[0][0][0],
                        ["hyprctl", "dispatch", "closewindow", "address:0xabc1"],
                    )

    def test_readiness_route_and_dns_parsers(self):
        v4 = (
            "Iface\tDestination\tGateway\tFlags\tRefCnt\tUse\tMetric\tMask\n"
            "wlan0\t00000000\t01B2A8C0\t0003\t0\t0\t600\t00000000\n"
        )
        self.assertTrue(qs.has_ipv4_default_route(v4))
        self.assertFalse(qs.has_ipv4_default_route("Iface\tDestination\tGateway\tFlags\nlo\t00000000\t00000000\t0003\n"))

        v6 = (
            "00000000000000000000000000000000 00 00000000000000000000000000000000 00 "
            "fe800000000000001e23a2fffe922a6c 00000258 00000001 00000000 00050003 wlan0\n"
        )
        self.assertTrue(qs.has_ipv6_default_route(v6))
        self.assertFalse(qs.has_ipv6_default_route(v6.replace("wlan0", "lo")))

        self.assertTrue(qs.has_resolv_nameserver("# comment\nnameserver 127.0.0.53\n"))
        self.assertFalse(qs.has_resolv_nameserver("# nameserver 1.1.1.1\nsearch local\n"))

    def test_wait_for_readiness_succeeds_and_times_out_cleanly(self):
        with (
            mock.patch.object(qs, "check_desktop_ready", return_value=(True, "ok")),
            mock.patch.object(qs, "check_network_ready", return_value=(True, "ok")),
            mock.patch.object(qs, "check_audio_ready", return_value=(True, "ok")),
            mock.patch.object(qs, "check_bluetooth_ready", return_value=(True, "ok")),
            mock.patch.object(qs, "READY_SETTLE_SECS", 0.0),
            mock.patch.object(qs, "_notify_autostart_status"),
        ):
            res = qs.wait_for_readiness("Morning Work", timeout_secs=1.0)
            self.assertTrue(res["ready"])
            self.assertFalse(res["timed_out"])

        with (
            mock.patch.object(qs, "check_desktop_ready", return_value=(True, "ok")),
            mock.patch.object(qs, "check_network_ready", return_value=(False, "connecting")),
            mock.patch.object(qs, "check_audio_ready", return_value=(True, "ok")),
            mock.patch.object(qs, "check_bluetooth_ready", return_value=(True, "ok")),
            mock.patch.object(qs, "_notify_autostart_status") as mnotify,
        ):
            res = qs.wait_for_readiness("Morning Work", timeout_secs=0.0)
            self.assertFalse(res["ready"])
            self.assertTrue(res["timed_out"])
            self.assertTrue(mnotify.called)

    def test_check_network_audio_bluetooth_branches(self):
        class FakeProc:
            def __init__(self, returncode=0, stdout=""):
                self.returncode = returncode
                self.stdout = stdout

        with mock.patch.object(qs.shutil, "which", return_value="/usr/bin/nmcli"):
            with mock.patch.object(qs, "_kernel_has_route_and_dns", return_value=True):
                with mock.patch.object(qs.subprocess, "run", return_value=FakeProc(0, "connected:full\n")):
                    self.assertTrue(qs.check_network_ready()[0])
                with mock.patch.object(qs.subprocess, "run", return_value=FakeProc(0, "connected:unknown\n")):
                    self.assertTrue(qs.check_network_ready()[0])
                with mock.patch.object(qs.subprocess, "run", return_value=FakeProc(0, "connected:none\n")):
                    self.assertFalse(qs.check_network_ready()[0])
                with mock.patch.object(qs.subprocess, "run", return_value=FakeProc(0, "connected:portal\n")):
                    self.assertFalse(qs.check_network_ready()[0])
                with mock.patch.object(qs.subprocess, "run", return_value=FakeProc(0, "connecting:none\n")):
                    self.assertFalse(qs.check_network_ready()[0])

        with (
            mock.patch.object(qs.shutil, "which", return_value=None),
            mock.patch.object(qs, "_kernel_has_route_and_dns", return_value=True),
            mock.patch.object(qs, "_is_unit_enabled", return_value=True),
        ):
            self.assertTrue(qs.check_network_ready()[0])

        with tempfile.TemporaryDirectory() as tmp:
            with (
                mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": tmp}),
                mock.patch.object(qs, "_is_unit_enabled", return_value=True),
            ):
                self.assertFalse(qs.check_audio_ready()[0])
                (Path(tmp) / "pipewire-0").write_text("")
                self.assertTrue(qs.check_audio_ready()[0])
            with (
                mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": tmp}),
                mock.patch.object(qs, "_is_unit_enabled", return_value=False),
            ):
                (Path(tmp) / "pipewire-0").unlink()
                self.assertTrue(qs.check_audio_ready()[0])

        with mock.patch.object(qs, "_is_unit_enabled", return_value=False):
            ok, msg = qs.check_bluetooth_ready()
            self.assertTrue(ok)
            self.assertEqual(msg, "Not enabled")

    def test_notify_sanitizes_markup_and_unit_allowlist_blocks_arbitrary_units(self):
        self.assertFalse(qs._is_unit_enabled("sshd.service"))
        self.assertFalse(qs._is_unit_enabled("--root=/tmp"))

        with (
            mock.patch.object(qs.shutil, "which", return_value="/usr/bin/notify-send"),
            mock.patch.object(qs.subprocess, "run") as mrun,
        ):
            qs._notify_autostart_status("--evil <b>Work</b>\n", "Wait <img src=x>&\x07ok")
            argv = mrun.call_args[0][0]
            self.assertIn("--", argv)
            idx = argv.index("--")
            self.assertEqual(argv[idx + 1], "--evil bWork/b")
            self.assertEqual(argv[idx + 2], "Wait img src=xok")


if __name__ == "__main__":
    unittest.main()
