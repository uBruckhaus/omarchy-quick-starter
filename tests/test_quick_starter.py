import importlib.util
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "quick-starter.py"
SPEC = importlib.util.spec_from_file_location("quick_starter", SCRIPT)
qs = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(qs)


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

    def test_desktop_parser_rejects_symlinks_control_chars_and_oversized(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            good = p / "good.desktop"
            good.write_text("[Desktop Entry]\nType=Application\nName=Term\nExec=kitty %u\nIcon=kitty\n")
            parsed = qs.parse_desktop_file(good, "good.desktop")
            self.assertIsNotNone(parsed)
            self.assertEqual(parsed["exec"], "kitty")

            sym = p / "sym.desktop"
            sym.symlink_to(good)
            self.assertIsNone(qs.parse_desktop_file(sym, "sym.desktop"))

            ctrl = p / "ctrl.desktop"
            ctrl.write_text("[Desktop Entry]\nType=Application\nName=Bad\x07\nExec=kitty\n")
            self.assertIsNone(qs.parse_desktop_file(ctrl, "ctrl.desktop"))

            huge = p / "huge.desktop"
            huge.write_text("[Desktop Entry]\nType=Application\nName=Big\nExec=kitty\n" + ("#" * 70000))
            self.assertIsNone(qs.parse_desktop_file(huge, "huge.desktop"))

    def test_autostart_file_lifecycle(self):
        with tempfile.TemporaryDirectory() as tmp:
            auto = Path(tmp) / "autostart" / "test.desktop"
            qs.sync_autostart("morning-work", auto)
            self.assertTrue(auto.exists())
            text = auto.read_text()
            self.assertIn("--start-config morning-work", text)

            qs.sync_autostart(None, auto)
            self.assertFalse(auto.exists())


if __name__ == "__main__":
    unittest.main()
