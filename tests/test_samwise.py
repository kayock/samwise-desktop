import json
import os
import pathlib
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

# Use a temporary settings backend before Gio.Settings is created anywhere.
os.environ["GSETTINGS_BACKEND"] = "memory"

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import samwise_desktop as sd  # noqa: E402
from gi.repository import Gio  # noqa: E402


class ActionParsingTests(unittest.TestCase):
    def test_allowed_actions(self):
        for action in ("drives", "health", "blanking"):
            name, args = sd.validate_action({"action": action, "args": {}})
            self.assertEqual(name, action)
            self.assertEqual(args, {})

    def test_rejects_unknown_action(self):
        with self.assertRaises(sd.ActionRejected) as cm:
            sd.validate_action({"action": "shell", "args": {"command": "touch marker"}})
        self.assertIn("Rejected action 'shell'", str(cm.exception))

    def test_rejects_extra_keys_and_inputs(self):
        with self.assertRaises(sd.ActionRejected):
            sd.validate_action({"action": "drives", "extra": 1})
        with self.assertRaises(sd.ActionRejected):
            sd.validate_action({"action": "drives", "args": {"path": "/"}})
        with self.assertRaises(sd.ActionRejected):
            sd.validate_action({"action": "drives", "args": []})
        with self.assertRaises(sd.ActionRejected):
            sd.validate_action(["drives"])
        with self.assertRaises(sd.ActionRejected):
            sd.validate_action({"args": {}})

    def test_extract_last_json_object_ignores_prompt_example(self):
        text = (
            'Prompt example: {"action":"drives","args":{}}\n'
            'Model reply: {"action":"health","args":{}}\n'
        )
        obj = sd.extract_last_json_object(text)
        self.assertEqual(obj, {"action": "health", "args": {}})

    def test_extract_json_without_object(self):
        self.assertIsNone(sd.extract_last_json_object("no json here"))

    def test_clean_question(self):
        q = "\x00hello\x07 world\n" + ("x" * 400)
        cleaned = sd.clean_question(q)
        self.assertTrue(cleaned.startswith("hello world"))
        self.assertLessEqual(len(cleaned), 300)


class SafetyAndInfoTests(unittest.TestCase):
    def test_missing_model_raises_without_runner(self):
        with tempfile.TemporaryDirectory() as td:
            missing = os.path.join(td, "missing.gguf")
            with mock.patch.object(sd, "MODEL_PATH", missing):
                with self.assertRaises(sd.MissingModel):
                    sd.ask_model_for_action("check drives", {})

    def test_rejected_model_action_never_runs_command(self):
        with tempfile.TemporaryDirectory() as td:
            marker = os.path.join(td, "should-not-exist")
            model = os.path.join(td, "dummy.gguf")
            pathlib.Path(model).write_text("dummy")
            fake = pathlib.Path(td) / "fake-llama.sh"
            fake.write_text(
                "#!/bin/sh\n"
                "echo '{\"action\":\"shell\",\"args\":{\"command\":\"touch "
                + marker
                + "\"}}'\n"
            )
            fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
            with mock.patch.multiple(
                sd,
                MODEL_PATH=model,
                LLAMA_BIN=str(fake),
                LLAMA_LIB_DIR=td,
                CUDART_DIR=td,
            ):
                with self.assertRaises(sd.ActionRejected):
                    sd.ask_model_for_action("run a command", {})
            self.assertFalse(os.path.exists(marker))

    def test_formatting_and_power_text(self):
        self.assertEqual(sd.fmt_seconds(0), "Never (0 seconds)")
        self.assertEqual(sd.fmt_seconds(300), "5 min (300 seconds)")
        self.assertEqual(sd.fmt_seconds(120), "2 min (120 seconds)")
        self.assertEqual(sd.fmt_seconds(75), "1 min 15 s (75 seconds)")
        self.assertEqual(sd.fmt_seconds(30), "30 seconds")
        self.assertEqual(sd.power_text(True), "Plugged in (AC)")
        self.assertEqual(sd.power_text(False), "On battery")
        self.assertIn("Unknown", sd.power_text(None))
        self.assertEqual(sd.fmt_gib(1024 ** 3), "1.00 GiB")

    def test_read_ac_state(self):
        with tempfile.TemporaryDirectory() as td:
            ac_file = os.path.join(td, "online")
            with mock.patch.object(sd, "AC_PATH", ac_file):
                self.assertIsNone(sd.read_ac_online())
                pathlib.Path(ac_file).write_text("1\n")
                self.assertTrue(sd.read_ac_online())
                pathlib.Path(ac_file).write_text("0\n")
                self.assertFalse(sd.read_ac_online())

    def test_health_info_heading(self):
        text = sd.get_health_info()
        self.assertIn("Live RAM and GPU health", text)
        self.assertIn("RAM:", text)
        self.assertIn("GPU:", text)
        self.assertIn("Power:", text)

    def test_drives_info_heading(self):
        text = sd.get_drives_info()
        self.assertIn("Detected drives and free space", text)
        self.assertTrue(len(text.splitlines()) >= 2)


class SettingsUndoTests(unittest.TestCase):
    def test_delay_change_and_undo_use_memory_backend(self):
        self.assertEqual(os.environ.get("GSETTINGS_BACKEND"), "memory")
        settings = Gio.Settings.new("org.gnome.desktop.session")
        start = settings.get_uint("idle-delay")
        new_value = 120 if start != 120 else 180
        old, actual = sd.set_idle_delay(settings, new_value)
        self.assertEqual(old, start)
        self.assertEqual(actual, new_value)
        self.assertEqual(settings.get_uint("idle-delay"), new_value)
        prev, restored = sd.restore_idle_delay(settings, old)
        self.assertEqual(prev, new_value)
        self.assertEqual(restored, start)
        self.assertEqual(settings.get_uint("idle-delay"), start)


class InstallerTests(unittest.TestCase):
    def test_install_and_uninstall_in_temp_home(self):
        with tempfile.TemporaryDirectory() as home:
            desktop = pathlib.Path(home) / "Desktop"
            desktop.mkdir()
            env = os.environ.copy()
            env["HOME"] = home
            subprocess.run(
                ["bash", str(ROOT / "install.sh")],
                env=env, check=True, capture_output=True, text=True,
            )
            app_file = pathlib.Path(home) / ".local/share/samwise-desktop/samwise_desktop.py"
            bin_file = pathlib.Path(home) / ".local/bin/samwise-desktop"
            menu_file = pathlib.Path(home) / ".local/share/applications/samwise-desktop.desktop"
            desktop_file = desktop / "samwise-desktop.desktop"
            for p in (app_file, bin_file, menu_file, desktop_file):
                self.assertTrue(p.is_file(), p)
            for p in (bin_file, menu_file, desktop_file):
                text = p.read_text()
                self.assertNotIn("@HOME@", text)
                self.assertIn(home, text)
                self.assertNotIn("/home" + "/", text)
            if shutil.which("desktop-file-validate"):
                subprocess.run(
                    ["desktop-file-validate", str(menu_file)],
                    check=True, capture_output=True, text=True,
                )
            subprocess.run(
                ["bash", str(ROOT / "uninstall.sh")],
                env=env, check=True, capture_output=True, text=True,
            )
            for p in (app_file, bin_file, menu_file, desktop_file):
                self.assertFalse(p.exists(), p)
            self.assertFalse((pathlib.Path(home) / ".local/share/samwise-desktop").exists())


class PrivateDataScanTests(unittest.TestCase):
    def test_repo_source_has_no_hardcoded_home_or_private_markers(self):
        files = [
            ROOT / "samwise_desktop.py",
            ROOT / "install.sh",
            ROOT / "uninstall.sh",
            ROOT / "launcher/samwise-desktop.in",
            ROOT / "launcher/samwise-desktop.desktop.in",
            ROOT / "README.md",
        ]
        markers = [
            "/home" + "/",
            "10." + "0.0.",
            "ghp" + "_",
            "BEGIN " + "PRIVATE KEY",
        ]
        for path in files:
            text = path.read_text()
            for marker in markers:
                self.assertNotIn(
                    marker, text, f"{marker!r} found in {path.relative_to(ROOT)}"
                )
        for template in (ROOT / "launcher").glob("*.in"):
            self.assertIn("@HOME@", template.read_text())


if __name__ == "__main__":
    unittest.main()
